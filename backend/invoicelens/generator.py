"""Seeded synthetic GST invoice generator.

`generate_invoice(seed, ...)` is a pure function of its arguments: the same
inputs always give the same invoice dict (repeatability is a judged criterion).

Invoice dict schema (all money in integer paise) is documented in SPEC.md.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from . import gst

ANOMALY_TYPES = ("total_mismatch", "invalid_gstin", "wrong_tax_split")


def compute_line(qty: int, rate: int, discount_pct: int, gst_rate: int, intra: bool) -> dict:
    """Primary calculator for a line. rate is paise per unit."""
    gross = qty * rate
    discount = gst.round_half_up_div(gross * discount_pct, 100)
    taxable = gross - discount
    if intra:
        # CGST and SGST are each half the rate, rounded separately.
        half = gst.round_half_up_div(taxable * gst_rate, 200)
        cgst, sgst, igst = half, half, 0
    else:
        cgst, sgst = 0, 0
        igst = gst.round_half_up_div(taxable * gst_rate, 100)
    return {
        "gross": gross, "discount": discount, "taxable": taxable,
        "cgst": cgst, "sgst": sgst, "igst": igst,
        "total": taxable + cgst + sgst + igst,
    }


def compute_totals(items: list[dict]) -> dict:
    taxable = sum(i["taxable"] for i in items)
    cgst = sum(i["cgst"] for i in items)
    sgst = sum(i["sgst"] for i in items)
    igst = sum(i["igst"] for i in items)
    exact = taxable + cgst + sgst + igst
    grand = gst.round_half_up_div(exact, 100) * 100  # round to whole rupee
    return {
        "taxable": taxable, "cgst": cgst, "sgst": sgst, "igst": igst,
        "total_tax": cgst + sgst + igst, "exact_total": exact,
        "round_off": grand - exact, "grand_total": grand,
    }


def _party(rng, names, state_code, valid=True):
    sname, shindi = gst.STATE_BY_CODE[state_code]
    return {
        "name": rng.choice(names),
        "gstin": gst.make_gstin(rng, state_code, valid=valid),
        "state_code": state_code,
        "state": sname,
        "state_hi": shindi,
        "address": f"{rng.randint(1, 450)}, {rng.choice(gst.STREETS)}, {sname}",
    }


def generate_invoice(seed: int, *, n_items: int | None = None, regime: str = "gst2",
                     anomaly: str | None = None, intra: bool | None = None) -> dict:
    """Generate one invoice.

    anomaly: None or one of ANOMALY_TYPES. Anomalies only change the *printed*
    values / identifiers; `true_totals` always holds the correct arithmetic.
    """
    rng = random.Random(f"invoice:{seed}")
    if n_items is None:
        n_items = rng.randint(2, 7)
    seller_state = rng.choice(gst.STATES)[0]
    if intra is None:
        intra = rng.random() < 0.55
    buyer_state = seller_state if intra else rng.choice(
        [s[0] for s in gst.STATES if s[0] != seller_state])

    seller = _party(rng, gst.SELLER_NAMES, seller_state,
                    valid=(anomaly != "invalid_gstin"))
    buyer = _party(rng, gst.BUYER_NAMES, buyer_state)
    # make sure seller and buyer names differ
    while buyer["name"] == seller["name"]:
        buyer["name"] = rng.choice(gst.BUYER_NAMES)

    catalogue = rng.sample(gst.HSN_CATALOGUE, k=min(n_items, len(gst.HSN_CATALOGUE)))
    items = []
    for sl, (hsn, desc, unit, (lo, hi), rates) in enumerate(catalogue, start=1):
        qty = rng.choice([1, 1, 2, 3, 4, 5, 6, 10, 12, 24]) if lo < 5000 else rng.choice([1, 1, 2, 3])
        rate = rng.randint(lo * 100, hi * 100)
        rate -= rate % 50  # prices end in .00 or .50
        discount_pct = rng.choice([0, 0, 0, 2, 5, 10])
        gst_rate = rates[regime]
        line = compute_line(qty, rate, discount_pct, gst_rate, intra)
        items.append({
            "sl": sl, "description": desc, "hsn": hsn, "unit": unit, "qty": qty,
            "rate": rate, "discount_pct": discount_pct, "gst_rate": gst_rate, **line,
        })

    true_totals = compute_totals(items)
    printed_items = [dict(i) for i in items]
    printed_totals = dict(true_totals)
    printed_split_intra = intra
    if anomaly == "total_mismatch":
        delta = rng.choice([-1, 1]) * rng.choice([1000, 5000, 10000, 50000, 100000])
        if printed_totals["grand_total"] + delta <= 0:
            delta = abs(delta)
        printed_totals["grand_total"] += delta
    elif anomaly == "wrong_tax_split":
        # Charge the wrong kind of tax for the place of supply.
        printed_split_intra = not intra
        printed_items = [
            {**i, **compute_line(i["qty"], i["rate"], i["discount_pct"], i["gst_rate"],
                                 printed_split_intra)}
            for i in items
        ]
        printed_totals = compute_totals(printed_items)

    start = date(2026, 4, 1)
    inv_date = start + timedelta(days=rng.randint(0, 240))
    prefix = "".join(w[0] for w in seller["name"].split()[:2]).upper()
    return {
        "invoice_id": f"INV{seed:06d}",
        "seed": seed,
        "regime": regime,
        "invoice_no": f"{prefix}/{inv_date.year % 100}-{inv_date.year % 100 + 1}/{rng.randint(100, 9999):04d}",
        "date": inv_date.isoformat(),
        "seller": seller,
        "buyer": buyer,
        "place_of_supply": buyer_state,
        "intra_state": intra,
        "printed_intra_state": printed_split_intra,
        "items": items,                 # correct arithmetic
        "printed_items": printed_items,  # what the document shows
        "true_totals": true_totals,
        "printed_totals": printed_totals,
        "anomaly": anomaly,
        "payment_terms_days": rng.choice([0, 7, 15, 30, 45]),
    }
