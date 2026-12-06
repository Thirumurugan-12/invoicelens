import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from invoicelens import calc_independent as ci  # noqa: E402
from invoicelens import factory, generator, gst, perturb, questions, render, validate  # noqa: E402

SMALL = {"seed": 7, "n_invoices": 10, "layouts": ["classic", "modern", "thermal"], "langs": ["en", "bi"],
         "numfmts": ["indian", "western"], "damages": ["clean", "light", "medium", "heavy"],
         "anomaly_rate": 0.4, "variants_per_invoice": 3, "include_abstain": True,
         "families": ["invoice"]}

ITEM_KEYS = {"family", "item_id", "dataset_id", "invoice_id", "group_id", "template_id", "tier", "question", "answer",
             "variant", "image", "required_fields", "anomaly", "difficulty", "validation"}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("data")
    m = factory.build_dataset(SMALL, str(d))
    ds = d / "datasets" / m["dataset_id"]
    items = [json.loads(x) for x in (ds / "items.jsonl").read_text().splitlines()]
    return str(d), m, ds, items


# ---------------------------------------------------------------- GSTIN

def test_gstin_known_valid():
    assert gst.gstin_is_valid("27AAPFU0939F1ZV")
    assert ci.gstin_valid("27AAPFU0939F1ZV")
    assert gst.gstin_checksum("27AAPFU0939F1Z") == "V" == ci.gstin_check_digit("27AAPFU0939F1Z")


def test_gstin_invalid_and_agreement():
    assert not ci.gstin_valid("27AAPFU0939F1ZA")
    rng = random.Random(1)
    for _ in range(500):
        code = rng.choice(gst.STATES)[0]
        good = gst.make_gstin(rng, code, True)
        bad = gst.make_gstin(rng, code, False)
        assert gst.gstin_is_valid(good) and ci.gstin_valid(good)
        assert not gst.gstin_is_valid(bad) and not ci.gstin_valid(bad)


# ---------------------------------------------------------------- generator / calc

def test_generator_deterministic():
    for s in range(20):
        assert generator.generate_invoice(s) == generator.generate_invoice(s)
    assert generator.generate_invoice(1) != generator.generate_invoice(2)


def test_dual_calc_agreement_300_seeds():
    anomalies = [None, *generator.ANOMALY_TYPES]
    for s in range(300):
        for regime in ("gst2", "legacy"):
            inv = generator.generate_invoice(s, regime=regime, anomaly=anomalies[s % 4])
            res = ci.verify_invoice(inv)
            assert res["ok"], (s, regime, res["mismatches"][:3])


def test_anomaly_semantics():
    for s in range(60):
        clean = generator.generate_invoice(s)
        d = ci.detect(clean)
        assert d["totals_add_up"] and d["seller_gstin_valid"] and d["tax_split_correct"]
        tm = generator.generate_invoice(s, anomaly="total_mismatch")
        assert not ci.detect(tm)["totals_add_up"]
        assert tm["printed_totals"]["grand_total"] != tm["true_totals"]["grand_total"]
        ig = generator.generate_invoice(s, anomaly="invalid_gstin")
        assert not ci.detect(ig)["seller_gstin_valid"] and ci.detect(ig)["totals_add_up"]
        ws = generator.generate_invoice(s, anomaly="wrong_tax_split")
        dw = ci.detect(ws)
        assert not dw["tax_split_correct"] and dw["totals_add_up"]
        assert ws["printed_intra_state"] != ws["intra_state"]


def test_amount_in_words():
    assert render.amount_in_words(191023) == "One Lakh Ninety One Thousand Twenty Three"
    assert render.amount_in_words(191023, "western") == "One Hundred Ninety One Thousand Twenty Three"
    assert render.amount_in_words(12000000) == "One Crore Twenty Lakh"


# ---------------------------------------------------------------- render / perturb

@pytest.mark.parametrize("layout", render.LAYOUTS)
@pytest.mark.parametrize("lang", ["en", "bi"])
def test_render_boxes(layout, lang):
    inv = generator.generate_invoice(5, n_items=7)
    img, boxes = render.render_invoice(inv, layout, lang, "indian")
    assert img.mode == "RGB"
    for k in ("invoice_no", "date", "seller.gstin", "seller.state_code", "buyer.name", "buyer.gstin",
              "place_of_supply", "printed_totals.grand_total", "printed_totals.total_tax"):
        assert k in boxes, k
    for i in range(7):
        for f in ("description", "hsn", "qty", "rate", "gst_rate", "taxable"):
            assert f"items.{i}.{f}" in boxes
    W, H = img.size
    for k, b in boxes.items():
        assert 0 <= b[0] < b[2] <= W and 0 <= b[1] < b[3] <= H, (k, b)


def test_damage_deterministic_and_boxes_follow():
    inv = generator.generate_invoice(3)
    img, boxes = render.render_invoice(inv, "classic", "en", "indian")
    a, ba = perturb.apply_damage(img, boxes, "heavy", random.Random("x"))
    b, bb = perturb.apply_damage(img, boxes, "heavy", random.Random("x"))
    assert a.tobytes() == b.tobytes() and ba == bb
    W, H = a.size
    for k, bx in ba.items():
        assert 0 <= bx[0] < bx[2] <= W and 0 <= bx[1] < bx[3] <= H


def test_rotation_box_math():
    from PIL import Image, ImageDraw
    import numpy as np
    im = Image.new("RGB", (500, 300), "white")
    ImageDraw.Draw(im).rectangle((100, 50, 140, 70), fill="black")
    out, b = perturb.rotate_with_boxes(im, {"k": (100, 50, 141, 71)}, 4, fill=(255, 255, 255))
    ys, xs = np.nonzero(np.asarray(out.convert("L")) < 128)
    x0, y0, x1, y1 = b["k"]
    assert x0 <= xs.min() and y0 <= ys.min() and x1 >= xs.max() and y1 >= ys.max()
    assert (xs.min() - x0) < 4 and (ys.min() - y0) < 4


# ---------------------------------------------------------------- dataset

def test_schema_conformance(built):
    _, m, ds, items = built
    assert items
    for it in items:
        assert set(it) - {"_meta"} >= ITEM_KEYS and not any(k.startswith("_") for k in it)
        assert it["tier"] in questions.TIERS
        a = it["answer"]
        assert a["type"] in ("number", "text", "bool", "unanswerable")
        if a["type"] == "number":
            assert isinstance(a["value"], float) and round(a["value"], 2) == a["value"]
        if a["type"] == "bool":
            assert isinstance(a["value"], bool)
        if a["type"] == "unanswerable":
            assert a["value"] is None and it["tier"] == "abstain"
        assert set(it["variant"]) == {"layout", "lang", "numfmt", "damage", "regime"}
        assert it["validation"]["passed"] is True
        assert set(it["validation"]["checks"]) == {"dual_calc", "visible", "unique", "gstin"}
        assert it["question"].rstrip().endswith((".", "?"))
        assert ("Answer" in it["question"]) or ("format" in it["question"])
        assert (ds / it["image"]).exists()
        assert it["group_id"] == f"{it['invoice_id']}:{it['template_id']}"
        assert it["dataset_id"] == m["dataset_id"]
    assert len({it["item_id"] for it in items}) == len(items)
    for f in ("config.json", "manifest.json", "items.jsonl", "rejected.jsonl", "validation.json", "invoices.jsonl"):
        assert (ds / f).exists()
    man = json.loads((ds / "manifest.json").read_text())
    for k in ("dataset_id", "created_at", "config", "n_items", "n_invoices", "n_rejected", "counts", "content_hash"):
        assert k in man
    for k in ("by_tier", "by_layout", "by_lang", "by_numfmt", "by_damage"):
        assert k in man["counts"]
    assert set(man["counts"]["by_tier"]) == set(questions.TIERS)


def test_required_boxes_inside_image(built):
    from PIL import Image
    _, m, ds, items = built
    invs = {json.loads(x)["invoice_id"]: json.loads(x) for x in (ds / "invoices.jsonl").read_text().splitlines()}
    cache = {}
    for it in items:
        if it["image"] in cache:
            continue
        inv = invs[it["invoice_id"]]
        v = it["variant"]
        img, boxes = render.render_invoice(inv, v["layout"], v["lang"], v["numfmt"])
        dseed = f"damage:{SMALL['seed']}:{inv['invoice_id']}:{questions.variant_key(v)}"
        dimg, dboxes = perturb.apply_damage(img, boxes, v["damage"], random.Random(dseed))
        with Image.open(ds / it["image"]) as on_disk:
            assert on_disk.size == dimg.size
        cache[it["image"]] = (dboxes, dimg.size)
    for it in items:
        if it["image"].endswith("-occ.png"):
            continue
        boxes, (W, H) = cache[it["image"]]
        for f in it["required_fields"]:
            b = boxes[f]
            assert 0 <= b[0] < b[2] <= W and 0 <= b[1] < b[3] <= H


def test_group_answers_identical_across_variants(built):
    _, _, _, items = built
    by_group = {}
    for it in items:
        by_group.setdefault(it["group_id"], set()).add(json.dumps(it["answer"]["value"]))
    assert all(len(v) == 1 for v in by_group.values())
    assert max(len([i for i in items if i["group_id"] == g]) for g in by_group) >= 2


def test_verify_balance(built):
    _, _, ds, items = built
    ver = [it for it in items if it["tier"] == "verify"]
    assert ver
    yes = sum(1 for it in ver if it["answer"]["value"])
    assert abs(yes / len(ver) - 0.5) <= 0.1
    for it in ver:
        expected = it["anomaly"] != questions.VERIFY_ANOMALY[it["template_id"]]
        assert it["answer"]["value"] == expected
    vj = json.loads((ds / "validation.json").read_text())
    assert abs(vj["verify_balance"]["yes_rate"] - 0.5) <= 0.1


def test_abstain_items(built):
    _, _, _, items = built
    ab = [it for it in items if it["tier"] == "abstain"]
    assert any(it["template_id"] == "q_abstain_occluded" for it in ab)
    for it in ab:
        assert it["answer"]["type"] == "unanswerable"
        if it["template_id"] == "q_abstain_occluded":
            assert it["image"].endswith("-occ.png") and it["required_fields"]


def test_validation_gates_reject_bad_items():
    inv = generator.generate_invoice(11)
    v = {"layout": "classic", "lang": "en", "numfmt": "indian", "damage": "clean", "regime": "gst2"}
    img, boxes = render.render_invoice(inv, "classic", "en", "indian")
    item = questions.build_item(inv, "q_grand_total", {}, v, "x.png")
    ok, checks, _ = validate.validate_item(item, inv, boxes, img.size)
    assert ok
    item["answer"]["value"] += 1.0
    ok, checks, reasons = validate.validate_item(item, inv, boxes, img.size)
    assert not ok and not checks["dual_calc"]
    item = questions.build_item(inv, "q_grand_total", {}, v, "x.png")
    ok, checks, _ = validate.validate_item(item, inv, boxes, img.size, occlusion=boxes["printed_totals.grand_total"])
    assert not checks["visible"]
    ok, checks, _ = validate.validate_item(item, inv, {}, img.size)
    assert not checks["visible"]


def test_unique_gate_margin():
    # find an invoice whose top-2 taxable values are within 5%
    for s in range(3000):
        inv = generator.generate_invoice(s)
        if len(inv["items"]) >= 2 and ci.taxable_margin(inv) < 0.05:
            item = questions.build_item(inv, "q_most_expensive_line", {"idx": 0},
                                        {"layout": "classic", "lang": "en", "numfmt": "indian", "damage": "clean"},
                                        "x.png")
            assert not validate.check_unique(item, inv)[0]
            return
    pytest.skip("no close-margin invoice found")


def test_dataset_determinism(built):
    d, m, ds, _ = built
    r = factory.check_determinism(m["dataset_id"], d)
    assert r["identical"], r["mismatches"]
    assert r["n_checked"] > 5


def test_dataset_id_stable():
    a = factory.dataset_id_for(factory.normalize_config(SMALL))
    b = factory.dataset_id_for(factory.normalize_config(dict(SMALL)))
    assert a == b and a.startswith("ds_7_")


def test_sweep_damage(tmp_path):
    cfg = {**SMALL, "n_invoices": 3, "sweep": {"axis": "damage", "values": ["clean", "light", "medium", "heavy"]}}
    m = factory.build_dataset(cfg, str(tmp_path))
    assert set(m["counts"]["by_damage"]) == {"clean", "light", "medium", "heavy"}


def test_make_items_for_invoice_public_api():
    inv = generator.generate_invoice(9, anomaly="total_mismatch")
    img, boxes = render.render_invoice(inv, "modern", "en", "western")
    v = {"layout": "modern", "lang": "en", "numfmt": "western", "damage": "clean", "regime": "gst2"}
    items = questions.make_items_for_invoice(inv, v, "img.png", boxes, random.Random(0))
    assert items and all("_meta" not in it for it in items)
    assert any(it["template_id"] == "q_verify_total" and it["answer"]["value"] is False for it in items)
