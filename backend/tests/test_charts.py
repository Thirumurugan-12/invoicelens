"""Chart task family (SPEC ADDENDUM A)."""
import hashlib
import json
import random
from decimal import Decimal
from fractions import Fraction

import pytest

from invoicelens import charts, factory, generator, metrics, scoring, validate
from invoicelens import calc_independent as ci

CFG = {"seed": 5, "n_invoices": 8, "layouts": ["classic"], "langs": ["en"], "numfmts": ["indian", "western"],
       "damages": ["clean", "medium"], "anomaly_rate": 0.0, "variants_per_invoice": 3, "include_abstain": True,
       "families": ["chart"], "n_charts": 14}


@pytest.fixture(scope="module")
def invs():
    return [generator.generate_invoice(5000 + i) for i in range(10)]


@pytest.fixture(scope="module")
def chart_list(invs):
    return charts.build_charts(invs, {**factory.normalize_config(CFG)})


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("cdata")
    m = factory.build_dataset(CFG, str(d))
    ds = d / "datasets" / m["dataset_id"]
    items = [json.loads(x) for x in (ds / "items.jsonl").read_text().splitlines()]
    return str(d), m, ds, items


def _sha(img):
    return hashlib.sha256(charts.png_bytes(img)).hexdigest()


# ---------------------------------------------------------------- data + rendering

def test_build_charts_deterministic_and_covers_kinds(invs, chart_list):
    again = charts.build_charts(invs, factory.normalize_config(CFG))
    assert json.dumps(again, sort_keys=True) == json.dumps(chart_list, sort_keys=True)
    assert {c["kind"] for c in chart_list} == set(charts.KIND_TYPES)
    types = {t for c in chart_list for t in c["types"]}
    assert types == set(charts.CHART_TYPES)


def test_independent_recompute_matches_every_chart(invs, chart_list):
    by_id = {i["invoice_id"]: i for i in invs}
    for c in chart_list:
        rec = charts.recompute_series(c, by_id)
        assert rec == [s["values"] for s in c["series"]], c["chart_id"]


def test_recompute_from_raw_invoices_by_hand(invs, chart_list):
    """Third path: rebuild the monthly totals straight from line primitives."""
    by_id = {i["invoice_id"]: i for i in invs}
    c = next(c for c in chart_list if c["kind"] == "monthly_gst")
    for cat, v in zip(c["categories"], c["series"][0]["values"]):
        tot = Decimal(0)
        for iid in c["members"][cat]:
            inv = by_id[iid]
            intra = inv["seller"]["state_code"] == inv["place_of_supply"]
            for it in inv["items"]:
                taxable = Decimal(it["qty"]) * Decimal(it["rate"]) / 100
                taxable -= (taxable * it["discount_pct"] / 100).quantize(Decimal("0.01"), "ROUND_HALF_UP")
                if intra:
                    tot += 2 * (taxable * it["gst_rate"] / 200).quantize(Decimal("0.01"), "ROUND_HALF_UP")
                else:
                    tot += (taxable * it["gst_rate"] / 100).quantize(Decimal("0.01"), "ROUND_HALF_UP")
        assert int(tot.quantize(Decimal(1), "ROUND_HALF_UP")) == v


@pytest.mark.parametrize("kind", list(charts.KIND_TYPES))
def test_render_twice_identical_bytes_all_types(chart_list, kind):
    c = next(c for c in chart_list if c["kind"] == kind)
    for layout in c["types"]:
        for pal in charts.PALETTES:
            v = {"layout": layout, "palette": pal, "numfmt": "indian", "damage": "clean", "sort": c["sorts"][-1],
                 "grid": pal != "mono", "labels": c["labels"]}
            a, boxes, heights = charts.render_chart(c, v)
            b, _, _ = charts.render_chart(json.loads(json.dumps(c)), v)
            assert _sha(a) == _sha(b)
            assert a.size == (charts.W_PX, charts.H_PX)
            data = charts.png_bytes(a)
            assert b"tEXt" not in data and b"iTXt" not in data and b"tIME" not in data
            # every category is labelled and inside the image
            for cat in c["categories"]:
                x0, y0, x1, y1 = boxes[f"cat.{cat}"]
                assert 0 <= x0 < x1 <= a.size[0] and 0 <= y0 < y1 <= a.size[1]
            assert min(heights.values()) >= charts.MIN_TEXT_PX


def _overlap(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def test_no_overlapping_text(chart_list):
    for c in chart_list:
        for layout in c["types"]:
            v = {"layout": layout, "palette": "default", "numfmt": "indian", "damage": "clean",
                 "sort": "natural", "grid": True, "labels": c["labels"]}
            _, boxes, _ = charts.render_chart(c, v)
            keys = [k for k in boxes if k.startswith(("label.", "cat.")) or k in ("title", "subtitle")]
            if layout == "pie":
                keys = [k for k in keys if not k.startswith("label.")]   # pie labels live in the legend
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    assert not _overlap(boxes[a], boxes[b]), (c["chart_id"], layout, a, b)


def test_number_formats():
    assert charts.fmt_rupee(1234567, "indian") == "₹12,34,567"
    assert charts.fmt_rupee(1234567, "western") == "₹1,234,567"
    assert charts.nice_axis(116353, 1.14) == (150000, 25000)


# ---------------------------------------------------------------- gates

def test_trend_thresholds():
    assert charts.trend_of(100, 110) == "up" and charts.trend_of(100, 90) == "down"
    assert charts.trend_of(100, 103) == "flat" and charts.trend_of(100, 105) == "ambiguous"


def test_unique_margin_gate(chart_list):
    c = json.loads(json.dumps(next(c for c in chart_list if c["kind"] == "top_hsn")))
    c["labels"] = True
    vals = c["series"][0]["values"]
    top = max(range(len(vals)), key=lambda j: vals[j])
    second = sorted(vals)[-2]
    vals[top] = second + max(1, second // 100)   # ~1 % margin
    item = charts.build_chart_item(c, "c_argmax", {}, {"layout": "bar", "palette": "default", "numfmt": "indian",
                                                       "damage": "clean", "sort": "natural", "grid": True}, "x.png")
    ok, why = charts.check_unique(item, c)
    assert not ok and "margin" in why


def test_dual_calc_gate_catches_tampered_answer(invs, chart_list):
    by_id = {i["invoice_id"]: i for i in invs}
    c = chart_list[0]
    rec = charts.recompute_series(c, by_id)
    v = {"layout": c["types"][0], "palette": "default", "numfmt": "indian", "damage": "clean",
         "sort": "natural", "grid": True}
    item = charts.build_chart_item(c, "c_lookup", {"cat": c["categories"][0]}, v, "x.png")
    assert charts.check_dual_calc(item, c, rec)[0]
    item["answer"]["value"] += 1
    assert not charts.check_dual_calc(item, c, rec)[0]


# ---------------------------------------------------------------- dataset

def test_chart_dataset_schema(built):
    _, m, ds, items = built
    assert items and all(it["family"] == "chart" for it in items)
    assert m["counts"]["by_family"] == {"chart": len(items)} and m["config"]["families"] == ["chart"]
    assert (ds / "charts.jsonl").exists()
    for it in items:
        v = it["variant"]
        assert v["family"] == "chart" and v["layout"] in charts.CHART_TYPES
        assert v["palette"] in charts.PALETTES and isinstance(v["labels"], bool) and v["lang"] == "en"
        assert it["tier"] in ("extract", "lookup", "compute", "verify", "abstain")
        assert set(it["validation"]["checks"]) == {"dual_calc", "visible", "unique"}
        assert it["validation"]["passed"]
        assert it["question"].rstrip().endswith((".", "?")) and "Answer" in it["question"]
        assert it["group_id"] == f"{it['chart_id']}:{it['template_id']}"
        assert (ds / it["image"]).exists()
        a = it["answer"]
        if "tolerance" in a:
            assert a["type"] == "number" and not v["labels"] and a["tolerance"] > 0
        if a["type"] == "number" and v["labels"] and it["tier"] != "abstain":
            assert "tolerance" not in a
    assert len({it["item_id"] for it in items}) == len(items)
    assert {it["tier"] for it in items} == {"extract", "lookup", "compute", "verify", "abstain"}


def test_answers_recomputed_independently(built):
    _, _, ds, items = built
    cs = {c["chart_id"]: c for c in map(json.loads, (ds / "charts.jsonl").read_text().splitlines())}
    invs = {i["invoice_id"]: i for i in map(json.loads, (ds / "invoices.jsonl").read_text().splitlines())}
    for it in items:
        c = cs[it["chart_id"]]
        rec = charts.recompute_series(c, invs)
        a = it["answer"]
        tid = it["template_id"]
        if tid == "c_count":
            assert a["value"] == len(c["categories"])
        elif tid == "c_sum":
            assert a["value"] == float(sum(rec[0]))
        elif tid == "c_verify_total":
            stated = scoring.parse_number(charts.subtitle_text(c, "western").rsplit(":", 1)[1])
            assert a["value"] == (stated == sum(sum(s) for s in rec))
        elif tid == "c_trend":
            r = Fraction(rec[0][-1], rec[0][0])
            assert a["value"] == ("up" if r >= Fraction(11, 10) else "down" if r <= Fraction(9, 10) else "flat")
        elif tid in ("c_argmax", "c_argmin"):
            pick = max if tid == "c_argmax" else min
            assert a["value"] == c["categories"][rec[0].index(pick(rec[0]))]


def test_group_answers_identical(built):
    _, _, _, items = built
    g = {}
    for it in items:
        g.setdefault(it["group_id"], set()).add(json.dumps([it["answer"]["value"], it["answer"].get("tolerance")]))
    assert all(len(v) == 1 for v in g.values())
    assert max(sum(1 for i in items if i["group_id"] == k) for k in g) >= 2


def test_chart_verify_balance_and_anomaly(built):
    _, _, _, items = built
    ver = [it for it in items if it["tier"] == "verify"]
    assert ver
    groups = {it["group_id"]: it["answer"]["value"] for it in ver}
    yes = sum(groups.values())
    assert abs(yes - (len(groups) - yes)) <= 1
    for it in ver:
        assert (it["anomaly"] == charts.TAMPER_ANOMALY) == (it["answer"]["value"] is False)


def test_chart_abstain(built):
    _, _, ds, items = built
    ab = [it for it in items if it["tier"] == "abstain"]
    assert {it["template_id"] for it in ab} == {"c_abstain_missing", "c_abstain_legend"}
    answerable_q = {it["question"] for it in items if it["tier"] == "lookup"}
    for it in ab:
        assert it["answer"]["type"] == "unanswerable"
        if it["template_id"] == "c_abstain_legend":
            assert it["image"].endswith("-occ.png") and it["required_fields"] == ["legend"]
            assert it["question"] in answerable_q or "According to the chart" in it["question"]


def test_chart_dataset_determinism(built):
    d, m, _, _ = built
    r = factory.check_determinism(m["dataset_id"], d)
    assert r["identical"], r["mismatches"]


def test_blind_and_validation_summary(built):
    _, _, ds, items = built
    vj = json.loads((ds / "validation.json").read_text())
    assert vj["determinism"]["identical"] is True
    bl = validate.blind_baseline(items)
    assert all(v["tier"] for v in bl.values())
    assert not vj["flagged_templates"]


def test_both_families_and_metrics(tmp_path):
    cfg = {**CFG, "families": ["invoice", "chart"], "n_invoices": 4, "n_charts": 5, "variants_per_invoice": 2}
    m = factory.build_dataset(cfg, str(tmp_path))
    assert set(m["counts"]["by_family"]) == {"invoice", "chart"}
    items = [json.loads(x) for x in (tmp_path / "datasets" / m["dataset_id"] / "items.jsonl").read_text().splitlines()]
    results = []
    for it in items:
        s = scoring.score(it, scoring.ABSTAIN_TOKEN if it["answer"]["type"] == "unanswerable"
                          else str(it["answer"]["display"]))
        results.append({"item_id": it["item_id"], **s})
        assert s["correct"], it
    mt = metrics.compute_metrics(results, {it["item_id"]: it for it in items})
    assert set(mt["by_family"]) == {"invoice", "chart"} and mt["accuracy"] == 1.0


def test_invoice_only_has_no_charts(tmp_path):
    m = factory.build_dataset({**CFG, "families": ["invoice"], "n_invoices": 3}, str(tmp_path))
    assert m["counts"]["by_family"] == {"invoice": m["n_items"]} and m["n_charts"] == 0


# ---------------------------------------------------------------- scoring

def test_tolerance_scoring():
    it = {"answer": {"type": "number", "value": 123456.0, "display": "₹1,23,456", "tolerance": 7500.0}}
    assert scoring.score(it, "about ₹1,30,000")["correct"]
    assert scoring.score(it, "116000")["correct"]
    assert not scoring.score(it, "₹1,31,000")["correct"]
    exact = {"answer": {"type": "number", "value": 123456.0, "display": "₹1,23,456"}}
    assert not scoring.score(exact, "123457")["correct"] and scoring.score(exact, "₹1,23,456")["correct"]


@pytest.mark.parametrize("raw,ok", [("up", True), ("Increasing", True), ("It rose.", True), ("went up", True),
                                    ("down", False), ("flat", False), ("decreasing", False)])
def test_trend_scoring_up(raw, ok):
    it = {"answer": {"type": "text", "value": "up", "display": "up"}}
    r = scoring.score(it, raw)
    assert r["correct"] is ok
    if ok:
        assert r["parsed"] == "up"


def test_trend_scoring_flat_down():
    flat = {"answer": {"type": "text", "value": "flat", "display": "flat"}}
    assert scoring.score(flat, "stayed the same")["correct"] and scoring.score(flat, "Stable")["correct"]
    assert scoring.score(flat, "no change")["correct"]
    down = {"answer": {"type": "text", "value": "down", "display": "down"}}
    assert scoring.score(down, "Declined")["correct"] and not scoring.score(down, "rising")["correct"]
    assert scoring.canonical_answer(down) == "down"


def test_category_aliases_score(chart_list):
    c = next(c for c in chart_list if c["kind"] == "monthly_gst")
    cat = c["categories"][0]
    a = charts._text(cat, charts._cat_aliases(c, cat))
    full = a["aliases"][0]
    assert scoring.score({"answer": a}, full)["correct"]
    h = next(c for c in chart_list if c["kind"] == "top_hsn")
    a = charts._text(h["categories"][0], charts._cat_aliases(h, h["categories"][0]))
    assert scoring.score({"answer": a}, f"HSN {h['categories'][0]}")["correct"]


# ---------------------------------------------------------------- api

def test_api_family_filter_and_config(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path

    from fastapi.testclient import TestClient

    from invoicelens import api
    fix = Path(__file__).parent / "fixtures" / "data" / "datasets"
    shutil.copytree(fix, tmp_path / "datasets")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INVOICELENS_NO_BOOTSTRAP", "1")
    with TestClient(api.app) as c:
        o = c.get("/api/config/options").json()
        assert o["families"] == ["invoice", "chart"] and o["defaults"]["n_charts"] == 24
        assert "chart_types" in o and "palettes" in o
        # legacy items without a family key count as invoice items
        assert c.get("/api/datasets/ds_fixture/items", params={"family": "invoice"}).json()["total"] == 28
        assert c.get("/api/datasets/ds_fixture/items", params={"family": "chart"}).json()["total"] == 0
        assert c.post("/api/datasets", json={"families": ["bogus"]}).status_code == 400
        assert c.post("/api/datasets", json={"n_charts": 999}).status_code == 400
        r = c.post("/api/datasets", json={"n_invoices": 2, "families": ["chart"], "n_charts": 3,
                                          "variants_per_invoice": 1})
        assert r.status_code == 200, r.text
        ds = r.json()["dataset_id"]
        assert r.json()["manifest"]["config"]["families"] == ["chart"]
        assert c.get(f"/api/datasets/{ds}/items", params={"family": "chart"}).json()["total"] > 0
        rid = c.post("/api/runs", json={"dataset_id": ds, "model": "oracle"}).json()["run_id"]
        import time
        for _ in range(200):
            st = c.get(f"/api/runs/{rid}").json()
            if st["status"] != "running":
                break
            time.sleep(0.05)
        assert st["metrics"]["accuracy"] == 1.0 and "chart" in st["metrics"]["by_family"]
        res = c.get(f"/api/runs/{rid}/results", params={"family": "invoice"}).json()
        assert res["total"] == 0


def test_no_missing_category_abstain_on_composition_charts(tmp_path):
    """A category absent from a share (pie) chart has a 0% share, which is answerable —
    so the missing-category abstain template must never target composition charts."""
    import json
    from invoicelens import factory
    cfg = {"seed": 5, "n_invoices": 6, "families": ["chart"], "n_charts": 20,
           "damages": ["clean"], "variants_per_invoice": 2, "include_abstain": True}
    m = factory.build_dataset(cfg, str(tmp_path))
    ds = tmp_path / "datasets" / m["dataset_id"]
    items = [json.loads(l) for l in open(ds / "items.jsonl")]
    bad = [it for it in items if it["template_id"] == "c_abstain_missing" and it["variant"]["layout"] == "pie"]
    assert not bad
