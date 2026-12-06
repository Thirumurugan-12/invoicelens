"""Aggregate run metrics (metrics.json, see SPEC "Runs").

Definitions
-----------
- accuracy: mean(correct) over all scored results, with a Wilson 95% CI.
- consistency: over groups (same invoice + template) with >= 2 variants in the run.
  A group is *consistent* iff every variant's parsed answer is equal AND all are
  correct. `agreement_rate` = every variant gave the same parsed answer, right or wrong
  (measures pure styling-invariance).
- abstention: on `unanswerable` items. correct_abstain_rate = abstained;
  hallucination_rate = produced a value instead of abstaining.
- tamper: on `verify` items. Every verify template is phrased so that the expected
  answer False means "this check fails" (totals don't add up / GSTIN invalid / wrong
  tax split). Positive class = expected False. detected_rate = model said False on
  positives (recall); false_alarm_rate = model said False on clean (expected True) items.
  An abstention or unparseable answer counts as "not detected" / "no alarm".
"""
from __future__ import annotations

import math
from collections import defaultdict

TIERS = ["extract", "lookup", "compute", "verify", "abstain"]
DAMAGES = ["clean", "light", "medium", "heavy"]


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def _rate(k, n):
    return round(k / n, 4) if n else None


def _breakdown(pairs, key_fn, order=None):
    acc = defaultdict(lambda: [0, 0])
    for r, it in pairs:
        k = key_fn(it)
        if k is None:
            continue
        acc[k][1] += 1
        acc[k][0] += 1 if r.get("correct") else 0
    keys = list(acc)
    if order:
        keys = [k for k in order if k in acc] + sorted(k for k in acc if k not in order)
    else:
        keys = sorted(keys)
    return {k: {"n": acc[k][1], "correct": acc[k][0], "acc": _rate(acc[k][0], acc[k][1]),
                "ci": wilson(acc[k][0], acc[k][1])} for k in keys}


def _freeze(v):
    if isinstance(v, float):
        return round(v, 2)
    return v


def compute_metrics(results: list[dict], items_by_id: dict, run_meta: dict | None = None) -> dict:
    run_meta = run_meta or {}
    pairs = [(r, items_by_id[r["item_id"]]) for r in results if r.get("item_id") in items_by_id]
    n = len(pairs)
    k = sum(1 for r, _ in pairs if r.get("correct"))
    v = lambda key: (lambda it: (it.get("variant") or {}).get(key))  # noqa: E731

    # consistency
    groups = defaultdict(list)
    for r, it in pairs:
        groups[it.get("group_id") or f"{it.get('invoice_id')}:{it.get('template_id')}"].append(r)
    multi = {g: rs for g, rs in groups.items() if len(rs) >= 2}
    n_cons = n_agree = 0
    by_template_cons = defaultdict(lambda: [0, 0])
    for g, rs in multi.items():
        vals = {repr(_freeze(r.get("parsed"))) for r in rs}
        agree = len(vals) == 1 and not any(r.get("error") for r in rs)
        cons = agree and all(r.get("correct") for r in rs)
        n_agree += agree
        n_cons += cons
        tid = g.split(":", 1)[1] if ":" in g else g
        by_template_cons[tid][1] += 1
        by_template_cons[tid][0] += cons
    consistency = {
        "groups": len(multi),
        "consistent": n_cons,
        "consistent_rate": _rate(n_cons, len(multi)),
        "agreement_rate": _rate(n_agree, len(multi)),
        "by_template": {t: {"groups": c[1], "consistent_rate": _rate(c[0], c[1])}
                        for t, c in sorted(by_template_cons.items())},
    }

    # abstention
    un = [(r, it) for r, it in pairs if (it.get("answer") or {}).get("type") == "unanswerable"]
    n_abst = sum(1 for r, _ in un if r.get("abstained"))
    n_hall = sum(1 for r, _ in un if not r.get("abstained") and not r.get("error")
                 and r.get("raw") not in (None, ""))
    # over-abstention on answerable items is also informative
    ans = [(r, it) for r, it in pairs if (it.get("answer") or {}).get("type") != "unanswerable"]
    abstention = {
        "n": len(un),
        "correct_abstain_rate": _rate(n_abst, len(un)),
        "hallucination_rate": _rate(n_hall, len(un)),
        "over_abstain_rate": _rate(sum(1 for r, _ in ans if r.get("abstained")), len(ans)),
    }

    # tamper (verify tier)
    ver = [(r, it) for r, it in pairs if it.get("tier") == "verify"
           and (it.get("answer") or {}).get("type") == "bool"]
    pos = [(r, it) for r, it in ver if it["answer"]["value"] is False]
    neg = [(r, it) for r, it in ver if it["answer"]["value"] is True]
    det = sum(1 for r, _ in pos if r.get("parsed") is False)
    fa = sum(1 for r, _ in neg if r.get("parsed") is False)
    by_anom = defaultdict(lambda: [0, 0])
    for r, it in pos:
        a = it.get("anomaly") or "unknown"
        by_anom[a][1] += 1
        by_anom[a][0] += r.get("parsed") is False
    tamper = {
        "n": len(ver), "n_tampered": len(pos), "n_clean": len(neg),
        "detected_rate": _rate(det, len(pos)),
        "false_alarm_rate": _rate(fa, len(neg)),
        "by_anomaly": {a: {"n": c[1], "detected_rate": _rate(c[0], c[1])} for a, c in sorted(by_anom.items())},
    }

    # heatmap tier x damage
    cell = defaultdict(lambda: [0, 0])
    tiers_present, dmg_present = set(), set()
    for r, it in pairs:
        t, d = it.get("tier"), (it.get("variant") or {}).get("damage")
        tiers_present.add(t)
        dmg_present.add(d)
        cell[(t, d)][1] += 1
        cell[(t, d)][0] += 1 if r.get("correct") else 0
    rows = [t for t in TIERS if t in tiers_present] + sorted(t for t in tiers_present if t not in TIERS and t)
    cols = [d for d in DAMAGES if d in dmg_present] + sorted(d for d in dmg_present if d not in DAMAGES and d)
    heatmap = {
        "rows": "tier", "cols": "damage", "row_labels": rows, "col_labels": cols,
        "cells": [[_rate(cell[(t, d)][0], cell[(t, d)][1]) for d in cols] for t in rows],
        "n": [[cell[(t, d)][1] for d in cols] for t in rows],
    }

    lat = sorted(r["latency_ms"] for r, _ in pairs if isinstance(r.get("latency_ms"), (int, float)))
    return {
        "run_id": run_meta.get("run_id"),
        "model": run_meta.get("model"),
        "model_label": run_meta.get("model_label"),
        "model_kind": run_meta.get("model_kind"),
        "dataset_id": run_meta.get("dataset_id"),
        "n": n,
        "correct": k,
        "accuracy": _rate(k, n),
        "accuracy_ci": wilson(k, n),
        "by_tier": _breakdown(pairs, lambda it: it.get("tier"), TIERS),
        "by_family": _breakdown(pairs, lambda it: it.get("family") or "invoice", ["invoice", "chart"]),
        "by_layout": _breakdown(pairs, v("layout")),
        "by_lang": _breakdown(pairs, v("lang")),
        "by_numfmt": _breakdown(pairs, v("numfmt")),
        "by_damage": _breakdown(pairs, v("damage"), DAMAGES),
        "by_template": _breakdown(pairs, lambda it: it.get("template_id")),
        "consistency": consistency,
        "abstention": abstention,
        "tamper": tamper,
        "heatmap": heatmap,
        "errors": sum(1 for r, _ in pairs if r.get("error")),
        "latency_ms": {"p50": lat[len(lat) // 2] if lat else None,
                       "p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else None},
    }
