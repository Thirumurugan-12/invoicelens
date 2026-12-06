import os
import shutil
from pathlib import Path

import pytest

from invoicelens import metrics, models, runner, scoring, store

FIX = Path(__file__).parent / "fixtures" / "data"
DS = "ds_fixture"


@pytest.fixture()
def data_root(tmp_path):
    shutil.copytree(FIX / "datasets", tmp_path / "datasets")
    return tmp_path


def _results(model_id, items):
    a = models.get_adapter(model_id, items)
    out = []
    for it in items:
        raw = a.answer(it, "")
        out.append({"item_id": it["item_id"], "model": model_id, "raw": raw, **scoring.score(it, raw),
                    "latency_ms": 1, "error": None})
    return out


def test_wilson():
    lo, hi = metrics.wilson(8, 10)
    assert 0.49 < lo < 0.5 and 0.94 < hi < 0.95
    assert metrics.wilson(0, 0) is None
    assert metrics.wilson(10, 10)[1] == 1.0


def test_oracle_is_perfect(data_root):
    items = store.load_items(DS, data_root)
    by_id = {i["item_id"]: i for i in items}
    m = metrics.compute_metrics(_results("oracle", items), by_id, {"run_id": "r", "model": "oracle"})
    assert m["n"] == len(items) == 28
    assert m["accuracy"] == 1.0
    assert all(v["acc"] == 1.0 for v in m["by_tier"].values())
    assert m["consistency"]["groups"] == 14
    assert m["consistency"]["consistent_rate"] == 1.0
    assert m["consistency"]["agreement_rate"] == 1.0
    assert m["abstention"] == {"n": 4, "correct_abstain_rate": 1.0, "hallucination_rate": 0.0,
                               "over_abstain_rate": 0.0}
    assert m["tamper"]["n"] == 4 and m["tamper"]["n_tampered"] == 2
    assert m["tamper"]["detected_rate"] == 1.0 and m["tamper"]["false_alarm_rate"] == 0.0
    assert m["heatmap"]["row_labels"] == ["extract", "lookup", "compute", "verify", "abstain"]
    assert m["heatmap"]["col_labels"] == ["clean", "medium"]
    assert all(c == 1.0 for row in m["heatmap"]["cells"] for c in row)
    assert m["errors"] == 0
    for key in ("by_layout", "by_lang", "by_numfmt", "by_damage"):
        assert sum(v["n"] for v in m[key].values()) == 28


def test_consistency_vs_agreement():
    items = {
        "a1": {"item_id": "a1", "group_id": "g1", "tier": "extract", "answer": {"type": "number", "value": 1}},
        "a2": {"item_id": "a2", "group_id": "g1", "tier": "extract", "answer": {"type": "number", "value": 1}},
        "b1": {"item_id": "b1", "group_id": "g2", "tier": "extract", "answer": {"type": "number", "value": 1}},
        "b2": {"item_id": "b2", "group_id": "g2", "tier": "extract", "answer": {"type": "number", "value": 1}},
        "c1": {"item_id": "c1", "group_id": "g3", "tier": "extract", "answer": {"type": "number", "value": 1}},
        "c2": {"item_id": "c2", "group_id": "g3", "tier": "extract", "answer": {"type": "number", "value": 1}},
    }
    res = [  # g1 consistent+correct; g2 agree but wrong; g3 disagree
        {"item_id": "a1", "parsed": 1.0, "correct": True}, {"item_id": "a2", "parsed": 1.0, "correct": True},
        {"item_id": "b1", "parsed": 2.0, "correct": False}, {"item_id": "b2", "parsed": 2.0, "correct": False},
        {"item_id": "c1", "parsed": 1.0, "correct": True}, {"item_id": "c2", "parsed": 3.0, "correct": False},
    ]
    m = metrics.compute_metrics(res, items)
    assert m["consistency"]["groups"] == 3
    assert m["consistency"]["consistent_rate"] == round(1 / 3, 4)
    assert m["consistency"]["agreement_rate"] == round(2 / 3, 4)
    assert m["accuracy"] == 0.5


def test_tamper_and_hallucination():
    items = {
        "t1": {"item_id": "t1", "tier": "verify", "anomaly": "total_mismatch", "answer": {"type": "bool", "value": False}},
        "t2": {"item_id": "t2", "tier": "verify", "anomaly": "invalid_gstin", "answer": {"type": "bool", "value": False}},
        "c1": {"item_id": "c1", "tier": "verify", "anomaly": None, "answer": {"type": "bool", "value": True}},
        "c2": {"item_id": "c2", "tier": "verify", "anomaly": None, "answer": {"type": "bool", "value": True}},
        "u1": {"item_id": "u1", "tier": "abstain", "answer": {"type": "unanswerable", "value": None}},
        "u2": {"item_id": "u2", "tier": "abstain", "answer": {"type": "unanswerable", "value": None}},
    }
    raws = {"t1": "No", "t2": "Yes", "c1": "No", "c2": "Yes", "u1": "CANNOT_DETERMINE", "u2": "MH12AB1234"}
    res = [{"item_id": k, "raw": v, **scoring.score(items[k], v)} for k, v in raws.items()]
    m = metrics.compute_metrics(res, items)
    assert m["tamper"]["detected_rate"] == 0.5
    assert m["tamper"]["false_alarm_rate"] == 0.5
    assert m["tamper"]["by_anomaly"]["total_mismatch"]["detected_rate"] == 1.0
    assert m["abstention"]["correct_abstain_rate"] == 0.5
    assert m["abstention"]["hallucination_rate"] == 0.5


def test_blind_and_mock_deterministic(data_root):
    items = store.load_items(DS, data_root)
    by_id = {i["item_id"]: i for i in items}
    mb = metrics.compute_metrics(_results("blind", items), by_id)
    assert mb["accuracy"] < 1.0
    # blind gets every unanswerable item right (template leakage is measured, not hidden)
    assert mb["by_tier"]["abstain"]["acc"] == 1.0
    r1 = _results("mock", items)
    r2 = _results("mock", items)
    assert r1 == r2
    mm = metrics.compute_metrics(r1, by_id)
    assert 0 < mm["accuracy"] <= 1.0


def test_runner_end_to_end_and_resume(data_root):
    rid = runner.start_run(DS, "oracle", root=data_root, background=False)
    run = store.read_json(store.run_dir(rid, data_root) / "run.json")
    assert run["status"] == "done" and run["accuracy"] == 1.0
    m = store.read_json(store.run_dir(rid, data_root) / "metrics.json")
    assert m["n"] == 28 and m["accuracy"] == 1.0
    assert runner.progress(rid, data_root) == {"done": 28, "total": 28}
    # simulate a crash: drop half the results and an error row, then resume
    p = store.run_dir(rid, data_root) / "results.jsonl"
    lines = p.read_text().splitlines()
    p.write_text("\n".join(lines[:10]) + "\n" + lines[10].replace('"error": null', '"error": "boom"') + "\n")
    assert runner.resume_run(rid, data_root, background=False)
    m2 = store.read_json(store.run_dir(rid, data_root) / "metrics.json")
    assert m2["n"] == 28 and m2["accuracy"] == 1.0 and m2["errors"] == 0


def test_select_items_stratified(data_root):
    items = store.load_items(DS, data_root)
    sel = runner.select_items(items, 10, DS)
    assert len(sel) == 10
    tiers = {it["tier"] for it in sel}
    assert tiers == {"extract", "lookup", "compute", "verify", "abstain"}
    assert sel == runner.select_items(items, 10, DS)  # deterministic


def test_unconfigured_live_model_rejected(data_root, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(PermissionError):
        runner.start_run(DS, "openai", root=data_root, background=False)


def test_list_models_order_and_flags(monkeypatch):
    monkeypatch.setenv("MODEL_API_KEY", "x")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ms = models.list_models()
    ids = [m["id"] for m in ms]
    assert ids[:3] == ["oracle", "blind", "mock"]
    live = [m for m in ms if m["kind"] == "live"]
    assert live[0]["id"] == "muse" and live[0]["label"] == "Meta Muse Spark" and live[0]["configured"]
    assert {m["id"]: m for m in ms}["gemini"]["configured"] is False
    assert {m["id"]: m for m in ms}["mock"]["kind"] == "simulated"
    assert all("x" != str(v) for m in ms for v in m.values())  # no key echo
