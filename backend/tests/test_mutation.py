"""Mutation testing: the validation gates must reject deliberately corrupted items,
and the baselines must expose deliberately broken scorers."""
import os
import random

import pytest

from invoicelens import charts, mutation, questions, validate

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAMPLES = os.path.join(ROOT, "samples", "datasets")


def _sample_dir():
    if not os.path.isdir(SAMPLES):
        return None
    ds = sorted(d for d in os.listdir(SAMPLES) if os.path.exists(os.path.join(SAMPLES, d, "items.jsonl")))
    return os.path.join(SAMPLES, ds[0]) if ds else None


@pytest.fixture(scope="module")
def ctxs():
    d = _sample_dir()
    if d is None:
        pytest.skip("samples dataset not present")
    ds = mutation.load_dataset(d)
    sample = mutation.sample_items(ds["items"], 60, seed=1)
    out, problems = mutation.reconstruct(ds, sample)
    assert not problems, problems          # rebuilt items identical to stored ones and passing
    return ds, out


def test_gate_kill_rate_at_least_95pct(ctxs):
    _, cs = ctxs
    r = mutation.run_gate_mutation(cs, seed=1)
    assert r["total"] > 300
    assert r["kill_rate"] >= 0.95, r["survivors"]
    # every operator that produced mutants actually fired on this sample
    fired = {k for k, v in r["operators"].items() if v["total"]}
    assert {"num_plus_1_paisa", "bool_flip", "box_out_of_bounds", "box_occluded", "abstain_given_value",
            "arith_line_tax_paisa", "chart_series_tamper", "argmax_near_tie", "wrong_alias"} <= fired


def test_scorer_mutants_all_exposed(ctxs):
    ds, _ = ctxs
    r = mutation.run_scorer_mutation(ds["items"])
    assert r["real_scorer_matches_expected"], r["reference"]
    missed = [k for k, v in r["mutants"].items() if not v["exposed"]]
    assert not missed, missed
    # oracle alone does not catch a lenient scorer; the blind / minimal-wrong baselines do
    assert r["mutants"]["always_correct"]["oracle"] == 1.0
    assert "minimal_wrong" in r["mutants"]["always_correct"]["exposed_by"]


# ---- regression test for the gate gap found by mutation testing

def _inv_item(tid="q_place_of_supply"):
    from invoicelens import generator
    inv = generator.generate_invoice(7, n_items=4)
    v = {"layout": "classic", "lang": "en", "numfmt": "indian", "damage": "clean", "regime": "gst2"}
    params = questions.TEMPLATES[tid].choose(inv, random.Random(0))
    return inv, questions.build_item(inv, tid, params, v, "x.png")


def test_check_labels_rejects_alias_naming_another_option():
    inv, item = _inv_item()
    assert validate.check_dual_calc(item, inv)[0]
    other = next(name for code, (name, _) in sorted(questions.gst.STATE_BY_CODE.items())
                 if code != inv["place_of_supply"])
    item["answer"]["aliases"] = list(item["answer"].get("aliases", [])) + [other]
    ok, why = validate.check_dual_calc(item, inv)
    assert not ok and "label_names_other_option" in why


def test_check_labels_rejects_display_naming_another_line():
    inv, item = _inv_item("q_most_expensive_line")
    if not validate.check_dual_calc(item, inv)[0]:
        pytest.skip("seed has a near tie")
    other = next(i["description"] for i in inv["printed_items"] if i["description"] != item["answer"]["value"])
    item["answer"]["display"] = other
    assert not validate.check_dual_calc(item, inv)[0]


def test_check_labels_accepts_own_aliases():
    item = {"answer": {"type": "text", "value": "Apr 2026", "display": "Apr 2026", "aliases": ["April 2026", "Apr"]}}
    opts = [{"Apr 2026", "April 2026", "Apr"}, {"May 2026", "May"}]
    assert validate.check_labels(item, opts)[0]
    item["answer"]["aliases"].append("May")
    assert not validate.check_labels(item, opts)[0]


def test_chart_label_options_cover_categories_and_aliases():
    chart = {"kind": "slab_share", "categories": ["5% slab", "18% slab"], "absent": [], "tick_labels": {},
             "title": "t", "series": [{"name": "s", "values": [1, 2]}]}
    opts = charts.chart_label_options(chart)
    assert any("18%" in o for o in opts) and any("5" in o for o in opts)
