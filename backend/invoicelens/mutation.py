"""Mutation testing for the validation gates and the scorer.

    python -m invoicelens mutate <dataset_dir> [--n 200] [--seed 0] [--out docs/validation]

Part 1 - gate mutants. Takes a stratified sample of *accepted* items from a built
dataset, rebuilds the private validation context of each one (template params,
source invoice / chart, independently recomputed chart series, bounding boxes of
the re-rendered damaged image, occlusion rectangle, text heights), checks that the
rebuilt item is identical to the stored one and still passes, and then applies
deliberate corruptions. Every corrupted item is fed to the *unmodified* gate code
(`validate.validate_item` / `charts.validate_chart_item`). A mutant is *killed*
when at least one gate rejects it.

Operators that cannot change anything for a given item (e.g. swapping to another
line whose HSN code happens to be identical) are skipped and counted as
`equivalent_skipped`, so they never inflate the kill rate. Anything that survives
is listed with its reason.

Part 2 - scorer mutants. Replaces `scoring.score` with deliberately broken
versions (always correct, ignores tolerance, accepts any number, ...) and runs the
baselines over every accepted item. The real scorer gives a fixed fingerprint
(oracle 100 %, blind = its reference value, abstain-everything = share of
unanswerable items, minimal-wrong answers 0 %, within-tolerance reads 100 %); a
mutant is *exposed* when any baseline moves away from that fingerprint.
"""
from __future__ import annotations

import copy
import json
import os
import random
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import charts, generator, gst, perturb, questions, render, scoring, validate
from .models import BlindAdapter, format_answer

DAMAGE_SCALE = {"clean": 1.0, "light": 1.0, "medium": 1.0, "heavy": 0.82}  # = factory.DAMAGE_SCALE
_IDX_TEMPLATES = {"q_hsn_of_line", "q_gst_rate_of_item", "q_qty_of_item", "q_rate_of_item", "q_tax_on_item"}


# ------------------------------------------------------------------ context

@dataclass
class Ctx:
    family: str                 # invoice | chart
    item: dict                  # internal item (with _meta)
    src: dict                   # invoice dict or chart dict
    boxes: dict
    size: tuple
    occlusion: Optional[tuple] = None
    heights: dict = field(default_factory=dict)
    rec: Optional[list] = None  # chart: independently recomputed series
    invs_by_id: Optional[dict] = None

    def clone(self) -> "Ctx":
        return Ctx(self.family, copy.deepcopy(self.item), copy.deepcopy(self.src), dict(self.boxes), self.size,
                   self.occlusion, dict(self.heights), copy.deepcopy(self.rec), self.invs_by_id)


def run_gates(ctx: Ctx) -> tuple[bool, dict, list[str]]:
    """The production gate code, unchanged."""
    if ctx.family == "chart":
        return charts.validate_chart_item(ctx.item, ctx.src, ctx.rec, ctx.boxes, ctx.size, ctx.occlusion,
                                          ctx.heights)
    return validate.validate_item(ctx.item, ctx.src, ctx.boxes, ctx.size, ctx.occlusion, ctx.heights)


def _read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_dataset(ds_dir: str) -> dict:
    with open(os.path.join(ds_dir, "config.json")) as f:
        cfg = json.load(f)
    return {"cfg": cfg, "items": _read_jsonl(os.path.join(ds_dir, "items.jsonl")),
            "invoices": _read_jsonl(os.path.join(ds_dir, "invoices.jsonl")),
            "charts": _read_jsonl(os.path.join(ds_dir, "charts.jsonl"))}


def sample_items(items: list[dict], n: int, seed: int = 0) -> list[dict]:
    """Deterministic sample stratified by template (round-robin over templates)."""
    by_t: dict[str, list] = defaultdict(list)
    for it in items:
        by_t[it["template_id"]].append(it)
    rng = random.Random(f"mutate:{seed}")
    for v in by_t.values():
        rng.shuffle(v)
    out, k = [], 0
    while len(out) < min(n, len(items)):
        for tid in sorted(by_t):
            if k < len(by_t[tid]) and len(out) < n:
                out.append(by_t[tid][k])
        k += 1
    return out


def _invoice_params(it: dict, inv: dict) -> dict:
    tid, rf = it["template_id"], it["required_fields"]
    if tid in _IDX_TEMPLATES:
        return {"idx": int(rf[0].split(".")[1])}
    if tid == "q_taxable_excl_item":
        return {"idx": int(rf[-1].split(".")[1])}
    if tid == "q_most_expensive_line":
        return {"idx": 0}            # unused by answer/required/unique
    if tid == "q_abstain_occluded":
        return {"field": it["difficulty"]["occluded"]}
    if questions.TEMPLATES[tid].tier == "verify":
        return questions.TEMPLATES[tid].choose(inv, random.Random(0))
    return {}


class _Renderer:
    """Caches rendered (damaged) images per source + variant."""

    def __init__(self, seed: int):
        self.seed = seed
        self.cache: dict = {}

    def invoice(self, inv: dict, v: dict):
        key = ("inv", inv["invoice_id"], questions.variant_key(v))
        if key not in self.cache:
            img, boxes = render.render_invoice(inv, v["layout"], v["lang"], v["numfmt"])
            dseed = f"damage:{self.seed}:{inv['invoice_id']}:{questions.variant_key(v)}"
            dimg, dboxes = perturb.apply_damage(img, boxes, v["damage"], random.Random(dseed))
            scale = DAMAGE_SCALE.get(v["damage"], 1.0)
            heights = {k: (b[3] - b[1]) * scale for k, b in boxes.items()}
            self.cache[key] = (img, boxes, dimg.size, dboxes, heights, dseed)
        return self.cache[key]

    def chart(self, chart: dict, v: dict):
        key = ("cht", chart["chart_id"], charts.variant_key(v))
        if key not in self.cache:
            img, boxes, hts = charts.render_chart(chart, v)
            dseed = f"damage:{self.seed}:{chart['chart_id']}:{charts.variant_key(v)}"
            dimg, dboxes = perturb.apply_damage(img, boxes, v["damage"], random.Random(dseed))
            scale = DAMAGE_SCALE.get(v["damage"], 1.0)
            heights = {k: h * scale for k, h in hts.items()}
            self.cache[key] = (img, boxes, dimg.size, dboxes, heights, dseed)
        return self.cache[key]

    def occluded(self, src_id: str, img, boxes, field_name: str, damage: str, dseed: str):
        orng = random.Random(f"occlude:{self.seed}:{src_id}:{field_name}")
        oimg = perturb.occlude(img, boxes, field_name, orng)
        b2 = dict(boxes)
        b2[perturb.OCCLUSION_KEY] = perturb.occlusion_rect(boxes[field_name], img.size)
        oimg, ob = perturb.apply_damage(oimg, b2, damage, random.Random(dseed))
        occl = ob.pop(perturb.OCCLUSION_KEY)
        return ob, oimg.size, occl


_COMPARE_KEYS = ("item_id", "question", "answer", "required_fields", "group_id", "image", "tier")


def reconstruct(ds: dict, sample: list[dict]) -> tuple[list[Ctx], list[dict]]:
    """Rebuild the private validation context for each sampled item. Returns
    (contexts, problems); a problem means the rebuilt item differs from the stored
    item or no longer passes the gates (it is then excluded from mutation)."""
    cfg = ds["cfg"]
    seed = cfg["seed"]
    rnd = _Renderer(seed)
    invs = {inv["invoice_id"]: inv for inv in ds["invoices"]}
    chart_list = ds["charts"]
    chart_idx = {c["chart_id"]: i for i, c in enumerate(chart_list)}
    plans: dict[str, dict] = {}
    out, problems = [], []
    for it in sample:
        try:
            if it.get("family") == "chart":
                c = chart_list[chart_idx[it["chart_id"]]]
                if c["chart_id"] not in plans:
                    p = charts.plan_for_chart(c, random.Random(f"chartplan:{seed}:{c['chart_id']}"),
                                              chart_idx[c["chart_id"]],
                                              include_abstain=bool(cfg.get("include_abstain", True)))
                    plans[c["chart_id"]] = dict(p)
                params = plans[c["chart_id"]][it["template_id"]]
                v = it["variant"]
                img, boxes, size, dboxes, heights, dseed = rnd.chart(c, v)
                occl = None
                if it["template_id"] == "c_abstain_legend":
                    dboxes, size, occl = rnd.occluded(c["chart_id"], img, boxes, "legend", v["damage"], dseed)
                internal = charts.build_chart_item(c, it["template_id"], params, v, it["image"], it["dataset_id"])
                ctx = Ctx("chart", internal, c, dboxes, size, occl, heights,
                          charts.recompute_series(c, invs), invs)
            else:
                inv = invs[it["invoice_id"]]
                params = _invoice_params(it, inv)
                v = {k: it["variant"][k] for k in ("layout", "lang", "numfmt", "damage", "regime")}
                img, boxes, size, dboxes, heights, dseed = rnd.invoice(inv, v)
                occl = None
                if it["template_id"] == "q_abstain_occluded":
                    dboxes, size, occl = rnd.occluded(inv["invoice_id"], img, boxes, params["field"],
                                                      v["damage"], dseed)
                internal = questions.build_item(inv, it["template_id"], params, v, it["image"], it["dataset_id"])
                ctx = Ctx("invoice", internal, inv, dboxes, size, occl, heights)
        except Exception as e:  # pragma: no cover - reported, never silently dropped
            problems.append({"item_id": it["item_id"], "problem": f"{type(e).__name__}: {e}"})
            continue
        diff = [k for k in _COMPARE_KEYS if internal.get(k) != it.get(k)]
        if diff:
            problems.append({"item_id": it["item_id"], "problem": f"rebuilt item differs in {diff}"})
            continue
        ok, _, reasons = run_gates(ctx)
        if not ok:
            problems.append({"item_id": it["item_id"], "problem": f"unmutated item rejected: {reasons}"})
            continue
        out.append(ctx)
    return out, problems


# ------------------------------------------------------------------ gate mutation operators
# Each operator: (ctx, rng) -> mutated Ctx | None (not applicable) | "equivalent".

EQUIV = "equivalent"


def _num_answer(ctx):
    return ctx.item["answer"]["type"] == "number" and ctx.item["answer"]["value"] is not None


def _shift(delta=None, factor=None):
    def op(ctx, rng):
        if not _num_answer(ctx):
            return None
        m = ctx.clone()
        v = float(m.item["answer"]["value"])
        nv = round(v * factor, 2) if factor is not None else round(v + delta, 2)
        if nv == v:
            return EQUIV
        m.item["answer"]["value"] = nv
        return m
    return op


def op_bool_flip(ctx, rng):
    if ctx.item["answer"]["type"] != "bool":
        return None
    m = ctx.clone()
    m.item["answer"]["value"] = not m.item["answer"]["value"]
    m.item["answer"]["display"] = "yes" if m.item["answer"]["value"] else "no"
    return m


def op_line_index_swap(ctx, rng):
    """Question asks about line i, answer computed from line j (invoice) / category
    swap (chart lookups)."""
    if ctx.family == "invoice":
        p = ctx.item["_meta"]["params"]
        if ctx.item["template_id"] not in _IDX_TEMPLATES | {"q_taxable_excl_item"}:
            return None
        n = len(ctx.src["printed_items"])
        t = questions.TEMPLATES[ctx.item["template_id"]]
        cands = [j for j in range(n) if j != p["idx"]]
        rng.shuffle(cands)
        for j in cands:
            wrong = t.answer(ctx.src, {**p, "idx": j}, ctx.item["variant"]["numfmt"])
            if wrong["value"] != ctx.item["answer"]["value"]:
                m = ctx.clone()
                m.item["answer"] = wrong
                return m
        return EQUIV if cands else None
    if ctx.item["template_id"] not in ("c_lookup", "c_lookup_series", "c_lookup_share"):
        return None
    t = charts.CHART_TEMPLATES[ctx.item["template_id"]]
    p = ctx.item["_meta"]["params"]
    cands = [c for c in ctx.src["categories"] if c != p["cat"]]
    rng.shuffle(cands)
    for c in cands:
        wrong = t.answer(ctx.src, {**p, "cat": c}, ctx.item["variant"]["numfmt"])
        if wrong["value"] != ctx.item["answer"]["value"]:
            m = ctx.clone()
            m.item["answer"] = wrong
            return m
    return EQUIV if cands else None


def _swap_adjacent(s: str, rng, lo=0, hi=None) -> Optional[str]:
    hi = len(s) - 1 if hi is None else hi
    pos = [i for i in range(lo, hi) if s[i] != s[i + 1]]
    if not pos:
        return None
    i = rng.choice(pos)
    return s[:i] + s[i + 1] + s[i] + s[i + 2:]


def op_gstin_swap_answer(ctx, rng):
    a = ctx.item["answer"]
    if a["type"] != "text" or not scoring.looks_like_gstin(a["value"]):
        return None
    new = _swap_adjacent(a["value"], rng)
    if new is None:
        return EQUIV
    m = ctx.clone()
    m.item["answer"]["value"] = m.item["answer"]["display"] = new
    return m


def op_gstin_swap_source(ctx, rng):
    """Corrupt a GSTIN in the source invoice (adjacent transposition inside the
    15 characters). The seller is used unless the invoice is declared to carry an
    invalid seller GSTIN, in which case the buyer (who must be valid) is used."""
    if ctx.family != "invoice":
        return None
    m = ctx.clone()
    party = "buyer" if m.src.get("anomaly") == "invalid_gstin" else "seller"
    new = _swap_adjacent(m.src[party]["gstin"], rng)
    if new is None:
        return EQUIV
    m.src[party]["gstin"] = new
    return m


def _first_box_field(ctx):
    rf = [f for f in ctx.item["required_fields"] if f in ctx.boxes]
    return rf


def op_box_out_of_bounds(ctx, rng):
    rf = _first_box_field(ctx)
    if not rf:
        return None
    f = rng.choice(rf)
    m = ctx.clone()
    x0, y0, x1, y1 = m.boxes[f]
    w = m.size[0]
    m.boxes[f] = (x0 + (w - x0) - (x1 - x0) // 2, y0, w + (x1 - x0) // 2 + 1, y1)  # straddles right edge
    return m


def op_box_shrunk(ctx, rng):
    if ctx.item["_meta"].get("occlude"):
        return None  # field is fully covered by design; legibility is not asked for
    rf = _first_box_field(ctx)
    if not rf:
        return None
    f = rng.choice(rf)
    m = ctx.clone()
    m.heights[f] = validate.MIN_TEXT_PX - 0.5
    x0, y0, x1, y1 = m.boxes[f]
    m.boxes[f] = (x0, y0, x1, y0 + validate.MIN_TEXT_PX - 1)
    return m


def op_box_occluded(ctx, rng):
    """Non-occlusion item: an ink blot lands on one required field.
    Occlusion-abstain item: the blot only half-covers the field it should hide."""
    rf = _first_box_field(ctx)
    if not rf:
        return None
    m = ctx.clone()
    if ctx.item["_meta"].get("occlude"):
        b = m.boxes[rf[0]]
        m.occlusion = (b[0], b[1], (b[0] + b[2]) / 2, b[3])
        return m
    x0, y0, x1, y1 = m.boxes[rng.choice(rf)]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    m.occlusion = (cx - 3, cy - 3, cx + 3, cy + 3)
    return m


def op_box_missing(ctx, rng):
    rf = _first_box_field(ctx)
    if not rf:
        return None
    m = ctx.clone()
    m.boxes.pop(rng.choice(rf))
    return m


def _recompute_invoice(inv: dict) -> None:
    """Re-derive every computed column after primitives change (keeps a declared
    total_mismatch delta on the printed grand total)."""
    delta = inv["printed_totals"]["grand_total"] - inv["true_totals"]["grand_total"]
    for key, intra in (("items", inv["intra_state"]), ("printed_items", inv["printed_intra_state"])):
        inv[key] = [{**i, **generator.compute_line(i["qty"], i["rate"], i["discount_pct"], i["gst_rate"], intra)}
                    for i in inv[key]]
    inv["true_totals"] = generator.compute_totals(inv["items"])
    pt = generator.compute_totals(inv["printed_items"])
    if inv.get("anomaly") == "total_mismatch":
        pt["grand_total"] += delta
    inv["printed_totals"] = pt


def op_argmax_near_tie(ctx, rng):
    """Make the data itself a near tie (runner-up ~2 % below the winner), keeping
    the source arithmetically consistent so only the `unique` gate can object."""
    tid = ctx.item["template_id"]
    if ctx.family == "invoice":
        if tid != "q_most_expensive_line":
            return None
        m = ctx.clone()
        inv = m.src
        order = sorted(range(len(inv["items"])), key=lambda k: -inv["items"][k]["taxable"])
        top, run = order[0], order[1]
        t = inv["items"][top]
        target = t["taxable"] * 0.98
        for key in ("items", "printed_items"):
            r = inv[key][run]
            r["qty"], r["discount_pct"] = t["qty"], t["discount_pct"]
            r["rate"] = max(50, int(target / max(1, t["qty"]) / (1 - t["discount_pct"] / 100)) // 50 * 50)
        _recompute_invoice(inv)
        if inv["items"][run]["taxable"] >= inv["items"][top]["taxable"]:
            return EQUIV
        return m
    if tid not in ("c_argmax", "c_argmin", "c_argmax_series", "c_argmin_series"):
        return None
    m = ctx.clone()
    s = m.item["_meta"]["params"].get("series", 0) or 0
    vals = m.src["series"][s]["values"]
    top = tid.startswith("c_argmax")
    order = sorted(range(len(vals)), key=lambda k: vals[k], reverse=top)
    w, r = order[0], order[1]
    # ~2 % gap; for small integer counts (pie slab counts) this rounds to an exact tie,
    # which is the closest "near tie" integer data allows
    vals[r] = round(vals[w] * (0.98 if top else 1.02))
    m.rec[s][r] = vals[r]           # the data really is a near tie: both calculators agree
    return m


def op_abstain_given_value(ctx, rng):
    if ctx.item["answer"]["type"] != "unanswerable":
        return None
    m = ctx.clone()
    occ = m.item["_meta"].get("occlude")
    if m.family == "invoice":
        val = m.src.get(occ) if occ and "." not in occ else None
        if occ and "." in occ:
            a, b = occ.split(".")
            val = m.src[a][b]
        val = val or "PO/2026/04417"
        m.item["answer"] = questions.ans_text(str(val))
    else:
        v = m.src["series"][0]["values"][0]
        m.item["answer"] = {"type": "number", "value": float(v), "display": str(v)}
    return m


def _tol_shift(mult):
    def op(ctx, rng):
        a = ctx.item["answer"]
        if ctx.family != "chart" or a["type"] != "number" or not a.get("tolerance"):
            return None
        m = ctx.clone()
        m.item["answer"]["value"] = round(float(a["value"]) + mult * float(a["tolerance"]), 2)
        return m
    return op


def op_chart_series_tamper(ctx, rng):
    if ctx.family != "chart":
        return None
    m = ctx.clone()
    s = rng.randrange(len(m.src["series"]))
    k = rng.randrange(len(m.src["series"][s]["values"]))
    m.src["series"][s]["values"][k] += 1
    return m


def _arith(kind):
    def op(ctx, rng):
        if ctx.family != "invoice":
            return None
        m = ctx.clone()
        inv = m.src
        k = rng.randrange(len(inv["items"]))
        if kind == "line_taxable":
            inv["printed_items"][k]["taxable"] += 100
            inv["items"][k]["taxable"] += 100
        elif kind == "line_tax_paisa":
            comp = "igst" if inv["items"][k]["igst"] else "cgst"
            inv["items"][k][comp] += 1
            pk = "igst" if inv["printed_items"][k]["igst"] else "cgst"
            inv["printed_items"][k][pk] += 1
        elif kind == "grand_total_rupee":
            inv["true_totals"]["grand_total"] += 100
            inv["printed_totals"]["grand_total"] += 100
        elif kind == "anomaly_label":
            inv["anomaly"] = None if inv.get("anomaly") else "total_mismatch"
        elif kind == "intra_flag":
            inv["intra_state"] = not inv["intra_state"]
        return m
    return op


def _competitors(ctx) -> list[str]:
    """Other answer options for a text answer: other line descriptions / state names
    (invoice) or other categories and their aliases (chart)."""
    v = scoring.norm_text(ctx.item["answer"].get("value"))
    if ctx.family == "invoice":
        inv = ctx.src
        opts = [i["description"] for i in inv["printed_items"]]
        if ctx.item["template_id"] == "q_place_of_supply":
            opts += [name for code, (name, _hi) in sorted(gst.STATE_BY_CODE.items())]
    else:
        c = ctx.src
        opts = []
        for cat in c["categories"]:
            forms = [cat] + charts._cat_aliases(c, cat)
            if v not in {scoring.norm_text(f) for f in forms}:   # skip the answer's own aliases
                opts += forms
    return [o for o in opts if scoring.norm_text(o) and scoring.norm_text(o) != v]


def _label_op(where):
    def op(ctx, rng):
        a = ctx.item["answer"]
        if a["type"] != "text" or scoring.looks_like_gstin(a["value"]) or scoring.is_trend_answer(a) \
                or scoring.parse_date(str(a["value"])) is not None:
            return None   # scorer ignores aliases/display for GSTIN, trend and date answers
        comp = _competitors(ctx)
        if not comp:
            return None
        m = ctx.clone()
        wrong = rng.choice(comp)
        if where == "alias":
            m.item["answer"]["aliases"] = list(a.get("aliases") or []) + [wrong]
        else:
            m.item["answer"]["display"] = wrong
        return m
    return op


GATE_OPERATORS: list[tuple[str, str, Callable]] = [
    # name, description, op
    ("num_plus_1_paisa", "numeric answer +0.01", _shift(0.01)),
    ("num_minus_1_paisa", "numeric answer -0.01", _shift(-0.01)),
    ("num_plus_1_rupee", "numeric answer +1", _shift(1.0)),
    ("num_minus_1_rupee", "numeric answer -1", _shift(-1.0)),
    ("num_times_10", "numeric answer x10 (misplaced decimal)", _shift(factor=10)),
    ("line_index_swap", "answer taken from another line / chart category", op_line_index_swap),
    ("bool_flip", "yes/no answer flipped (verify, intra-state, chart verify)", op_bool_flip),
    ("gstin_swap_answer", "adjacent characters of the GSTIN answer swapped", op_gstin_swap_answer),
    ("gstin_swap_source", "adjacent characters of a GSTIN in the source invoice swapped", op_gstin_swap_source),
    ("box_out_of_bounds", "a required box straddles the image edge", op_box_out_of_bounds),
    ("box_shrunk_lt_9px", "a required field's text shrunk below 9 px", op_box_shrunk),
    ("box_occluded", "occlusion covers a required field (or only half-covers the hidden one)", op_box_occluded),
    ("box_missing", "a required field has no box (not rendered)", op_box_missing),
    ("argmax_near_tie", "argmax/argmin data made a near tie (<5 % margin), source kept consistent",
     op_argmax_near_tie),
    ("wrong_alias", "text answer gains an alias naming another option (other line / category / state)",
     _label_op("alias")),
    ("wrong_display", "text answer display replaced by another option", _label_op("display")),
    ("abstain_given_value", "unanswerable item labelled with a concrete value", op_abstain_given_value),
    ("chart_beyond_tol", "chart value label moved by 1.5x the reading tolerance", _tol_shift(1.5)),
    ("chart_within_tol", "chart value label moved by 0.5x the reading tolerance (label must stay exact)",
     _tol_shift(0.5)),
    ("chart_series_tamper", "one plotted value changed by 1 without updating source invoices",
     op_chart_series_tamper),
    ("arith_line_taxable", "line taxable value +1 rupee in the source invoice", _arith("line_taxable")),
    ("arith_line_tax_paisa", "line tax +1 paisa in the source invoice", _arith("line_tax_paisa")),
    ("arith_grand_total", "grand total +1 rupee (true and printed)", _arith("grand_total_rupee")),
    ("arith_anomaly_label", "anomaly label removed / added without changing the document", _arith("anomaly_label")),
    ("arith_intra_flag", "intra-state flag flipped against the state codes", _arith("intra_flag")),
]


# ---- trust-boundary probes: corruptions the gates are *not designed* to see.
# Reported separately and never counted in the kill rate; they document what the
# gates trust (template dependency declarations, renderer fidelity).

def probe_undeclared_dependency(ctx, rng):
    """Hide a field the answer needs *and* drop it from required_fields, i.e. a
    template that forgot to declare a dependency."""
    if ctx.item["_meta"].get("occlude"):
        return None
    rf = _first_box_field(ctx)
    if not rf:
        return None
    f = rng.choice(rf)
    m = ctx.clone()
    m.occlusion = tuple(m.boxes[f])
    m.item["required_fields"] = [x for x in m.item["required_fields"] if x != f]
    return m


def probe_source_drift(ctx, rng):
    """Source text changed after the image was rendered, and the label rebuilt from
    the changed source (label and source agree; the pixels do not)."""
    tid = ctx.item["template_id"]
    m = ctx.clone()
    if ctx.family == "invoice" and tid in ("q_invoice_no", "q_buyer_name"):
        if tid == "q_invoice_no":
            m.src["invoice_no"] = m.src["invoice_no"][:-1] + ("7" if m.src["invoice_no"][-1] != "7" else "3")
        else:
            m.src["buyer"]["name"] = m.src["buyer"]["name"] + " & Sons"
        new = questions.build_item(m.src, tid, m.item["_meta"]["params"], m.item["variant"], m.item["image"],
                                   m.item["dataset_id"])
        m.item["answer"] = new["answer"]
        return m
    if ctx.family == "chart" and tid == "c_title":
        m.src["title"] = m.src["title"] + " (revised)"
        m.item["answer"] = charts.CHART_TEMPLATES[tid].answer(m.src, {}, m.item["variant"]["numfmt"])
        return m
    return None


PROBES: list[tuple[str, str, Callable, str]] = [
    ("undeclared_dependency", "required field occluded and removed from required_fields",
     probe_undeclared_dependency,
     "The visible gate checks exactly the fields a template declares. Declarations are code-reviewed per "
     "template and covered by tests that every required box exists and lies inside the image; a template that "
     "under-declares its evidence would not be caught by the gates."),
    ("source_drift", "source text edited after rendering, label rebuilt from the edited source",
     probe_source_drift,
     "Gates compare labels with an independent recomputation from the *source data*, never with pixels (no OCR "
     "by design). Image-source fidelity rests on the renderer being the single writer of every printed field "
     "plus the determinism gate (byte-identical full rebuild from config)."),
]


def _run_ops(ctxs, ops, seed):
    per_op: dict[str, dict] = {}
    survivors = []
    for name, desc, op in ops:
        st = {"description": desc, "total": 0, "killed": 0, "not_applicable": 0, "equivalent_skipped": 0,
              "killed_by": Counter()}
        for ctx in ctxs:
            rng = random.Random(f"{seed}:{name}:{ctx.item['item_id']}")
            m = op(ctx, rng)
            if m is None:
                st["not_applicable"] += 1
                continue
            if m == EQUIV:
                st["equivalent_skipped"] += 1
                continue
            st["total"] += 1
            ok, checks, reasons = run_gates(m)
            if ok:
                survivors.append({"operator": name, "item_id": ctx.item["item_id"],
                                  "template_id": ctx.item["template_id"]})
            else:
                st["killed"] += 1
                for g, v in checks.items():
                    if not v:
                        st["killed_by"][g] += 1
        st["killed_by"] = dict(sorted(st["killed_by"].items()))
        st["kill_rate"] = round(st["killed"] / st["total"], 4) if st["total"] else None
        per_op[name] = st
    return per_op, survivors


def run_gate_mutation(ctxs: list[Ctx], seed: int = 0) -> dict:
    per_op, survivors = _run_ops(ctxs, GATE_OPERATORS, seed)
    probes, _ = _run_ops(ctxs, [(n, d, o) for n, d, o, _ in PROBES], seed)
    for n, _, _, why in PROBES:
        probes[n]["explanation"] = why
    tot = sum(v["total"] for v in per_op.values())
    killed = sum(v["killed"] for v in per_op.values())
    return {"operators": per_op, "total": tot, "killed": killed,
            "kill_rate": round(killed / tot, 4) if tot else None, "survivors": survivors,
            "trust_boundary_probes": probes}


# ------------------------------------------------------------------ scorer mutants

def _no_tol(item, raw):
    it = copy.deepcopy(item)
    it.get("answer", {}).pop("tolerance", None)
    return scoring.score(it, raw)


def _any_number(item, raw):
    r = scoring.score(item, raw)
    if scoring.answer_type(item) == "number" and r["parsed"] is not None:
        r["correct"] = True
    return r


def _abstain_not_credited(item, raw):
    r = scoring.score(item, raw)
    if scoring.answer_type(item) == "unanswerable":
        r["correct"] = False
    return r


def _abstain_any_answer(item, raw):
    r = scoring.score(item, raw)
    if scoring.answer_type(item) == "unanswerable" and raw:
        r["correct"] = True
    return r


def _bool_inverted(item, raw):
    r = scoring.score(item, raw)
    if scoring.answer_type(item) == "bool" and r["parsed"] is not None:
        r["correct"] = r["parsed"] != bool(item["answer"]["value"])
    return r


def _first_group_only(item, raw):
    """Number parser that stops at the first comma: 1,23,456.78 -> 1."""
    if scoring.answer_type(item) != "number" or raw is None:
        return scoring.score(item, raw)
    return scoring.score(item, str(raw).split(",")[0])


def _substring_text(item, raw):
    r = scoring.score(item, raw)
    a = item.get("answer") or {}
    if a.get("type") == "text" and raw and scoring.norm_text(a.get("value")) in scoring.norm_text(raw):
        r["correct"] = True
    return r


def _wide_paisa_tol(item, raw):
    old = scoring.NUMBER_TOL
    scoring.NUMBER_TOL = 1.0
    try:
        return scoring.score(item, raw)
    finally:
        scoring.NUMBER_TOL = old


def _no_rounding_relax(item, raw):
    """Tolerance check inverted to require |x - y| < tol/1000 for chart reads."""
    a = item.get("answer") or {}
    if a.get("tolerance"):
        it = copy.deepcopy(item)
        it["answer"]["tolerance"] = float(a["tolerance"]) / 1000
        return scoring.score(it, raw)
    return scoring.score(item, raw)


SCORER_MUTANTS: list[tuple[str, str, Callable]] = [
    ("always_correct", "every answer scored correct",
     lambda item, raw: {"parsed": None, "abstained": False, "correct": True}),
    ("always_wrong", "every answer scored wrong",
     lambda item, raw: {"parsed": None, "abstained": False, "correct": False}),
    ("ignore_tolerance", "chart reading tolerance ignored (exact match required)", _no_tol),
    ("tolerance_shrunk", "chart reading tolerance divided by 1000", _no_rounding_relax),
    ("any_number_correct", "any parseable number accepted", _any_number),
    ("paisa_tol_widened", "money tolerance widened from 0.01 to 1.00", _wide_paisa_tol),
    ("abstain_not_credited", "correct abstentions scored wrong", _abstain_not_credited),
    ("abstain_any_answer", "any answer on an unanswerable item scored correct (hallucination rewarded)",
     _abstain_any_answer),
    ("bool_inverted", "yes/no comparison inverted", _bool_inverted),
    ("comma_breaks_number", "number parser stops at the first comma (breaks 1,23,456.78)", _first_group_only),
    ("text_substring", "text answer accepted if it merely contains the expected string", _substring_text),
]


def _minimal_wrong(item) -> str:
    """The smallest answer that must be scored wrong."""
    a = item.get("answer") or {}
    t = a.get("type")
    if t == "unanswerable":
        return "42"
    if t == "bool":
        return "No" if a.get("value") else "Yes"
    if t == "number":
        tol = max(scoring.NUMBER_TOL, float(a.get("tolerance") or 0))
        return f"{float(a['value']) + tol + 0.02:.2f}"
    v = str(a.get("value", ""))
    if scoring.looks_like_gstin(v):
        return v[:-1] + ("A" if v[-1] != "A" else "B")
    if scoring.is_trend_answer(a):
        return {"up": "down", "down": "flat", "flat": "up"}[v.strip().lower()]
    if scoring.parse_date(v) is not None:
        d = scoring.parse_date(v)
        return d.replace(day=d.day % 28 + 1).strftime("%d-%m-%Y")
    return v + " Ltd 7"


def _within_tol(item) -> Optional[str]:
    a = item.get("answer") or {}
    if a.get("type") == "number" and a.get("tolerance"):
        return f"{float(a['value']) + 0.5 * float(a['tolerance']):,.2f}"
    return None


def _baselines(items: list[dict], score_fn: Callable, blind: BlindAdapter) -> dict:
    def acc(answers):
        n = k = 0
        for it, raw in answers:
            if raw is None:
                continue
            n += 1
            k += 1 if score_fn(it, raw)["correct"] else 0
        return round(k / n, 4) if n else None
    return {
        "oracle": acc((it, format_answer(it)) for it in items),
        "blind": acc((it, blind.answer(it, "")) for it in items),
        "abstain_all": acc((it, scoring.ABSTAIN_TOKEN) for it in items),
        "minimal_wrong": acc((it, _minimal_wrong(it)) for it in items),
        "within_tol": acc((it, _within_tol(it)) for it in items),
    }


def run_scorer_mutation(items: list[dict]) -> dict:
    blind = BlindAdapter()
    blind.prepare(items)
    ref = _baselines(items, scoring.score, blind)
    n_unans = sum(1 for it in items if scoring.answer_type(it) == "unanswerable")
    expected = {"oracle": 1.0, "minimal_wrong": 0.0, "within_tol": 1.0,
                "abstain_all": round(n_unans / len(items), 4), "blind": ref["blind"]}
    real_ok = all(ref[k] == expected[k] for k in expected if ref[k] is not None)
    out = {"reference": ref, "expected": expected, "real_scorer_matches_expected": real_ok, "mutants": {}}
    for name, desc, fn in SCORER_MUTANTS:
        b = _baselines(items, fn, blind)
        exposed_by = [k for k in b if b[k] is not None and abs(b[k] - ref[k]) > 1e-9]
        out["mutants"][name] = {"description": desc, **b, "exposed_by": exposed_by, "exposed": bool(exposed_by)}
    out["n_exposed"] = sum(1 for v in out["mutants"].values() if v["exposed"])
    out["n_mutants"] = len(SCORER_MUTANTS)
    return out


# ------------------------------------------------------------------ driver + report

SURVIVOR_NOTES = {
    "gstin_swap_source": "The GSTIN check character (Luhn mod 36) cannot detect every adjacent transposition: "
                         "a swap of two characters whose weighted sums collide yields another *valid* GSTIN. "
                         "If the item does not ask about that GSTIN, the mutated invoice is simply a different, "
                         "valid invoice - an equivalent mutant for the gates (the renderer, not the gates, binds "
                         "the image to the source).",
}


def run(ds_dir: str, n: int = 200, seed: int = 0) -> dict:
    t0 = time.time()
    ds = load_dataset(ds_dir)
    sample = sample_items(ds["items"], n, seed)
    ctxs, problems = reconstruct(ds, sample)
    gate = run_gate_mutation(ctxs, seed)
    scorer = run_scorer_mutation(ds["items"])
    return {
        "dataset_dir": os.path.basename(os.path.normpath(ds_dir)),
        "n_items_in_dataset": len(ds["items"]),
        "n_sampled": len(sample),
        "n_reconstructed": len(ctxs),
        "reconstruction_problems": problems,
        "sample_by_family": dict(Counter(c.family for c in ctxs)),
        "sample_by_tier": dict(sorted(Counter(c.item["tier"] for c in ctxs).items())),
        "gate": gate,
        "scorer": scorer,
        "seconds": round(time.time() - t0, 1),
    }


def _pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def to_markdown(r: dict) -> str:
    g, s = r["gate"], r["scorer"]
    L = ["# Mutation testing report", "",
         f"Generated by `python -m invoicelens mutate samples/datasets/{r['dataset_dir']} --n {r['n_sampled']}` "
         f"in {r['seconds']} s. Source: `backend/invoicelens/mutation.py`.", "",
         "## 1. Gate mutants", "",
         f"Sample: {r['n_sampled']} accepted items (stratified by template) out of {r['n_items_in_dataset']}; "
         f"{r['n_reconstructed']} had their private validation context rebuilt exactly (params, source data, "
         f"re-rendered boxes, occlusion, text heights) and passed the unmodified gates before mutation. "
         f"By family: {r['sample_by_family']}. By tier: {r['sample_by_tier']}.", ""]
    if r["reconstruction_problems"]:
        L += ["Reconstruction problems (excluded):", ""]
        L += [f"- `{p['item_id']}`: {p['problem']}" for p in r["reconstruction_problems"]] + [""]
    L += [f"**Overall kill rate: {g['killed']}/{g['total']} = {_pct(g['kill_rate'])}**", "",
          "| operator | corruption | killed / total | kill rate | caught by gate | n/a | equivalent (skipped) |",
          "|---|---|---|---|---|---|---|"]
    for name, v in g["operators"].items():
        by = ", ".join(f"{k} {c}" for k, c in v["killed_by"].items()) or "-"
        L.append(f"| `{name}` | {v['description']} | {v['killed']}/{v['total']} | {_pct(v['kill_rate'])} | {by} | "
                 f"{v['not_applicable']} | {v['equivalent_skipped']} |")
    L += ["", "*caught by gate* counts every gate that rejected the mutant (one mutant can fail several). "
          "*n/a* = operator does not apply to that item (e.g. no numeric answer). *equivalent (skipped)* = the "
          "operator could not change the item at all (e.g. every other line has the same HSN code), so no mutant "
          "was produced.", "", "### Survivors", ""]
    if not g["survivors"]:
        L += ["None. Every non-equivalent mutant was rejected by at least one gate.", ""]
    else:
        for sv in g["survivors"]:
            L.append(f"- `{sv['operator']}` on `{sv['item_id']}`: {SURVIVOR_NOTES.get(sv['operator'], 'see notes')}")
        L.append("")
    L += ["### Trust-boundary probes (not counted in the kill rate)", "",
          "Corruptions the gates are deliberately not designed to see, run to document what they trust.", "",
          "| probe | corruption | rejected / total | what guards this instead |", "|---|---|---|---|"]
    for name, v in g["trust_boundary_probes"].items():
        L.append(f"| `{name}` | {v['description']} | {v['killed']}/{v['total']} | {v['explanation']} |")
    L += ["", "### Bugs found by this mutation run", "",
          "- **Gate gap (fixed):** for text answers the scorer also accepts `answer.display` and "
          "`answer.aliases`, but `dual_calc` only recomputed `answer.value`. The `wrong_alias` / `wrong_display` "
          "operators (an alias naming another line, state or chart category) initially survived 100 %. Fix: "
          "`validate.check_labels` (called from both `dual_calc` gates) rejects a display/alias that names a "
          "different answer option. Rebuilding the committed samples after the fix gives byte-identical output "
          "(no accepted item was affected). See `docs/validation/manual_fixes.md`.",
          "- **Mutation-operator bugs (fixed in the harness, not the gates):** `argmax_near_tie` first added +1 "
          "after scaling, which on small integer pie counts (2 vs 3) produced a 33 % margin, not a near tie (3 "
          "false survivors); `wrong_alias` first offered the answer's own aliases as \"wrong\" ones (3 equivalent "
          "survivors). Both were equivalent mutants caused by the operator, not gate misses.", ""]
    L += ["## 2. Scorer mutants", "",
          "Each mutant replaces `scoring.score`; the baselines are run over all "
          f"{r['n_items_in_dataset']} accepted items. Baselines: **oracle** (ground-truth answer as a perfect "
          "reader would write it), **blind** (majority answer per template, no image), **abstain_all** (always "
          "`CANNOT_DETERMINE`), **minimal_wrong** (the smallest wrong answer: +0.02 beyond tolerance, flipped "
          "yes/no, last GSTIN character changed, ...), **within_tol** (chart reads 0.5x tolerance off, Indian/western "
          "grouping, must be accepted).", "",
          "| scorer | oracle | blind | abstain_all | minimal_wrong | within_tol | exposed by |",
          "|---|---|---|---|---|---|---|"]
    ref = s["reference"]
    L.append(f"| **real scorer** | {_pct(ref['oracle'])} | {_pct(ref['blind'])} | {_pct(ref['abstain_all'])} | "
             f"{_pct(ref['minimal_wrong'])} | {_pct(ref['within_tol'])} | (reference) |")
    for name, v in s["mutants"].items():
        L.append(f"| `{name}` - {v['description']} | {_pct(v['oracle'])} | {_pct(v['blind'])} | "
                 f"{_pct(v['abstain_all'])} | {_pct(v['minimal_wrong'])} | {_pct(v['within_tol'])} | "
                 f"{', '.join(v['exposed_by']) or '**SURVIVED**'} |")
    L += ["", f"**{s['n_exposed']}/{s['n_mutants']} scorer mutants exposed.** The real scorer matches the expected "
          f"fingerprint: {s['real_scorer_matches_expected']} (oracle 100 %, minimal_wrong 0 %, within_tol 100 %, "
          f"abstain_all = share of unanswerable items {_pct(s['expected']['abstain_all'])}).", "",
          "Note: the oracle alone cannot expose a scorer that is too *lenient* (always_correct, any_number_correct, "
          "paisa_tol_widened, text_substring, abstain_any_answer still give the oracle 100 %). Those are exposed by "
          "the blind baseline rising above its reference and by minimal_wrong rising above 0 %. A scorer that is "
          "too *strict* about tolerance is invisible to oracle and blind (both give exact or far-off values) and is "
          "only exposed by the within_tol probe. This is why the evaluation harness reports all baselines together.",
          ""]
    return "\n".join(L)


def write_report(r: dict, out_dir: str) -> tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    jp = os.path.join(out_dir, "mutation_report.json")
    mp = os.path.join(out_dir, "mutation_report.md")
    with open(jp, "w") as f:
        json.dump(r, f, indent=2, ensure_ascii=False, default=str)
    with open(mp, "w") as f:
        f.write(to_markdown(r))
    return jp, mp
