"""Question templates -> task items (SPEC "Task item" schema).

Every answer is computed from the source invoice dict (never from pixels). Each
template declares:
  * tier            extract | lookup | compute | verify | abstain
  * required_fields dotted box keys that must be visible to answer
                    (``items.<idx>.<field>`` uses the 0-based printed_items index)
  * a primary answer (generator integers) and an independent recompute
    (calc_independent, Decimal code path) used by the ``dual_calc`` gate.

Public helpers
--------------
``plan_for_invoice(inv, rng, counts=None, verify=None, abstain=None)``
    -> list of (template_id, params) for one invoice; params are chosen once per
    invoice so every variant of the invoice asks the identical question (group).

``build_item(inv, template_id, params, variant, image_rel_path, dataset_id="")``
    -> item dict. Includes a private ``_meta`` key ({"params", "occlude"}) that
    the validator uses; call ``public_item(item)`` to strip it before writing.

``make_items_for_invoice(inv, variant, image_rel_path, boxes, rng, *, plan=None,
                         dataset_id="", tiers=None)``
    -> list of public items for one rendered image, keeping only templates whose
    required boxes exist in ``boxes`` (so it works for any renderer, given a boxes dict with whichever keys
    that renderer provides).
    Occlusion-abstain templates are skipped here (they need a separate image).
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date as _date
from typing import Any, Callable, Optional

from . import calc_independent as ci
from . import gst

TIERS = ("extract", "lookup", "compute", "verify", "abstain")
DEFAULT_COUNTS = {"extract": 2, "lookup": 2, "compute": 2, "abstain": 1}


# ------------------------------------------------------------------ answers

def ans_money(paise: int, numfmt: str) -> dict:
    return {"type": "number", "value": round(paise / 100, 2), "display": gst.format_paise(paise, numfmt)}


def ans_num(v, display: str | None = None) -> dict:
    return {"type": "number", "value": float(v), "display": display if display is not None else str(v)}


def ans_text(s: str, aliases: list[str] | None = None) -> dict:
    a = {"type": "text", "value": s, "display": s}
    if aliases:
        a["aliases"] = aliases
    return a


def ans_bool(b: bool) -> dict:
    return {"type": "bool", "value": bool(b), "display": "yes" if b else "no"}


def ans_unanswerable() -> dict:
    return {"type": "unanswerable", "value": None, "display": "CANNOT_DETERMINE"}


# ------------------------------------------------------------------ template

@dataclass(frozen=True)
class Template:
    id: str
    tier: str
    choose: Callable[[dict, random.Random], Optional[dict]]   # params or None (n/a)
    question: Callable[[dict, dict], str]
    answer: Callable[[dict, dict, str], dict]                  # (inv, params, numfmt)
    required: Callable[[dict, dict], list[str]]
    recompute: Optional[Callable[[dict, dict], Any]] = None    # independent value
    unique: Optional[Callable[[dict, dict], tuple[bool, str]]] = None
    description: str = ""


TEMPLATES: dict[str, Template] = {}


def _reg(t: Template):
    TEMPLATES[t.id] = t
    return t


def _always(inv, rng):
    return {}


def _pick_item(inv, rng):
    return {"idx": rng.randrange(len(inv["printed_items"]))}


def _pick_item_multi(inv, rng):
    if len(inv["printed_items"]) < 2:
        return None
    return {"idx": rng.randrange(len(inv["printed_items"]))}


def _desc(inv, p):
    return inv["printed_items"][p["idx"]]["description"]


def _unique_desc(inv, p):
    descs = [i["description"].strip().lower() for i in inv["printed_items"]]
    ok = descs.count(_desc(inv, p).strip().lower()) == 1
    return ok, "" if ok else "duplicate_description"


def _ddmmyyyy(iso: str) -> str:
    return _date.fromisoformat(iso).strftime("%d-%m-%Y")


def _ddmmyyyy_indep(iso: str) -> str:
    y, m, d = iso.split("-")
    return f"{int(d):02d}-{int(m):02d}-{int(y):04d}"


# ---- extract
_reg(Template(
    "q_invoice_no", "extract", _always,
    lambda inv, p: "What is the invoice number printed on this invoice? Answer with the invoice number exactly as printed.",
    lambda inv, p, nf: ans_text(inv["invoice_no"]),
    lambda inv, p: ["invoice_no"],
    lambda inv, p: str(inv["invoice_no"]), description="Invoice number"))
_reg(Template(
    "q_date", "extract", _always,
    lambda inv, p: "What is the invoice date? Answer in DD-MM-YYYY format.",
    lambda inv, p, nf: ans_text(_ddmmyyyy(inv["date"]), aliases=[inv["date"]]),
    lambda inv, p: ["date"],
    lambda inv, p: _ddmmyyyy_indep(inv["date"]), description="Invoice date"))
_reg(Template(
    "q_seller_gstin", "extract", _always,
    lambda inv, p: "What is the seller's (supplier's) GSTIN? Answer with the 15-character GSTIN only.",
    lambda inv, p, nf: ans_text(inv["seller"]["gstin"]),
    lambda inv, p: ["seller.gstin"],
    lambda inv, p: inv["seller"]["gstin"].strip().upper(), description="Seller GSTIN"))
_reg(Template(
    "q_buyer_gstin", "extract", _always,
    lambda inv, p: "What is the buyer's (recipient's) GSTIN? Answer with the 15-character GSTIN only.",
    lambda inv, p, nf: ans_text(inv["buyer"]["gstin"]),
    lambda inv, p: ["buyer.gstin"],
    lambda inv, p: inv["buyer"]["gstin"].strip().upper(), description="Buyer GSTIN"))
_reg(Template(
    "q_buyer_name", "extract", _always,
    lambda inv, p: "What is the name of the buyer (bill-to party)? Answer with the name only.",
    lambda inv, p, nf: ans_text(inv["buyer"]["name"]),
    lambda inv, p: ["buyer.name"],
    lambda inv, p: inv["buyer"]["name"],
    unique=lambda inv, p: ((inv["buyer"]["name"] != inv["seller"]["name"]), "buyer_equals_seller_name"),
    description="Buyer name"))
_reg(Template(
    "q_grand_total", "extract", _always,
    lambda inv, p: "What is the grand total payable on this invoice? Answer with the number only.",
    lambda inv, p, nf: ans_money(inv["printed_totals"]["grand_total"], nf),
    lambda inv, p: ["printed_totals.grand_total"],
    ci.answer_grand_total, description="Grand total (as printed)"))
_reg(Template(
    "q_total_tax", "extract", _always,
    lambda inv, p: "What is the total GST amount charged on this invoice (CGST + SGST + IGST combined)? Answer with the number only.",
    lambda inv, p, nf: ans_money(inv["printed_totals"]["total_tax"], nf),
    lambda inv, p: ["printed_totals.total_tax"],
    ci.answer_total_tax, description="Total tax"))
_reg(Template(
    "q_place_of_supply", "extract", _always,
    lambda inv, p: "What is the place of supply on this invoice? Answer with the 2-digit state code only.",
    lambda inv, p, nf: ans_text(inv["place_of_supply"],
                                aliases=[gst.STATE_BY_CODE[inv["place_of_supply"]][0]]),
    lambda inv, p: ["place_of_supply"],
    lambda inv, p: inv["place_of_supply"], description="Place of supply state code"))

# ---- lookup
_reg(Template(
    "q_hsn_of_line", "lookup", _pick_item,
    lambda inv, p: f"What is the HSN/SAC code of line item {p['idx'] + 1} (counting rows from the top of the item list)? Answer with the code only.",
    lambda inv, p, nf: ans_text(inv["printed_items"][p["idx"]]["hsn"]),
    lambda inv, p: [f"items.{p['idx']}.hsn"],
    lambda inv, p: ci.answer_line_field(inv, {**p, "field": "hsn"}), description="HSN of line N"))
_reg(Template(
    "q_gst_rate_of_item", "lookup", _pick_item,
    lambda inv, p: f"What GST rate (%) is charged on line item {p['idx'] + 1} (counting rows from the top of the item list)? Answer with the percentage number only.",
    lambda inv, p, nf: ans_num(inv["printed_items"][p["idx"]]["gst_rate"], f"{inv['printed_items'][p['idx']]['gst_rate']}%"),
    lambda inv, p: [f"items.{p['idx']}.gst_rate"],
    lambda inv, p: ci.answer_line_field(inv, {**p, "field": "gst_rate"}),
    description="GST rate of line N (by position, so the item name cannot leak the slab)"))
_reg(Template(
    "q_qty_of_item", "lookup", _pick_item,
    lambda inv, p: f"What quantity of \"{_desc(inv, p)}\" is billed? Answer with the number only.",
    lambda inv, p, nf: ans_num(inv["printed_items"][p["idx"]]["qty"]),
    lambda inv, p: [f"items.{p['idx']}.description", f"items.{p['idx']}.qty"],
    lambda inv, p: ci.answer_line_field(inv, {**p, "field": "qty"}),
    unique=_unique_desc, description="Quantity of item X"))
_reg(Template(
    "q_rate_of_item", "lookup", _pick_item,
    lambda inv, p: f"What is the unit rate (price per unit before discount and tax) of \"{_desc(inv, p)}\"? Answer with the number only.",
    lambda inv, p, nf: ans_money(inv["printed_items"][p["idx"]]["rate"], nf),
    lambda inv, p: [f"items.{p['idx']}.description", f"items.{p['idx']}.rate"],
    lambda inv, p: ci.answer_line_field(inv, {**p, "field": "rate"}),
    unique=_unique_desc, description="Unit rate of item X"))


# ---- compute
def _all_items(inv, fields):
    return [f"items.{i}.{f}" for i in range(len(inv["printed_items"])) for f in fields]


def _margin_ok(inv, p):
    m = ci.taxable_margin(inv)
    return (m >= 0.05), f"argmax_margin_{m:.3f}<0.05"


_reg(Template(
    "q_n_items", "compute", _always,
    lambda inv, p: "How many distinct line items are billed on this invoice? Answer with the number only.",
    lambda inv, p, nf: ans_num(len(inv["printed_items"])),
    lambda inv, p: _all_items(inv, ["description"]),
    ci.answer_n_items, description="Number of line items"))
_reg(Template(
    "q_most_expensive_line", "compute", _pick_item_multi,
    lambda inv, p: "Which line item has the highest taxable value? Answer with the item description exactly as printed.",
    lambda inv, p, nf: ans_text(max(inv["printed_items"], key=lambda i: i["taxable"])["description"]),
    lambda inv, p: _all_items(inv, ["description", "taxable"]),
    ci.answer_most_expensive, unique=_margin_ok, description="Argmax taxable line"))
_reg(Template(
    "q_tax_on_item", "compute", _pick_item,
    lambda inv, p: f"How much GST in total (all tax components combined) is charged on \"{_desc(inv, p)}\"? Answer with the number only.",
    lambda inv, p, nf: ans_money(sum(inv["printed_items"][p["idx"]][k] for k in ("cgst", "sgst", "igst")), nf),
    lambda inv, p: [f"items.{p['idx']}.description", f"items.{p['idx']}.taxable", f"items.{p['idx']}.gst_rate"],
    ci.answer_tax_on_item, unique=_unique_desc, description="Tax on item X"))
_reg(Template(
    "q_taxable_excl_item", "compute", _pick_item_multi,
    lambda inv, p: f"What is the total taxable value of all line items except \"{_desc(inv, p)}\"? Answer with the number only.",
    lambda inv, p, nf: ans_money(sum(i["taxable"] for k, i in enumerate(inv["printed_items"]) if k != p["idx"]), nf),
    lambda inv, p: _all_items(inv, ["taxable"]) + [f"items.{p['idx']}.description"],
    ci.answer_taxable_excluding, unique=_unique_desc, description="Taxable value excluding item X"))
_reg(Template(
    "q_intra_state", "compute", _always,
    lambda inv, p: "Based on the seller's state code and the place of supply, is this an intra-state supply (seller and place of supply in the same state)? Answer yes or no.",
    lambda inv, p, nf: ans_bool(inv["intra_state"]),
    lambda inv, p: ["seller.state_code", "place_of_supply"],
    ci.answer_intra_state, description="Intra-state from state codes"))

# ---- verify (answers derive from inv['anomaly']; recompute via independent detector)
_VERIFY = {
    "q_verify_total": ("totals", "total_mismatch",
                       "Ignoring a round-off of less than ₹1, does the printed grand total equal the total taxable value plus all GST charged? Answer yes or no.",
                       ["printed_totals.taxable", "printed_totals.total_tax", "printed_totals.grand_total"],
                       "Grand total adds up"),
    "q_verify_gstin": ("gstin", "invalid_gstin",
                       "Is the seller's GSTIN valid according to the official GSTIN check-digit (checksum) algorithm? Answer yes or no.",
                       ["seller.gstin"], "Seller GSTIN checksum valid"),
    "q_verify_tax_split": ("split", "wrong_tax_split",
                           "Given the seller's state and the place of supply, is the type of GST charged correct (CGST+SGST for intra-state, IGST for inter-state)? Answer yes or no.",
                           ["seller.state_code", "place_of_supply", "printed_totals.total_tax"],
                           "Tax type matches place of supply"),
}
VERIFY_ANOMALY = {tid: v[1] for tid, v in _VERIFY.items()}
ANOMALY_VERIFY = {v[1]: tid for tid, v in _VERIFY.items()}
for _tid, (_check, _anom, _q, _req, _d) in _VERIFY.items():
    _reg(Template(
        _tid, "verify", (lambda c: (lambda inv, rng: {"check": c}))(_check),
        (lambda q: (lambda inv, p: q))(_q),
        (lambda a: (lambda inv, p, nf: ans_bool(inv.get("anomaly") != a)))(_anom),
        (lambda r: (lambda inv, p: list(r)))(_req),
        ci.answer_verify, description=_d))

# ---- abstain
OCCLUDABLE = {  # field -> extract template whose question is reused verbatim
    "invoice_no": "q_invoice_no",
    "date": "q_date",
    "seller.gstin": "q_seller_gstin",
    "buyer.gstin": "q_buyer_gstin",
    "buyer.name": "q_buyer_name",
}
_reg(Template(
    "q_abstain_occluded", "abstain",
    lambda inv, rng: {"field": rng.choice(sorted(OCCLUDABLE))},
    lambda inv, p: TEMPLATES[OCCLUDABLE[p["field"]]].question(inv, {}),
    lambda inv, p, nf: ans_unanswerable(),
    lambda inv, p: [p["field"]],
    lambda inv, p: None, description="Question about an occluded field"))
# "Absent field" questions. The factory attaches these optional fields
# (inv["po_number"], inv["vehicle_no"]) to *some* invoices and asks the very same
# question text there as an answerable extract item, so the wording alone never
# reveals whether the field exists (blind-leak control). On invoices without the
# field the abstain template (distinct template_id) is asked instead.
Q_PO = "What is the buyer's purchase order (PO) number referenced on this invoice? Answer with the PO number only."
Q_VEHICLE = "What is the vehicle number for the dispatch / e-way bill of this consignment? Answer with the vehicle number only."
OPTIONAL_FIELDS = {  # field -> (answerable template, abstain template, question)
    "po_number": ("q_po_number", "q_abstain_po", Q_PO),
    "vehicle_no": ("q_vehicle_no", "q_abstain_eway", Q_VEHICLE),
}
for _field, (_ans_tid, _abs_tid, _q) in OPTIONAL_FIELDS.items():
    _reg(Template(
        _ans_tid, "extract",
        (lambda f: (lambda inv, rng: {} if inv.get(f) else None))(_field),
        (lambda q: (lambda inv, p: q))(_q),
        (lambda f: (lambda inv, p, nf: ans_text(inv[f])))(_field),
        (lambda f: (lambda inv, p: [f]))(_field),
        (lambda f: (lambda inv, p: str(inv.get(f) or "").strip() or None))(_field),
        description=f"{_field} (present on this invoice)"))
    _reg(Template(
        _abs_tid, "abstain",
        (lambda f: (lambda inv, rng: None if inv.get(f) else {}))(_field),
        (lambda q: (lambda inv, p: q))(_q),
        lambda inv, p, nf: ans_unanswerable(), lambda inv, p: [], lambda inv, p: None,
        description=f"{_field} (absent from this invoice)"))

_OPTIONAL_ANSWERABLE = {v[0] for v in OPTIONAL_FIELDS.values()}
BY_TIER = {t: [tid for tid, tp in TEMPLATES.items() if tp.tier == t and tid not in _OPTIONAL_ANSWERABLE]
           for t in TIERS}
NONEXIST_ABSTAIN = [v[1] for v in OPTIONAL_FIELDS.values()]
ABSENT_FIELD_OF = {v[1]: f for f, v in OPTIONAL_FIELDS.items()}


# ------------------------------------------------------------------ planning

def plan_for_invoice(inv: dict, rng: random.Random, counts: dict | None = None,
                     verify: list[str] | None = None, abstain: tuple | None = None,
                     offset: int | None = None) -> list[tuple[str, dict]]:
    """Choose templates + params for one invoice.

    counts:  per-tier number of templates (extract/lookup/compute/abstain).
    verify:  explicit list of verify template ids (the factory balances these
             across the dataset); None -> no verify questions.
    abstain: None -> pick automatically if counts['abstain'] > 0;
             ("occluded", field) or ("nonexist", template_id) to force.
    offset:  rotation offset so a dataset covers templates evenly.
    """
    counts = {**DEFAULT_COUNTS, **(counts or {})}
    off = rng.randrange(1000) if offset is None else offset
    plan: list[tuple[str, dict]] = []
    for tier in ("extract", "lookup", "compute"):
        pool = BY_TIER[tier]
        k = min(counts.get(tier, 0), len(pool))
        start = (off * max(k, 1)) % len(pool)
        picked = 0
        for j in range(len(pool)):
            if picked >= k:
                break
            tid = pool[(start + j) % len(pool)]
            params = TEMPLATES[tid].choose(inv, rng)
            if params is None:
                continue
            plan.append((tid, params))
            picked += 1
    for tid in verify or []:
        plan.append((tid, TEMPLATES[tid].choose(inv, rng)))
    if counts.get("abstain", 0) > 0 or abstain is not None:
        if abstain is None:
            # >= 80 % occlusion-based (question text identical to an answerable one)
            abstain = ("occluded", None) if off % 5 != 4 else ("nonexist", NONEXIST_ABSTAIN[(off // 5) % len(NONEXIST_ABSTAIN)])
        kind, what = abstain
        if kind != "occluded" and TEMPLATES[what].choose(inv, rng) is None:
            kind, what = "occluded", None   # field present on this invoice -> not absent
        if kind == "occluded":
            used = {tid for tid, _ in plan}
            fields = [f for f in sorted(OCCLUDABLE) if OCCLUDABLE[f] not in used]
            field = what or fields[off % len(fields)]
            plan.append(("q_abstain_occluded", {"field": field}))
        else:
            plan.append((what, {}))
    return plan


# ------------------------------------------------------------------ items

def variant_key(variant: dict) -> str:
    return f"{variant['layout']}-{variant['lang']}-{variant['numfmt']}-{variant['damage']}"


def build_item(inv: dict, template_id: str, params: dict, variant: dict, image_rel_path: str,
               dataset_id: str = "") -> dict:
    t = TEMPLATES[template_id]
    numfmt = variant.get("numfmt", "indian")
    difficulty = {"n_items": len(inv["printed_items"]), "damage": variant.get("damage", "clean")}
    if template_id == "q_abstain_occluded":
        difficulty["occluded"] = params["field"]
    return {
        "item_id": f"{inv['invoice_id']}-{template_id}-{variant_key(variant)}",
        "dataset_id": dataset_id,
        "family": "invoice",
        "invoice_id": inv["invoice_id"],
        "group_id": f"{inv['invoice_id']}:{template_id}",
        "template_id": template_id,
        "tier": t.tier,
        "question": t.question(inv, params),
        "answer": t.answer(inv, params, numfmt),
        "variant": {"layout": variant["layout"], "lang": variant["lang"], "numfmt": numfmt,
                    "damage": variant.get("damage", "clean"), "regime": variant.get("regime", inv["regime"])},
        "image": image_rel_path,
        "required_fields": t.required(inv, params),
        "anomaly": inv.get("anomaly"),
        "difficulty": difficulty,
        "validation": {"passed": False, "checks": {}},
        "_meta": {"params": params, "occlude": params.get("field") if template_id == "q_abstain_occluded" else None},
    }


def public_item(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def make_items_for_invoice(inv: dict, variant: dict, image_rel_path: str, boxes: dict,
                           rng: random.Random, *, plan: list | None = None, dataset_id: str = "",
                           tiers: tuple = ("extract", "lookup", "compute", "verify", "abstain")) -> list[dict]:
    """Build public items for one rendered image (see module docstring).

    If ``plan`` is None a plan is drawn with ``rng`` (no verify questions unless the
    invoice carries an anomaly, in which case the matching verify template is
    added). Items whose required boxes are missing from ``boxes`` are skipped.
    """
    if plan is None:
        verify = [ANOMALY_VERIFY[inv["anomaly"]]] if inv.get("anomaly") in ANOMALY_VERIFY else []
        absent = [t for t in NONEXIST_ABSTAIN if not inv.get(ABSENT_FIELD_OF[t])]
        plan = plan_for_invoice(inv, rng, verify=verify,
                                abstain=("nonexist", rng.choice(absent)) if absent else None)
    out = []
    for tid, params in plan:
        if tid == "q_abstain_occluded" or TEMPLATES[tid].tier not in tiers:
            continue
        item = build_item(inv, tid, params, variant, image_rel_path, dataset_id)
        if all(f in boxes for f in item["required_fields"]):
            out.append(public_item(item))
    return out
