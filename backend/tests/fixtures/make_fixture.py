"""Builds the tiny SPEC-schema fixture dataset `ds_fixture` used by API/metrics tests.

Run: python tests/fixtures/make_fixture.py  (idempotent, deterministic)
"""
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from PIL import Image, ImageDraw  # noqa: E402

from invoicelens import generator, gst  # noqa: E402

DS = "ds_fixture"
OUT = os.path.join(HERE, "data", "datasets", DS)
VARIANTS = [
    {"layout": "classic", "lang": "en", "numfmt": "indian", "damage": "clean", "regime": "gst2"},
    {"layout": "modern", "lang": "bi", "numfmt": "western", "damage": "medium", "regime": "gst2"},
]


def vkey(v):
    return f"{v['layout']}-{v['lang']}-{v['numfmt']}-{v['damage']}"


def questions(inv):
    pt = inv["printed_totals"]
    pi = inv["printed_items"]
    matches = sum(i["total"] for i in pi) + pt["round_off"] == pt["grand_total"]
    return [
        ("q_grand_total", "extract", "What is the grand total payable on this invoice? Answer with the number only.",
         {"type": "number", "value": pt["grand_total"] / 100}, ["printed_totals.grand_total"]),
        ("q_invoice_no", "extract", "What is the invoice number?",
         {"type": "text", "value": inv["invoice_no"]}, ["invoice_no"]),
        ("q_seller_gstin", "extract", "What is the seller's GSTIN?",
         {"type": "text", "value": inv["seller"]["gstin"]}, ["seller.gstin"]),
        ("q_hsn_line1", "lookup", "What is the HSN code of line item 1?",
         {"type": "text", "value": pi[0]["hsn"]}, ["printed_items.0.hsn"]),
        ("q_n_items", "compute", "How many line items are on this invoice?",
         {"type": "number", "value": float(len(pi))}, ["printed_items"]),
        ("q_totals_match", "verify", "Do the line totals add up to the printed grand total? Answer yes or no.",
         {"type": "bool", "value": bool(matches)}, ["printed_totals.grand_total"]),
        ("q_eway_vehicle", "abstain", "What is the vehicle number on the e-way bill?",
         {"type": "unanswerable", "value": None}, []),
    ]


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "images"))
    invoices = [generator.generate_invoice(7, n_items=3),
                generator.generate_invoice(8, n_items=4, anomaly="total_mismatch")]
    items = []
    for inv in invoices:
        for v in VARIANTS:
            fname = f"{inv['invoice_id']}-{vkey(v)}.png"
            img = Image.new("RGB", (320, 200), "white")
            d = ImageDraw.Draw(img)
            d.text((10, 10), f"TAX INVOICE {inv['invoice_no']}", fill="black")
            d.text((10, 40), f"Grand total {gst.format_paise(inv['printed_totals']['grand_total'], v['numfmt'])}",
                   fill="black")
            img.save(os.path.join(OUT, "images", fname), optimize=False)
            for tid, tier, q, ans, req in questions(inv):
                if ans["type"] == "number":
                    ans["display"] = gst.format_paise(round(ans["value"] * 100), v["numfmt"]) \
                        if tid != "q_n_items" else str(int(ans["value"]))
                items.append({
                    "item_id": f"{inv['invoice_id']}-{tid}-{vkey(v)}",
                    "dataset_id": DS,
                    "invoice_id": inv["invoice_id"],
                    "group_id": f"{inv['invoice_id']}:{tid}",
                    "template_id": tid,
                    "tier": tier,
                    "question": q,
                    "answer": dict(ans),
                    "variant": dict(v),
                    "image": f"images/{fname}",
                    "required_fields": req,
                    "anomaly": inv["anomaly"],
                    "difficulty": {"n_items": len(inv["items"]), "damage": v["damage"]},
                    "validation": {"passed": True, "checks": {"dual_calc": True, "visible": True,
                                                               "unique": True, "gstin": True}},
                })
    with open(os.path.join(OUT, "items.jsonl"), "w") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    with open(os.path.join(OUT, "invoices.jsonl"), "w") as f:
        for inv in invoices:
            f.write(json.dumps(inv, ensure_ascii=False) + "\n")
    open(os.path.join(OUT, "rejected.jsonl"), "w").close()
    config = {"seed": 7, "n_invoices": 2, "layouts": ["classic", "modern"], "langs": ["en", "bi"],
              "numfmts": ["indian", "western"], "damages": ["clean", "medium"], "regime": "gst2",
              "anomaly_rate": 0.5, "variants_per_invoice": 2, "include_abstain": True, "sweep": None}
    json.dump(config, open(os.path.join(OUT, "config.json"), "w"), indent=2)

    def count(key):
        c = {}
        for it in items:
            k = it["tier"] if key == "tier" else it["variant"][key]
            c[k] = c.get(k, 0) + 1
        return c
    h = hashlib.sha256(open(os.path.join(OUT, "items.jsonl"), "rb").read()).hexdigest()
    manifest = {"dataset_id": DS, "created_at": "2026-12-06T00:00:00Z", "config": config,
                "n_items": len(items), "n_invoices": len(invoices), "n_rejected": 0,
                "counts": {"by_tier": count("tier"), "by_layout": count("layout"), "by_lang": count("lang"),
                           "by_numfmt": count("numfmt"), "by_damage": count("damage")},
                "content_hash": h}
    json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), indent=2)
    json.dump({"n_items": len(items), "n_rejected": 0, "gates": {}, "blind": {}},
              open(os.path.join(OUT, "validation.json"), "w"), indent=2)
    print("wrote", OUT, len(items), "items")


if __name__ == "__main__":
    main()
