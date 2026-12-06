"""Independent second calculator.

Deliberately a *different code path* from generator.compute_line / compute_totals:

* works in rupees with `decimal.Decimal` and explicit ROUND_HALF_UP quantisation
  (the primary calculator works in integer paise with divmod rounding);
* recomputes everything from the primitive printed fields only
  (qty, rate, discount_pct, gst_rate) plus the state codes - it never trusts the
  generator's derived columns (gross/discount/taxable/tax/total);
* has its own GSTIN check-digit implementation (table-driven, written from the
  published algorithm, not imported from gst.py).

`verify_invoice(inv)` cross-checks a whole invoice dict; the `answer_*` helpers
recompute any numeric/bool answer used by question templates so the
`dual_calc` validation gate can compare the two code paths.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, getcontext

getcontext().prec = 40

CENT = Decimal("0.01")
RUPEE = Decimal("1")
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_VALUE = {c: i for i, c in enumerate(_ALPHABET)}


def _q(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def to_rupees(paise: int) -> Decimal:
    return (Decimal(int(paise)) / 100).quantize(CENT)


def to_paise(rupees: Decimal) -> int:
    return int((rupees * 100).to_integral_value(rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- GSTIN

def gstin_check_digit(first14: str) -> str:
    """Independent implementation: weights cycle 1,2; product folded base-36."""
    s = first14.upper()
    acc = 0
    for pos, ch in enumerate(s):
        weight = 1 if pos % 2 == 0 else 2
        prod = _VALUE[ch] * weight
        q, r = divmod(prod, 36)
        acc += q + r
    rem = acc % 36
    return _ALPHABET[0 if rem == 0 else 36 - rem]


def gstin_valid(gstin: str) -> bool:
    g = (gstin or "").strip().upper()
    if len(g) != 15 or not all(c in _VALUE for c in g):
        return False
    if not g[:2].isdigit():
        return False
    pan = g[2:12]
    if not (pan[:5].isalpha() and pan[5:9].isdigit() and pan[9].isalpha()):
        return False
    if g[13] != "Z":
        return False
    return gstin_check_digit(g[:14]) == g[14]


# ---------------------------------------------------------------- lines

def line(item: dict, intra: bool) -> dict:
    """Recompute one line from primitives. Returns Decimals in rupees."""
    qty = Decimal(int(item["qty"]))
    rate = to_rupees(item["rate"])
    pct = Decimal(int(item["discount_pct"]))
    gst_rate = Decimal(int(item["gst_rate"]))
    value = qty * rate                     # exact to the paisa already
    disc = _q(value * pct / Decimal(100))
    taxable = value - disc
    if intra:
        each = _q(taxable * gst_rate / Decimal(200))
        c, s, i = each, each, Decimal(0)
    else:
        c, s = Decimal(0), Decimal(0)
        i = _q(taxable * gst_rate / Decimal(100))
    return {"gross": value, "discount": disc, "taxable": taxable,
            "cgst": c, "sgst": s, "igst": i, "total": taxable + c + s + i}


def totals(lines: list[dict]) -> dict:
    agg = {k: Decimal(0) for k in ("taxable", "cgst", "sgst", "igst")}
    for ln in lines:
        for k in agg:
            agg[k] += ln[k]
    exact = agg["taxable"] + agg["cgst"] + agg["sgst"] + agg["igst"]
    grand = exact.quantize(RUPEE, rounding=ROUND_HALF_UP)
    return {**agg, "total_tax": agg["cgst"] + agg["sgst"] + agg["igst"],
            "exact_total": exact, "round_off": grand - exact, "grand_total": grand}


def printed_lines(inv: dict) -> list[dict]:
    return [line(it, bool(inv["printed_intra_state"])) for it in inv["printed_items"]]


def true_intra(inv: dict) -> bool:
    return inv["seller"]["state_code"] == inv["place_of_supply"]


def true_lines(inv: dict) -> list[dict]:
    return [line(it, true_intra(inv)) for it in inv["items"]]


# ---------------------------------------------------------------- verify

_LINE_KEYS = ("gross", "discount", "taxable", "cgst", "sgst", "igst", "total")
_TOTAL_KEYS = ("taxable", "cgst", "sgst", "igst", "total_tax", "exact_total", "round_off", "grand_total")


def detect(inv: dict) -> dict:
    """What an auditor can conclude from the *printed* document alone."""
    pl = printed_lines(inv)
    pt = totals(pl)
    printed_grand = to_rupees(inv["printed_totals"]["grand_total"])
    printed_sum = (to_rupees(inv["printed_totals"]["taxable"])
                   + to_rupees(inv["printed_totals"]["cgst"])
                   + to_rupees(inv["printed_totals"]["sgst"])
                   + to_rupees(inv["printed_totals"]["igst"]))
    adds_up = abs(printed_grand - printed_sum) < RUPEE and abs(printed_grand - pt["grand_total"]) < RUPEE
    return {
        "totals_add_up": bool(adds_up),
        "seller_gstin_valid": gstin_valid(inv["seller"]["gstin"]),
        "buyer_gstin_valid": gstin_valid(inv["buyer"]["gstin"]),
        "tax_split_correct": bool(inv["printed_intra_state"]) == true_intra(inv),
    }


def verify_invoice(inv: dict) -> dict:
    """Recompute true and printed lines/totals independently and check that every
    difference between the generator's numbers and ours is explained by the
    declared anomaly. Returns {ok, mismatches, detected}."""
    mm: list[str] = []
    anomaly = inv.get("anomaly")

    # 1. truth: items vs independent recomputation with the true tax split
    if bool(inv["intra_state"]) != true_intra(inv):
        mm.append("intra_state flag disagrees with state codes")
    for idx, (it, ln) in enumerate(zip(inv["items"], true_lines(inv))):
        for k in _LINE_KEYS:
            if to_paise(ln[k]) != it[k]:
                mm.append(f"items.{idx}.{k}: gen={it[k]} indep={to_paise(ln[k])}")
    tt = totals(true_lines(inv))
    for k in _TOTAL_KEYS:
        if to_paise(tt[k]) != inv["true_totals"][k]:
            mm.append(f"true_totals.{k}: gen={inv['true_totals'][k]} indep={to_paise(tt[k])}")

    # 2. printed lines are internally consistent with the printed tax split
    for idx, (it, ln) in enumerate(zip(inv["printed_items"], printed_lines(inv))):
        for k in _LINE_KEYS:
            if to_paise(ln[k]) != it[k]:
                mm.append(f"printed_items.{idx}.{k}: gen={it[k]} indep={to_paise(ln[k])}")
    pt = totals(printed_lines(inv))
    for k in _TOTAL_KEYS:
        if k in ("grand_total",) and anomaly == "total_mismatch":
            continue
        if to_paise(pt[k]) != inv["printed_totals"][k]:
            mm.append(f"printed_totals.{k}: gen={inv['printed_totals'][k]} indep={to_paise(pt[k])}")

    # 3. anomaly semantics
    det = detect(inv)
    expect = {
        "totals_add_up": anomaly != "total_mismatch",
        "seller_gstin_valid": anomaly != "invalid_gstin",
        "buyer_gstin_valid": True,
        "tax_split_correct": anomaly != "wrong_tax_split",
    }
    for k, v in expect.items():
        if det[k] != v:
            mm.append(f"anomaly '{anomaly}': {k} expected {v} got {det[k]}")
    return {"ok": not mm, "mismatches": mm, "detected": det}


# ---------------------------------------------------------------- answer helpers
# Each returns the independently recomputed answer value (rupees float / int /
# bool / str) for a template, given the invoice and the template params.

def _f(d: Decimal) -> float:
    return float(_q(d))


def answer_grand_total(inv, p=None):
    # the *printed* grand total is the answer; independently we can only confirm it
    # when no total_mismatch anomaly is declared, otherwise confirm the declared delta.
    pt = totals(printed_lines(inv))
    printed = to_rupees(inv["printed_totals"]["grand_total"])
    if inv.get("anomaly") == "total_mismatch":
        return _f(printed) if printed != pt["grand_total"] else None
    return _f(pt["grand_total"])


def answer_total_tax(inv, p=None):
    return _f(totals(printed_lines(inv))["total_tax"])


def answer_line_field(inv, p):
    it = inv["printed_items"][p["idx"]]
    f = p["field"]
    if f == "rate":
        return _f(to_rupees(it["rate"]))
    if f in ("qty", "gst_rate", "discount_pct"):
        return float(Decimal(int(it[f])))
    if f == "taxable":
        return _f(printed_lines(inv)[p["idx"]]["taxable"])
    return str(it[f])


def answer_n_items(inv, p=None):
    return float(len(inv["printed_items"]))


def answer_most_expensive(inv, p=None):
    pl = printed_lines(inv)
    best = max(range(len(pl)), key=lambda k: (pl[k]["taxable"], -k))
    return inv["printed_items"][best]["description"]


def taxable_margin(inv) -> float:
    """Relative margin of the top taxable line over the runner-up."""
    vals = sorted((ln["taxable"] for ln in printed_lines(inv)), reverse=True)
    if len(vals) < 2:
        return 1.0
    if vals[1] == 0:
        return 1.0
    return float((vals[0] - vals[1]) / vals[1])


def answer_tax_on_item(inv, p):
    ln = printed_lines(inv)[p["idx"]]
    return _f(ln["cgst"] + ln["sgst"] + ln["igst"])


def answer_taxable_excluding(inv, p):
    pl = printed_lines(inv)
    return _f(sum((ln["taxable"] for k, ln in enumerate(pl) if k != p["idx"]), Decimal(0)))


def answer_intra_state(inv, p=None):
    return true_intra(inv)


def answer_verify(inv, p):
    det = detect(inv)
    return {"totals": det["totals_add_up"], "gstin": det["seller_gstin_valid"],
            "split": det["tax_split_correct"]}[p["check"]]
