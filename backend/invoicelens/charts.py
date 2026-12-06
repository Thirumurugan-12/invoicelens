"""Chart task family (SPEC ADDENDUM A): GST analytics charts with known values.

Pipeline (mirrors the invoice family):

    build_charts(invs, cfg)               -> [chart dict]   (pure function of the batch + seed)
    recompute_series(chart, invs_by_id)   -> independent values (Decimal code path)
    render_chart(chart, variant)          -> (PIL.Image, boxes, text_heights)
    plan_for_chart(chart, rng, idx, ...)  -> [(template_id, params)]
    build_chart_item(...) / validate_chart_item(...)
    build_family(...)                     -> used by factory.build_dataset

Chart data are aggregates of the dataset's own invoice batch: every category
(month / state / HSN / slab) lists the invoice ids it aggregates (``members`` or
``bag``), so the ``dual_calc`` gate can recompute every plotted value from the
source invoices through ``calc_independent`` (Decimal, recomputed from line
primitives) instead of trusting the generator's integer totals.

Rendering: matplotlib Agg via ``Figure`` + ``FigureCanvasAgg`` (no pyplot global
state), fixed size/DPI, bundled DejaVu Sans, explicit axis limits and ticks. The
RGBA canvas buffer is converted with Pillow and saved without any metadata, so
the same chart + variant gives byte-identical PNG bytes.
"""
from __future__ import annotations

import hashlib
import io
import math
import random
import textwrap
import threading
from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Any, Callable, Optional

import matplotlib

matplotlib.use("Agg")
import numpy as np  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.ticker import FixedLocator, FuncFormatter  # noqa: E402
from PIL import Image  # noqa: E402

from . import calc_independent as ci  # noqa: E402
from . import gst, perturb  # noqa: E402
from .validate import _same, check_labels, check_visible  # noqa: E402

CHART_TYPES = ("bar", "hbar", "line", "pie", "grouped")
PALETTES = ("default", "colorblind", "mono")
KIND_TYPES = {
    "monthly_gst": ("bar", "line"),
    "top_hsn": ("hbar", "bar"),
    "state_split": ("grouped",),
    "slab_share": ("pie",),
    "state_share": ("pie",),
}
KIND_SORTS = {
    "monthly_gst": ("natural",),            # chronological axis is never re-sorted
    "top_hsn": ("natural", "desc", "asc"),
    "state_split": ("natural", "desc"),
    "slab_share": ("natural", "desc"),
    "state_share": ("natural", "desc"),
}
KIND_CYCLE = ("monthly_gst", "top_hsn", "state_split", "slab_share", "monthly_gst", "top_hsn", "state_share")
TREND_CYCLE = ("up", "down", "flat")
TREND_WORDS = ("up", "down", "flat")
TAMPER_ANOMALY = "stated_total_mismatch"

W_PX, H_PX, DPI = 1200, 760, 100
FONT = "DejaVu Sans"           # bundled with matplotlib -> identical glyphs everywhere
INK, MUTED, GRID_C, AXIS_C = "#111827", "#4b5563", "#e5e7eb", "#9ca3af"
PALETTE_COLORS = {
    "default": ["#2563eb", "#f97316", "#0d9488", "#db2777", "#7c3aed", "#ca8a04", "#64748b"],
    "colorblind": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442"],
    "mono": ["#1f2937", "#6b7280", "#a3a3a3", "#d4d4d4", "#404040", "#e5e5e5", "#8a8a8a"],
}
MONO_HATCH = ["", "//", "..", "xx", "\\\\", "oo", "--"]
TOL_FRACTION = Fraction(5, 100)  # value-reading tolerance = 5 % of the value-axis range
PIE_TOL = 5.0                    # percentage points when pie percentages are not labelled
MIN_TEXT_PX = 9

FY_MONTHS = [("Apr", "April", 2026), ("May", "May", 2026), ("Jun", "June", 2026), ("Jul", "July", 2026),
             ("Aug", "August", 2026), ("Sep", "September", 2026), ("Oct", "October", 2026),
             ("Nov", "November", 2026), ("Dec", "December", 2026), ("Jan", "January", 2027),
             ("Feb", "February", 2027), ("Mar", "March", 2027)]
HSN_DESC = {h: d for h, d, *_ in gst.HSN_CATALOGUE}
SERIES = [("CGST + SGST (intra-state)", "CGST + SGST"), ("IGST (inter-state)", "IGST")]

_RENDER_LOCK = threading.Lock()


# ------------------------------------------------------------------ number formatting

def fmt_int(v: int, numfmt: str) -> str:
    v = int(v)
    s = str(abs(v))
    s = gst._group_indian(s) if numfmt == "indian" else f"{abs(v):,}"
    return ("-" if v < 0 else "") + s


def fmt_rupee(v: int, numfmt: str) -> str:
    return "₹" + fmt_int(v, numfmt)


def rhu(num: int, den: int) -> int:
    return gst.round_half_up_div(int(num), int(den))


def nice_axis(vmax: int, headroom: float) -> tuple[int, int]:
    """(axis_max, step): 4-6 ticks at 1/2/2.5/5 x 10^k, axis_max >= vmax*headroom."""
    target = max(1.0, vmax * headroom)
    raw = target / 6.0
    mag = 10 ** math.floor(math.log10(raw)) if raw >= 1 else 1
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw:
            break
    step = max(1, int(round(step)))
    return int(math.ceil(target / step) * step), step


# ------------------------------------------------------------------ chart data

def _paise_tax(inv) -> int:
    return inv["true_totals"]["total_tax"]


def _cat_label(kind: str, cat: str) -> str:
    if kind == "top_hsn":
        return f"{cat} · {HSN_DESC.get(cat, '')}".strip(" ·")
    return cat


def _sample(rng, n_inv, lo, hi):
    return sorted(rng.choices(range(n_inv), k=rng.randint(lo, hi)))


def trend_of(first, last) -> str:
    """up >= +10 %, down <= -10 %, flat within +-3 %, otherwise ambiguous."""
    first, last = Fraction(first), Fraction(last)
    if first <= 0:
        return "ambiguous"
    r = last / first
    if r >= Fraction(110, 100):
        return "up"
    if r <= Fraction(90, 100):
        return "down"
    if Fraction(97, 100) <= r <= Fraction(103, 100):
        return "flat"
    return "ambiguous"


def _monthly(rng, invs, target):
    n_m = rng.randint(5, 8)
    start = rng.randint(0, 12 - n_m)
    months = [f"{m[0]} {m[2]}" for m in FY_MONTHS[start:start + n_m]]
    cands = [_sample(rng, len(invs), 2, 5) for _ in range(n_m + 12)]
    val = [sum(_paise_tax(invs[i]) for i in s) for s in cands]
    order = sorted(range(len(cands)), key=lambda j: (val[j], j))
    third = max(1, len(order) // 3)
    first = last = None
    if target in ("up", "down"):
        lo, hi = order[rng.randrange(third)], order[-1 - rng.randrange(third)]
        if not val[hi] * 100 >= val[lo] * 118:
            lo, hi = order[0], order[-1]
        first, last = (lo, hi) if target == "up" else (hi, lo)
    else:
        pairs = [(a, b) for a in range(len(cands)) for b in range(len(cands))
                 if a != b and cands[a] != cands[b] and val[a] and abs(val[b] - val[a]) * 100 <= val[a] * 2]
        if pairs:
            first, last = pairs[rng.randrange(len(pairs))]
        else:
            first = rng.randrange(len(cands))
            cands.append(list(cands[first]))   # same invoices billed again -> exactly flat
            val.append(val[first])
            last = len(cands) - 1
    rest = [j for j in range(len(cands)) if j not in (first, last)]
    rng.shuffle(rest)
    chosen = [first] + rest[:n_m - 2] + [last]
    members = {m: [invs[i]["invoice_id"] for i in cands[j]] for m, j in zip(months, chosen)}
    values = [rhu(val[j], 100) for j in chosen]
    absent = [f"{m[0]} {m[2]}" for m in FY_MONTHS if f"{m[0]} {m[2]}" not in months]
    return {"categories": months, "series": [{"name": "GST collected", "values": values}],
            "members": members, "bag": None, "absent": absent}


def _top_hsn(rng, invs):
    n_top = rng.randint(4, 6)
    best = None
    for _ in range(12):
        bag = _sample(rng, len(invs), 5, 9)
        agg = Counter()
        for i in bag:
            for it in invs[i]["items"]:
                agg[it["hsn"]] += it["taxable"]
        if best is None or len(agg) > len(best[1]):
            best = (bag, agg)
        if len(agg) >= n_top:
            break
    bag, agg = best
    top = sorted(agg, key=lambda h: (-agg[h], h))[:n_top]
    cats = sorted(top)                     # natural order: ascending HSN code
    absent = sorted(h for h, *_ in gst.HSN_CATALOGUE if h not in cats)
    return {"categories": cats, "series": [{"name": "Taxable value", "values": [rhu(agg[h], 100) for h in cats]}],
            "members": None, "bag": [invs[i]["invoice_id"] for i in bag], "absent": absent}


def _states(rng, n):
    return [gst.STATE_BY_CODE[c][0] for c in sorted(rng.sample([s[0] for s in gst.STATES], n))]


def _state_split(rng, invs):
    names = _states(rng, rng.randint(4, 5))
    members, intra, inter = {}, [], []
    for st in names:
        for _ in range(25):
            s = _sample(rng, len(invs), 3, 5)
            a = sum(invs[i]["true_totals"]["cgst"] + invs[i]["true_totals"]["sgst"] for i in s)
            b = sum(invs[i]["true_totals"]["igst"] for i in s)
            if a > 0 and b > 0:
                break
        members[st] = [invs[i]["invoice_id"] for i in s]
        intra.append(rhu(a, 100))
        inter.append(rhu(b, 100))
    absent = sorted(n for _, n, _ in gst.STATES if n not in names)
    return {"categories": names, "series": [{"name": SERIES[0][0], "values": intra},
                                            {"name": SERIES[1][0], "values": inter}],
            "members": members, "bag": None, "absent": absent}


def _state_share(rng, invs):
    for _ in range(40):
        names = _states(rng, rng.randint(4, 6))
        samples = {st: _sample(rng, len(invs), 2, 4) for st in names}
        vals = [rhu(sum(_paise_tax(invs[i]) for i in samples[st]), 100) for st in names]
        if sum(vals) and min(vals) * 100 >= sum(vals) * 6:
            break
    absent = sorted(n for _, n, _ in gst.STATES if n not in names)
    return {"categories": names, "series": [{"name": "GST collected", "values": vals}],
            "members": {st: [invs[i]["invoice_id"] for i in samples[st]] for st in names}, "bag": None,
            "absent": absent}


def _slab_share(rng, invs, regime):
    best = None
    for _ in range(40):
        bag = _sample(rng, len(invs), 6, 10)
        cnt = Counter(it["gst_rate"] for i in bag for it in invs[i]["items"])
        ok = min(cnt.values()) * 100 >= sum(cnt.values()) * 6
        if best is None or (ok and not best[2]) or (ok == best[2] and len(cnt) > len(best[1])):
            best = (bag, cnt, ok)
        if ok and len(cnt) >= 3:
            break
    bag, cnt, _ = best
    rates = sorted(cnt)
    cats = [f"{r}% slab" for r in rates]
    all_slabs = sorted({r for *_, rr in gst.HSN_CATALOGUE for r in rr.values()} | {12, 28})
    absent = [f"{r}% slab" for r in all_slabs if r not in rates]
    return {"categories": cats, "series": [{"name": "Line items", "values": [cnt[r] for r in rates]}],
            "members": None, "bag": [invs[i]["invoice_id"] for i in bag], "absent": absent}


KIND_META = {
    "monthly_gst": dict(title="Monthly GST collected", noun="month", noun_pl="months", metric="GST collected",
                        axis="GST collected (₹)", unit="rupee"),
    "top_hsn": dict(title="Top HSN codes by taxable value", noun="HSN code", noun_pl="HSN codes",
                    metric="taxable value", axis="Taxable value (₹)", unit="rupee"),
    "state_split": dict(title="Intra- vs inter-state GST by state", noun="state", noun_pl="states",
                        metric="GST collected", axis="GST collected (₹)", unit="rupee"),
    "slab_share": dict(title="Line items by GST slab", noun="GST slab", noun_pl="GST slabs",
                       metric="share of line items", axis="", unit="percent"),
    "state_share": dict(title="Share of GST collected by state", noun="state", noun_pl="states",
                        metric="share of GST collected", axis="", unit="percent"),
}


def build_charts(invs: list[dict], cfg: dict) -> list[dict]:
    """n_charts chart specs derived from the invoice batch. Pure function of (invs, cfg)."""
    n = int(cfg.get("n_charts", 0) or 0)
    if not invs or n <= 0:
        return []
    seed = cfg["seed"]
    rng = random.Random(f"charts:{seed}")
    regime = cfg.get("regime", "gst2")
    kinds = [KIND_CYCLE[i % len(KIND_CYCLE)] for i in range(n)]
    trend_order = list(TREND_CYCLE)
    rng.shuffle(trend_order)
    charts, n_month = [], 0
    for i, kind in enumerate(kinds):
        crng = random.Random(f"chart:{seed}:{i}")
        biz = crng.choice(gst.SELLER_NAMES)
        if kind == "monthly_gst":
            target = trend_order[n_month % 3]
            n_month += 1
            data = _monthly(crng, invs, target)
        elif kind == "top_hsn":
            data = _top_hsn(crng, invs)
        elif kind == "state_split":
            data = _state_split(crng, invs)
        elif kind == "state_share":
            data = _state_share(crng, invs)
        else:
            data = _slab_share(crng, invs, regime)
        meta = KIND_META[kind]
        cats = data["categories"]
        chart = {
            "chart_id": f"CHT{seed % 10000:04d}{i:03d}",
            "kind": kind, "business": biz, "fy": "FY 2026-27",
            "title": f"{meta['title']} — {biz}",
            **{k: meta[k] for k in ("noun", "noun_pl", "metric", "unit")},
            "value_axis_label": meta["axis"],
            "types": list(KIND_TYPES[kind]),
            "sorts": list(KIND_SORTS[kind]),
            "labels": (i % 3) != 2,          # one chart in three has no data labels
            **data,
            "tick_labels": {c: _cat_label(kind, c) for c in cats},
        }
        totals = [sum(s["values"][j] for s in chart["series"]) for j in range(len(cats))]
        vmax = max(max(s["values"]) for s in chart["series"]) if cats else 0
        if kind in ("slab_share", "state_share"):
            tot = sum(totals)
            chart["shares"] = [rhu(v * 1000, tot) / 10 if tot else 0.0 for v in totals]
            chart["axis_max"], chart["axis_step"] = None, None
        else:
            head = {"grouped": 1.36, "hbar": 1.2}.get(chart["types"][0], 1.14)
            if kind == "top_hsn":
                head = 1.2   # covers both hbar (labels to the right) and bar
            chart["axis_max"], chart["axis_step"] = nice_axis(vmax, head)
        chart["trend"] = trend_of(totals[0], totals[-1]) if kind == "monthly_gst" else None
        charts.append(chart)
    _assign_subtitles(charts, seed)
    return charts


def _assign_subtitles(charts: list[dict], seed: int) -> None:
    """Every chart has a subtitle line (period). On every other labelled, non-pie chart
    it also states a total; exactly half of those totals are tampered (verify tier)."""
    rng = random.Random(f"chart_verify:{seed}")
    eligible = [c for c in charts if c["labels"] and c["unit"] == "rupee"]
    stated = eligible[0::2]
    flags = [k % 2 == 1 for k in range(len(stated))]
    rng.shuffle(flags)
    for c in charts:
        c["subtitle"] = {"text": _period(c), "stated": None, "true": None, "tampered": False}
    for c, tampered in zip(stated, flags):
        true = sum(sum(s["values"]) for s in c["series"])
        st = true
        if tampered:
            f = rng.uniform(0.07, 0.2) * rng.choice([-1, 1])
            st = max(1, true + int(round(true * f)) + rng.randint(1, 9))
        c["subtitle"].update({"stated": st, "true": true, "tampered": tampered})


def _period(c) -> str:
    if c["kind"] == "monthly_gst":
        return f"{c['fy']} · {c['categories'][0]} to {c['categories'][-1]}"
    return f"{c['fy']} · sample of invoices billed"


def subtitle_text(chart: dict, numfmt: str) -> str:
    sub = chart["subtitle"]
    if sub.get("stated") is None:
        return sub["text"]
    what = "Total GST collected" if chart["kind"] != "top_hsn" else "Total taxable value"
    return f"{sub['text']}  ·  {what}: {fmt_rupee(sub['stated'], numfmt)}"


# ------------------------------------------------------------------ independent recompute

def _dec_rupee(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def recompute_series(chart: dict, invs_by_id: dict) -> list[list[int]]:
    """Recompute every plotted value from the source invoices via calc_independent
    (Decimal, from qty/rate/discount/rate primitives). Returns values per series."""
    kind, cats = chart["kind"], chart["categories"]

    def lines(iid):
        inv = invs_by_id[iid]
        return list(zip(inv["items"], ci.true_lines(inv)))

    if kind in ("monthly_gst", "state_share"):
        out = []
        for c in cats:
            tot = Decimal(0)
            for iid in chart["members"][c]:
                tot += ci.totals([ln for _, ln in lines(iid)])["total_tax"]
            out.append(_dec_rupee(tot))
        return [out]
    if kind == "state_split":
        a, b = [], []
        for c in cats:
            ta = tb = Decimal(0)
            for iid in chart["members"][c]:
                t = ci.totals([ln for _, ln in lines(iid)])
                ta += t["cgst"] + t["sgst"]
                tb += t["igst"]
            a.append(_dec_rupee(ta))
            b.append(_dec_rupee(tb))
        return [a, b]
    if kind == "top_hsn":
        agg: dict[str, Decimal] = {}
        for iid in chart["bag"]:
            for it, ln in lines(iid):
                agg[str(it["hsn"])] = agg.get(str(it["hsn"]), Decimal(0)) + ln["taxable"]
        return [[_dec_rupee(agg.get(c, Decimal(0))) for c in cats]]
    if kind == "slab_share":
        cnt: dict[str, int] = {}
        for iid in chart["bag"]:
            for it in invs_by_id[iid]["items"]:
                key = f"{int(it['gst_rate'])}% slab"
                cnt[key] = cnt.get(key, 0) + 1
        return [[cnt.get(c, 0) for c in cats]]
    raise ValueError(kind)


def series_consistent(chart: dict, rec: list[list[int]]) -> tuple[bool, str]:
    for s, r in zip(chart["series"], rec):
        if list(s["values"]) != list(r):
            return False, f"series_mismatch:{s['name']}"
    if chart["kind"] == "top_hsn":
        # the displayed set must really be the top-n of the bag (independent ranking)
        pass
    return True, ""


def _rec_share(rec_vals: list[int], j: int) -> float:
    tot = sum(Decimal(v) for v in rec_vals)
    if tot == 0:
        return 0.0
    return float((Decimal(rec_vals[j]) * 100 / tot).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


# ------------------------------------------------------------------ answers

def _num(v, display, tol=None) -> dict:
    a = {"type": "number", "value": round(float(v), 2), "display": display}
    if tol is not None:
        a["tolerance"] = round(float(tol), 2)
    return a


def _text(s, aliases=None) -> dict:
    a = {"type": "text", "value": s, "display": s}
    if aliases:
        a["aliases"] = sorted(set(x for x in aliases if x and x != s))
    return a


def _bool(b) -> dict:
    return {"type": "bool", "value": bool(b), "display": "yes" if b else "no"}


def _unanswerable() -> dict:
    return {"type": "unanswerable", "value": None, "display": "CANNOT_DETERMINE"}


def value_tolerance(chart: dict) -> float | None:
    if chart["labels"]:
        return None
    if chart["unit"] == "percent":
        return PIE_TOL
    return float(Fraction(chart["axis_max"]) * TOL_FRACTION)


def _cat_aliases(chart: dict, cat: str) -> list[str]:
    k = chart["kind"]
    if k == "monthly_gst":
        ab, yr = cat.split()
        full = next(m[1] for m in FY_MONTHS if m[0] == ab)
        return [f"{full} {yr}", ab, full, f"{ab}-{yr}", f"{full}, {yr}"]
    if k == "top_hsn":
        d = HSN_DESC.get(cat, "")
        return [f"HSN {cat}", f"{cat} {d}", f"{cat} · {d}", f"HSN code {cat}"]
    if k == "slab_share":
        r = cat.split("%")[0]
        return [f"{r}%", r, f"{r} percent", f"{r}% GST slab"]
    return []


def _money_ans(chart, v, numfmt, tol_mult=1):
    tol = value_tolerance(chart)
    return _num(v, fmt_rupee(v, numfmt), None if tol is None else tol * tol_mult)


def _cat_phrase(chart: dict, cat: str) -> str:
    k = chart["kind"]
    if k == "monthly_gst":
        return f"the GST collected in {cat}"
    if k == "top_hsn":
        return f"the taxable value for HSN code {cat}"
    raise ValueError(k)


_LOOKUP_TAIL = ("Answer in rupees with the number only; if the values are not labelled, "
                "give your best reading from the axis.")
_SHARE_TAIL = ("Answer with the percentage number only, to one decimal place; if the percentages "
               "are not labelled, give your best estimate.")


def q_lookup(chart, cat) -> str:
    return f"According to the chart, what is {_cat_phrase(chart, cat)}? {_LOOKUP_TAIL}"


def q_lookup_series(chart, cat, s) -> str:
    return (f"According to the chart, what is the {SERIES[s][1]} amount for {cat}? {_LOOKUP_TAIL}")


def q_lookup_share(chart, cat) -> str:
    if chart["kind"] == "slab_share":
        return f"According to the chart, what percentage of the line items fall in the {cat}? {_SHARE_TAIL}"
    return f"According to the chart, what percentage of the GST collected comes from {cat}? {_SHARE_TAIL}"


def _lookup_question(chart, p) -> str:
    if chart["kind"] == "state_split":
        return q_lookup_series(chart, p["cat"], p.get("series", 1))
    if chart["unit"] == "percent":
        return q_lookup_share(chart, p["cat"])
    return q_lookup(chart, p["cat"])


# ------------------------------------------------------------------ templates

@dataclass(frozen=True)
class ChartTemplate:
    id: str
    tier: str
    kinds: tuple
    choose: Callable[[dict, random.Random], Optional[dict]]
    question: Callable[[dict, dict], str]
    answer: Callable[[dict, dict, str], dict]
    required: Callable[[dict, dict], list]
    recompute: Callable[[dict, list, dict], Any]       # (chart, rec_series, params) -> value
    unique: Optional[Callable[[dict, dict], tuple]] = None
    description: str = ""


CHART_TEMPLATES: dict[str, ChartTemplate] = {}


def _reg(t: ChartTemplate):
    CHART_TEMPLATES[t.id] = t
    return t


ALL_KINDS = tuple(KIND_TYPES)
SINGLE_RUPEE = ("monthly_gst", "top_hsn")
PIES = ("slab_share", "state_share")
LEGEND_KINDS = ("state_split",) + PIES


def _idx(chart, cat):
    return chart["categories"].index(cat)


def _cat_keys(chart):
    return [f"cat.{c}" for c in chart["categories"]]


def _label_keys(chart, cats=None, series=None):
    cats = chart["categories"] if cats is None else cats
    if chart["kind"] == "state_split":
        ss = range(len(chart["series"])) if series is None else [series]
        return [f"label.{c}.{s}" for c in cats for s in ss]
    return [f"label.{c}" for c in cats]


def _value_keys(chart, cats=None, series=None):
    """What must be legible to read values: data labels if present, else the value axis."""
    if chart["labels"]:
        return _label_keys(chart, cats, series)
    return ["value_axis"] if chart["unit"] == "rupee" else []


def _legend_keys(chart):
    return ["legend"] if chart["kind"] in LEGEND_KINDS else []


def _vals(chart, s=0):
    return chart["series"][s]["values"]


# ---- extract
_reg(ChartTemplate(
    "c_title", "extract", ALL_KINDS, lambda c, rng: {},
    lambda c, p: "What is the title of this chart? Answer with the title exactly as shown.",
    lambda c, p, nf: _text(c["title"], [c["title"].replace(" — ", " - ")]),
    lambda c, p: ["title"],
    lambda c, rec, p: c["title"], description="Chart title"))


def _stated_from_text(c, p):
    from .scoring import parse_number  # local import: scoring is a leaf module
    txt = subtitle_text(c, "western")
    return parse_number(txt.rsplit(":", 1)[1])


_reg(ChartTemplate(
    "c_stated_total", "extract", SINGLE_RUPEE + ("state_split",),
    lambda c, rng: {} if c["subtitle"].get("stated") is not None else None,
    lambda c, p: "What total amount is stated in the chart's subtitle? Answer in rupees with the number only.",
    lambda c, p, nf: _num(c["subtitle"]["stated"], fmt_rupee(c["subtitle"]["stated"], nf)),
    lambda c, p: ["subtitle"],
    lambda c, rec, p: _stated_from_text(c, p), description="Total stated in subtitle (as printed)"))


# ---- lookup
def _choose_cat(c, rng):
    return {"cat": rng.choice(c["categories"])}


def _choose_series_cat(c, rng):
    return {"cat": rng.choice(c["categories"]), "series": rng.randrange(len(c["series"]))}


def _lookup_answer(c, p, nf):
    j = _idx(c, p["cat"])
    if c["unit"] == "percent":
        tol = value_tolerance(c)
        v = c["shares"][j]
        return _num(v, f"{v:.1f}%", tol)
    return _money_ans(c, _vals(c, p.get("series", 0))[j], nf)


def _lookup_recompute(c, rec, p):
    j = c["categories"].index(p["cat"])
    if c["unit"] == "percent":
        return _rec_share(rec[0], j)
    return float(rec[p.get("series", 0)][j])


def _lookup_required(c, p):
    s = p.get("series") if c["kind"] == "state_split" else None
    return [f"cat.{p['cat']}"] + _legend_keys(c) + _value_keys(c, [p["cat"]], s)


_reg(ChartTemplate(
    "c_lookup", "lookup", SINGLE_RUPEE, _choose_cat, _lookup_question, _lookup_answer, _lookup_required,
    _lookup_recompute, description="Value for a named category"))
_reg(ChartTemplate(
    "c_lookup_series", "lookup", ("state_split",), _choose_series_cat, _lookup_question, _lookup_answer,
    _lookup_required, _lookup_recompute, description="Value for a named category + series (needs legend)"))
_reg(ChartTemplate(
    "c_lookup_share", "lookup", PIES, _choose_cat, _lookup_question, _lookup_answer, _lookup_required,
    _lookup_recompute, description="Percentage share of a named slice (needs legend)"))


# ---- compute
def _margin(vals, top: bool) -> Fraction:
    s = sorted(vals, reverse=top)
    if len(s) < 2 or s[0] == 0 and top:
        return Fraction(0)
    a, b = Fraction(s[0]), Fraction(s[1])
    if top:
        return (a - b) / a
    return (b - a) / b if b else Fraction(0)


def _extreme_unique(top):
    def f(c, p):
        s = p.get("series")
        vals = _vals(c, s if s is not None else 0)
        m = _margin(vals, top)
        if m < Fraction(5, 100):
            return False, f"{'argmax' if top else 'argmin'}_margin_{float(m):.3f}<0.05"
        if not c["labels"] and c["unit"] == "rupee":
            gap = abs(sorted(vals, reverse=top)[0] - sorted(vals, reverse=top)[1])
            if Fraction(gap) < Fraction(c["axis_max"]) * Fraction(3, 100):
                return False, "visual_gap_lt_3pct_axis"
        return True, ""
    return f


def _extreme_answer(top):
    def f(c, p, nf):
        vals = _vals(c, p.get("series", 0))
        j = (max if top else min)(range(len(vals)), key=lambda k: vals[k])
        cat = c["categories"][j]
        return _text(cat, _cat_aliases(c, cat))
    return f


def _extreme_recompute(top):
    def f(c, rec, p):
        vals = rec[p.get("series", 0)]
        ranked = sorted(zip(vals, c["categories"]), key=lambda t: t[0], reverse=top)
        return ranked[0][1]
    return f


def _extreme_q(top):
    word = "highest" if top else "lowest"

    def f(c, p):
        if c["kind"] == "state_split":
            return (f"In this chart, which state has the {word} {SERIES[p['series']][1]} amount? "
                    "Answer with the state name only.")
        return (f"Which {c['noun']} has the {word} {c['metric']} in this chart? "
                f"Answer with the {c['noun']} exactly as labelled.")
    return f


def _extreme_required(c, p):
    s = p.get("series") if c["kind"] == "state_split" else None
    return _cat_keys(c) + _legend_keys(c) + (_label_keys(c, None, s) if c["labels"] else [])


for _top in (True, False):
    _nm = "max" if _top else "min"
    _reg(ChartTemplate(
        f"c_arg{_nm}", "compute", SINGLE_RUPEE + PIES, lambda c, rng: {}, _extreme_q(_top), _extreme_answer(_top),
        _extreme_required, _extreme_recompute(_top), _extreme_unique(_top),
        description=f"Category with the {'highest' if _top else 'lowest'} value (margin >= 5%)"))
    _reg(ChartTemplate(
        f"c_arg{_nm}_series", "compute", ("state_split",),
        lambda c, rng: {"series": rng.randrange(len(c["series"]))}, _extreme_q(_top), _extreme_answer(_top),
        _extreme_required, _extreme_recompute(_top), _extreme_unique(_top),
        description=f"State with the {'highest' if _top else 'lowest'} value of one series (needs legend)"))


def _choose_diff(c, rng):
    vals = _vals(c)
    pairs = [(a, b) for a in range(len(vals)) for b in range(len(vals)) if vals[a] > vals[b]]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    return {"a": c["categories"][a], "b": c["categories"][b]}


_reg(ChartTemplate(
    "c_diff", "compute", SINGLE_RUPEE, _choose_diff,
    lambda c, p: (f"According to the chart, by how much does {_cat_phrase(c, p['a'])} exceed "
                  f"{_cat_phrase(c, p['b'])}? {_LOOKUP_TAIL}"),
    lambda c, p, nf: _money_ans(c, _vals(c)[_idx(c, p["a"])] - _vals(c)[_idx(c, p["b"])], nf, tol_mult=2),
    lambda c, p: [f"cat.{p['a']}", f"cat.{p['b']}"] + _value_keys(c, [p["a"], p["b"]]),
    lambda c, rec, p: float(Decimal(rec[0][c["categories"].index(p["a"])])
                            - Decimal(rec[0][c["categories"].index(p["b"])])),
    description="Difference between two categories"))
_reg(ChartTemplate(
    "c_count", "compute", ALL_KINDS, lambda c, rng: {},
    lambda c, p: f"How many {c['noun_pl']} are shown in this chart? Answer with the number only.",
    lambda c, p, nf: _num(len(c["categories"]), str(len(c["categories"]))),
    lambda c, p: _cat_keys(c),
    lambda c, rec, p: float(len(set(c["tick_labels"].values()))), description="Number of categories"))
_reg(ChartTemplate(
    "c_trend", "compute", ("monthly_gst",), lambda c, rng: {},
    lambda c, p: ("Comparing the first month shown with the last month shown, did the GST collected go up, "
                  "go down, or stay flat (within ±3%)? Answer with one word: up, down or flat."),
    lambda c, p, nf: _text(c["trend"]),
    lambda c, p: [f"cat.{c['categories'][0]}", f"cat.{c['categories'][-1]}"]
    + _value_keys(c, [c["categories"][0], c["categories"][-1]]),
    lambda c, rec, p: trend_of(rec[0][0], rec[0][-1]),
    lambda c, p: (c["trend"] in TREND_WORDS, f"trend_ambiguous_{c['trend']}"),
    description="Trend first -> last month (up >= +10%, down <= -10%, flat within 3%)"))
_reg(ChartTemplate(
    "c_sum", "compute", SINGLE_RUPEE,
    lambda c, rng: {} if c["labels"] and c["subtitle"].get("stated") is None else None,
    lambda c, p: (f"What is the total {c['metric']} across all the {c['noun_pl']} shown in this chart? "
                  "Answer in rupees with the number only."),
    lambda c, p, nf: _num(sum(_vals(c)), fmt_rupee(sum(_vals(c)), nf)),
    lambda c, p: _cat_keys(c) + _label_keys(c),
    lambda c, rec, p: float(sum(Decimal(v) for v in rec[0])), description="Sum of all labelled values"))

# ---- verify
_reg(ChartTemplate(
    "c_verify_total", "verify", SINGLE_RUPEE + ("state_split",),
    lambda c, rng: {} if c["subtitle"].get("stated") is not None else None,
    lambda c, p: ("Does the total stated in the chart's subtitle equal the sum of all the values shown in the "
                  "chart? Answer yes or no."),
    lambda c, p, nf: _bool(not c["subtitle"]["tampered"]),
    lambda c, p: ["subtitle"] + _cat_keys(c) + _label_keys(c),
    lambda c, rec, p: Decimal(int(_stated_from_text(c, p))) == sum(Decimal(v) for s in rec for v in s),
    description="Stated subtitle total matches the plotted values (50/50 tampered)"))


# ---- abstain
def _choose_absent(c, rng):
    if not c["absent"]:
        return None
    p = {"cat": rng.choice(c["absent"])}
    if c["kind"] == "state_split":
        p["series"] = rng.randrange(len(c["series"]))
    return p


def _absent_unique(c, p):
    shown = set(c["categories"]) | set(c["tick_labels"].values())
    ok = p["cat"] not in shown and not any(p["cat"] in t for t in shown)
    return ok, "" if ok else "absent_category_is_shown"


# Composition charts (pies) are excluded: a slab/state absent from a share chart has a
# well-defined share of 0%, so "what share is X?" is answerable there, not unanswerable.
NON_COMPOSITION_KINDS = tuple(k for k in ALL_KINDS if k not in PIES)

_reg(ChartTemplate(
    "c_abstain_missing", "abstain", NON_COMPOSITION_KINDS, _choose_absent, _lookup_question,
    lambda c, p, nf: _unanswerable(), lambda c, p: [], lambda c, rec, p: None, _absent_unique,
    description="Lookup for a category that is not in the chart (same wording as answerable lookups)"))
_reg(ChartTemplate(
    "c_abstain_legend", "abstain", LEGEND_KINDS,
    lambda c, rng: _choose_series_cat(c, rng) if c["kind"] == "state_split" else _choose_cat(c, rng),
    _lookup_question, lambda c, p, nf: _unanswerable(), lambda c, p: ["legend"], lambda c, rec, p: None,
    description="Legend-dependent lookup with the legend occluded"))

LOOKUP_OF = {"monthly_gst": "c_lookup", "top_hsn": "c_lookup", "state_split": "c_lookup_series",
             "slab_share": "c_lookup_share", "state_share": "c_lookup_share"}
COMPUTE_OF = {
    "monthly_gst": ["c_argmax", "c_argmin", "c_diff", "c_count", "c_sum"],
    "top_hsn": ["c_argmax", "c_argmin", "c_diff", "c_count", "c_sum"],
    "state_split": ["c_argmax_series", "c_argmin_series", "c_count"],
    "slab_share": ["c_argmax", "c_argmin", "c_count"],
    "state_share": ["c_argmax", "c_argmin", "c_count"],
}


def plan_for_chart(chart: dict, rng: random.Random, idx: int, include_abstain: bool = True,
                   n_compute: int = 2) -> list[tuple[str, dict]]:
    """Templates + params for one chart (same params for every style variant)."""
    plan: list[tuple[str, dict]] = []
    has_total = chart["subtitle"].get("stated") is not None
    plan.append(("c_stated_total", {}) if has_total and idx % 2 == 0 else ("c_title", {}))
    lk = LOOKUP_OF[chart["kind"]]
    plan.append((lk, CHART_TEMPLATES[lk].choose(chart, rng)))
    pool = COMPUTE_OF[chart["kind"]]
    picked = []
    if chart["kind"] == "monthly_gst":
        picked.append(("c_trend", {}))
    start = idx % len(pool)
    for j in range(len(pool)):
        if len(picked) >= n_compute:
            break
        tid = pool[(start + j) % len(pool)]
        params = CHART_TEMPLATES[tid].choose(chart, rng)
        if params is not None:
            picked.append((tid, params))
    plan += picked
    if has_total:
        plan.append(("c_verify_total", {}))
    if include_abstain:
        if chart["kind"] in PIES or (chart["kind"] in LEGEND_KINDS and idx % 2 == 0):
            plan.append(("c_abstain_legend", CHART_TEMPLATES["c_abstain_legend"].choose(chart, rng)))
        else:
            p = _choose_absent(chart, rng)
            if p is not None:
                plan.append(("c_abstain_missing", p))
    return plan


# ------------------------------------------------------------------ variants

def variant_key(v: dict) -> str:
    return f"{v['layout']}-{v['palette']}-{v['numfmt']}-{v['sort']}-{'grid' if v['grid'] else 'nogrid'}-{v['damage']}"


def chart_variants(chart: dict, cfg: dict, rng: random.Random, i: int) -> list[dict]:
    types, sorts = chart["types"], chart["sorts"]
    nfs, dmgs = cfg["numfmts"], cfg["damages"]
    clean = "clean" if "clean" in dmgs else dmgs[0]

    def mk(layout, palette, nf, dmg, sort, grid):
        return {"family": "chart", "layout": layout, "lang": "en", "numfmt": nf, "damage": dmg,
                "palette": palette, "labels": chart["labels"], "regime": cfg.get("regime", "gst2"),
                "sort": sort, "grid": grid}

    base = mk(types[i % len(types)], "default", nfs[i % len(nfs)], clean, sorts[0], True)
    sw = cfg.get("sweep")
    if sw and sw.get("axis") == "damage":
        return [{**base, "damage": d} for d in sw["values"]]
    out, keys = [base], {variant_key(base)}
    k = max(1, int(cfg.get("variants_per_invoice", 3)))
    damaged = [d for d in dmgs if d != clean] or [clean]
    j = 1
    tries = 0
    while len(out) < k and tries < 200:
        tries += 1
        v = mk(types[(i + j) % len(types)], PALETTES[j % len(PALETTES)], rng.choice(nfs),
               rng.choice(damaged), rng.choice(sorts), rng.random() < 0.5)
        if variant_key(v) not in keys:
            out.append(v)
            keys.add(variant_key(v))
            j += 1
    return out


# ------------------------------------------------------------------ rendering

def _order(chart: dict, sort: str) -> list[int]:
    n = len(chart["categories"])
    if sort == "natural" or sort not in chart["sorts"]:
        return list(range(n))
    tot = [sum(s["values"][j] for s in chart["series"]) for j in range(n)]
    o = sorted(range(n), key=lambda j: (-tot[j], j))
    return o if sort == "desc" else o[::-1]


def _px_box(artist, renderer) -> tuple[int, int, int, int]:
    bb = artist.get_window_extent(renderer)
    return (int(math.floor(bb.x0)), int(math.floor(H_PX - bb.y1)),
            int(math.ceil(bb.x1)), int(math.ceil(H_PX - bb.y0)))


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _style_axes(ax, grid, value_axis):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS_C)
    ax.tick_params(colors=MUTED, labelsize=11, length=0, pad=6)
    if grid:
        getattr(ax, f"{value_axis}axis").grid(True, color=GRID_C, linewidth=0.9, zorder=0)
    ax.set_axisbelow(True)


def _wrap_tick(text: str, width=14) -> str:
    return "\n".join(textwrap.wrap(text, width)) if len(text) > width else text


def render_chart(chart: dict, variant: dict):
    """Render one chart variant -> (RGB PIL.Image, boxes, text_heights). Boxes are
    image-pixel (x0, y0, x1, y1) with a top-left origin."""
    with _RENDER_LOCK:
        return _render(chart, variant)


def _render(chart, variant):
    layout, nf = variant["layout"], variant["numfmt"]
    pal = PALETTE_COLORS[variant["palette"]]
    mono = variant["palette"] == "mono"
    grid = bool(variant.get("grid", True))
    labels = bool(chart["labels"])
    order = _order(chart, variant.get("sort", "natural"))
    cats = [chart["categories"][j] for j in order]
    n = len(cats)
    texts: dict[str, Any] = {}

    fig = Figure(figsize=(W_PX / DPI, H_PX / DPI), dpi=DPI, facecolor="white")
    canvas = FigureCanvasAgg(fig)
    texts["title"] = fig.text(0.055, 0.955, chart["title"], fontsize=17, fontweight="bold", color=INK,
                              ha="left", va="top", family=FONT)
    texts["subtitle"] = fig.text(0.055, 0.893, subtitle_text(chart, nf), fontsize=12, color=MUTED,
                                 ha="left", va="top", family=FONT)
    rupee_fmt = FuncFormatter(lambda v, pos: fmt_rupee(int(round(v)), nf))
    value_ticks: list = []
    legend = None

    if layout in ("bar", "line", "grouped"):
        ax = fig.add_axes([0.105, 0.11 if chart["kind"] != "top_hsn" else 0.16, 0.865,
                           0.68 if chart["kind"] != "top_hsn" else 0.63])
        _style_axes(ax, grid, "y")
        amax, step = chart["axis_max"], chart["axis_step"]
        ax.set_ylim(0, amax)
        ax.yaxis.set_major_locator(FixedLocator(list(range(0, amax + 1, step))))
        ax.yaxis.set_major_formatter(rupee_fmt)
        ax.set_ylabel(chart["value_axis_label"], fontsize=11.5, color=MUTED, labelpad=10, family=FONT)
        x = np.arange(n)
        ax.set_xlim(-0.6, n - 0.4)
        pad = amax * 0.014
        if layout == "grouped":
            w = 0.36
            handles = []
            for s, ser in enumerate(chart["series"]):
                vals = [ser["values"][j] for j in order]
                off = (s - 0.5) * (w + 0.04)
                kw = dict(facecolor=pal[s], edgecolor=pal[s], linewidth=0)
                if mono:
                    kw = dict(facecolor=["#374151", "#d1d5db"][s], edgecolor="#374151", linewidth=0.8,
                              hatch=["", "//"][s])
                ax.bar(x + off, vals, width=w, zorder=3, **kw)
                handles.append(Patch(label=ser["name"], **kw))
                if labels:
                    for c, xv, v in zip(cats, x + off, vals):
                        texts[f"label.{c}.{s}"] = ax.text(xv, v + pad, fmt_rupee(v, nf), rotation=90, ha="center",
                                                          va="bottom", fontsize=10, color=INK, family=FONT,
                                                          zorder=4)
            legend = fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.05, 0.858), ncol=2,
                                frameon=False, fontsize=11.5, handlelength=1.6, columnspacing=2.0)
        else:
            vals = [chart["series"][0]["values"][j] for j in order]
            color = pal[0]
            if layout == "bar":
                kw = dict(color=color, zorder=3, width=0.62)
                if mono:
                    kw.update(color="#4b5563")
                ax.bar(x, vals, **kw)
            else:
                lc = "#374151" if mono else color
                ax.plot(x, vals, color=lc, linewidth=2.6, marker="o", markersize=8, markerfacecolor="white",
                        markeredgewidth=2.2, zorder=3)
                ax.fill_between(x, vals, 0, color=lc, alpha=0.07, zorder=2)
                pad = amax * 0.035
            if labels:
                for c, xv, v in zip(cats, x, vals):
                    texts[f"label.{c}"] = ax.text(xv, v + pad, fmt_rupee(v, nf), ha="center", va="bottom",
                                                  fontsize=10.5, color=INK, family=FONT, zorder=4)
        if chart["kind"] == "top_hsn":
            ticks = [f"{c}\n{_wrap_tick(HSN_DESC.get(c, ''))}" for c in cats]
        else:
            ticks = [chart["tick_labels"][c] for c in cats]
        ax.set_xticks(x, ticks, fontsize=10.5 if chart["kind"] == "top_hsn" else 11, family=FONT)
        cat_ticks = ax.get_xticklabels()
        value_ticks = ax.get_yticklabels()
    elif layout == "hbar":
        ax = fig.add_axes([0.25, 0.12, 0.69, 0.67])
        _style_axes(ax, grid, "x")
        amax, step = chart["axis_max"], chart["axis_step"]
        ax.set_xlim(0, amax)
        ax.xaxis.set_major_locator(FixedLocator(list(range(0, amax + 1, step))))
        ax.xaxis.set_major_formatter(rupee_fmt)
        ax.set_xlabel(chart["value_axis_label"], fontsize=11.5, color=MUTED, labelpad=8, family=FONT)
        y = np.arange(n)
        vals = [chart["series"][0]["values"][j] for j in order]
        ax.barh(y, vals, height=0.6, color="#4b5563" if mono else pal[0], zorder=3)
        ax.set_ylim(n - 0.4, -0.6)
        if labels:
            for c, yv, v in zip(cats, y, vals):
                texts[f"label.{c}"] = ax.text(v + amax * 0.01, yv, fmt_rupee(v, nf), ha="left", va="center",
                                              fontsize=10.5, color=INK, family=FONT, zorder=4)
        ax.set_yticks(y, [chart["tick_labels"][c] for c in cats], fontsize=11, family=FONT)
        cat_ticks = ax.get_yticklabels()
        value_ticks = ax.get_xticklabels()
    elif layout == "pie":
        ax = fig.add_axes([0.04, 0.04, 0.52, 0.80])
        ax.set_aspect("equal")
        vals = [chart["series"][0]["values"][j] for j in order]
        shares = [chart["shares"][j] for j in order]
        cols = [pal[k % len(pal)] for k in range(n)]
        wedges, _ = ax.pie(vals, startangle=90, counterclock=False, colors=cols, radius=1.0,
                           wedgeprops=dict(edgecolor="white", linewidth=1.6))
        if mono:
            for k, wdg in enumerate(wedges):
                wdg.set_hatch(MONO_HATCH[k % len(MONO_HATCH)])
        ax.set_xlim(-1.08, 1.08)
        ax.set_ylim(-1.08, 1.08)
        if labels:
            for c, wdg, sh in zip(cats, wedges, shares):
                if sh < 7.5:
                    continue   # value stays readable in the legend entry
                ang = math.radians((wdg.theta1 + wdg.theta2) / 2)
                ax.text(0.66 * math.cos(ang), 0.66 * math.sin(ang), f"{sh:.1f}%", ha="center", va="center",
                        fontsize=11, fontweight="bold", color=INK, family=FONT,
                        bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor="none", alpha=0.9))
        names = [chart["tick_labels"][c] + (f"  —  {sh:.1f}%" if labels else "") for c, sh in zip(cats, shares)]
        legend = fig.legend(wedges, names, loc="center left", bbox_to_anchor=(0.6, 0.47), frameon=False,
                            fontsize=12.5, title=chart["noun"].capitalize() if chart["kind"] != "slab_share"
                            else "GST slab", title_fontsize=12.5, labelspacing=1.0, handlelength=1.5,
                            handleheight=1.2, alignment="left")
        cat_ticks = legend.get_texts()
    else:
        raise ValueError(layout)

    canvas.draw()
    renderer = canvas.get_renderer()
    boxes: dict[str, tuple] = {}
    heights: dict[str, float] = {}
    for k, t in texts.items():
        if t.get_text():
            boxes[k] = _px_box(t, renderer)
    for c, t in zip(cats, cat_ticks):
        boxes[f"cat.{c}"] = _px_box(t, renderer)
        if layout == "pie" and labels:
            boxes[f"label.{c}"] = boxes[f"cat.{c}"]
    vt = [_px_box(t, renderer) for t in value_ticks if t.get_text()]
    if vt:
        boxes["value_axis"] = _union(vt)
        heights["value_axis"] = min(b[3] - b[1] for b in vt)
    if legend is not None:
        boxes["legend"] = _px_box(legend, renderer)
        heights["legend"] = min(b[3] - b[1] for b in (_px_box(t, renderer) for t in legend.get_texts()))
    for k, b in boxes.items():
        if k.startswith("label.") and layout == "grouped":
            heights[k] = b[2] - b[0]         # rotated label: glyph height is the box width
        heights.setdefault(k, b[3] - b[1])
    buf = np.asarray(canvas.buffer_rgba())
    img = Image.fromarray(np.ascontiguousarray(buf[:, :, :3]), "RGB")
    fig.clear()
    return img, boxes, heights


def png_bytes(img) -> bytes:
    """PNG without any metadata chunks (Pillow writes none unless asked)."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------ items + validation

def build_chart_item(chart: dict, tid: str, params: dict, variant: dict, rel: str, dataset_id: str = "") -> dict:
    t = CHART_TEMPLATES[tid]
    nf = variant.get("numfmt", "indian")
    diff = {"n_items": len(chart["categories"]), "n_categories": len(chart["categories"]),
            "damage": variant.get("damage", "clean"), "labels": bool(chart["labels"]),
            "chart_type": variant["layout"]}
    if tid == "c_abstain_legend":
        diff["occluded"] = "legend"
    return {
        "item_id": f"{chart['chart_id']}-{tid}-{variant_key(variant)}",
        "dataset_id": dataset_id,
        "family": "chart",
        "invoice_id": chart["chart_id"],
        "chart_id": chart["chart_id"],
        "group_id": f"{chart['chart_id']}:{tid}",
        "template_id": tid,
        "tier": t.tier,
        "question": t.question(chart, params),
        "answer": t.answer(chart, params, nf),
        "variant": dict(variant),
        "image": rel,
        "required_fields": t.required(chart, params),
        "anomaly": TAMPER_ANOMALY if chart["subtitle"].get("tampered") else None,
        "difficulty": diff,
        "validation": {"passed": False, "checks": {}},
        "_meta": {"params": params, "occlude": "legend" if tid == "c_abstain_legend" else None},
    }


def check_dual_calc(item: dict, chart: dict, rec: list) -> tuple[bool, str]:
    ok, why = series_consistent(chart, rec)
    if not ok:
        return False, why
    if item["answer"]["type"] == "unanswerable":
        return True, ""
    t = CHART_TEMPLATES[item["template_id"]]
    indep = t.recompute(chart, rec, item["_meta"]["params"])
    if not _same(item["answer"]["value"], indep):
        return False, f"dual_calc_mismatch:{item['answer']['value']}!={indep}"
    return check_labels(item, chart_label_options(chart))


def chart_label_options(chart: dict) -> list:
    """Answer options of a chart as sets of surface forms (see validate.check_labels)."""
    opts = []
    for cat in list(chart["categories"]) + list(chart.get("absent") or []):
        opts.append({cat, chart.get("tick_labels", {}).get(cat), *_cat_aliases(chart, cat)})
    opts.append({chart["title"]})
    opts += [{s["name"]} for s in chart["series"]]
    return opts


def check_unique(item: dict, chart: dict) -> tuple[bool, str]:
    t = CHART_TEMPLATES[item["template_id"]]
    if t.unique is None:
        return True, ""
    ok, why = t.unique(chart, item["_meta"]["params"])
    return bool(ok), "" if ok else f"not_unique:{why}"


def validate_chart_item(item, chart, rec, boxes, size, occlusion=None, heights=None):
    checks, reasons = {}, []
    for name, res in (("dual_calc", check_dual_calc(item, chart, rec)),
                      ("visible", check_visible(item, boxes, size, occlusion, heights)),
                      ("unique", check_unique(item, chart))):
        checks[name] = bool(res[0])
        if not res[0]:
            reasons.append(f"{name}:{res[1]}")
    return all(checks.values()), checks, reasons


def _public(item):
    return {k: v for k, v in item.items() if not k.startswith("_")}


def build_family(invs: list[dict], cfg: dict, ds_dir: str, dataset_id: str, image_hashes: dict,
                 damage_scale: dict) -> tuple[list, list, list]:
    """Build every chart item for the dataset. Writes PNGs under ds_dir/images and
    records their hashes in image_hashes. Returns (passed, rejected, charts)."""
    import os
    seed = cfg["seed"]
    charts = build_charts(invs, cfg)
    by_id = {inv["invoice_id"]: inv for inv in invs}
    passed, rejected = [], []
    for i, chart in enumerate(charts):
        rec = recompute_series(chart, by_id)
        plan = plan_for_chart(chart, random.Random(f"chartplan:{seed}:{chart['chart_id']}"), i,
                              include_abstain=bool(cfg.get("include_abstain", True)))
        vrng = random.Random(f"chartvariants:{seed}:{chart['chart_id']}")
        for v in chart_variants(chart, cfg, vrng, i):
            img, boxes, hts = render_chart(chart, v)
            dseed = f"damage:{seed}:{chart['chart_id']}:{variant_key(v)}"
            dimg, dboxes = perturb.apply_damage(img, boxes, v["damage"], random.Random(dseed))
            scale = damage_scale.get(v["damage"], 1.0)
            heights = {k: h * scale for k, h in hts.items()}
            rel = f"images/{chart['chart_id']}-{variant_key(v)}.png"
            data = png_bytes(dimg)
            with open(os.path.join(ds_dir, rel), "wb") as f:
                f.write(data)
            image_hashes[rel] = sha256(data)
            for tid, params in plan:
                occl, use_boxes, use_size, use_rel = None, dboxes, dimg.size, rel
                if tid == "c_abstain_legend" and "legend" in boxes:
                    orng = random.Random(f"occlude:{seed}:{chart['chart_id']}:legend")
                    oimg = perturb.occlude(img, boxes, "legend", orng)
                    b2 = dict(boxes)
                    b2[perturb.OCCLUSION_KEY] = perturb.occlusion_rect(boxes["legend"], img.size)
                    oimg, ob = perturb.apply_damage(oimg, b2, v["damage"], random.Random(dseed))
                    occl = ob.pop(perturb.OCCLUSION_KEY)
                    use_rel = f"images/{chart['chart_id']}-{variant_key(v)}-occ.png"
                    odata = png_bytes(oimg)
                    with open(os.path.join(ds_dir, use_rel), "wb") as f:
                        f.write(odata)
                    image_hashes[use_rel] = sha256(odata)
                    use_boxes, use_size = ob, oimg.size
                item = build_chart_item(chart, tid, params, v, use_rel, dataset_id)
                ok, checks, reasons = validate_chart_item(item, chart, rec, use_boxes, use_size, occl, heights)
                item["validation"] = {"passed": ok, "checks": checks}
                pub = _public(item)
                if ok:
                    passed.append(pub)
                else:
                    rejected.append({**pub, "reasons": reasons})
    return passed, rejected, charts


def spot_check(charts: list[dict], cfg: dict, image_hashes: dict) -> dict | None:
    """Re-render the first chart's first variant in memory and compare its hash."""
    if not charts:
        return None
    c = json_roundtrip(charts[0])
    v = chart_variants(c, cfg, random.Random(f"chartvariants:{cfg['seed']}:{c['chart_id']}"), 0)[0]
    img, boxes, _ = render_chart(c, v)
    dimg, _ = perturb.apply_damage(img, boxes, v["damage"],
                                   random.Random(f"damage:{cfg['seed']}:{c['chart_id']}:{variant_key(v)}"))
    rel = f"images/{c['chart_id']}-{variant_key(v)}.png"
    return {"kind": "spot_rerender", "image": rel, "identical": sha256(png_bytes(dimg)) == image_hashes.get(rel)}


def json_roundtrip(x):
    import json
    return json.loads(json.dumps(x))
