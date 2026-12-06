"""Validation gates (SPEC section "Validation gates").

Per item:   dual_calc, gstin, visible, unique   -> validate_item(...)
Dataset:    blind (majority-answer baseline per template) -> blind_baseline(items)
            determinism (rebuild + SHA-256 compare)      -> factory.check_determinism
`summarize(...)` produces the validation.json payload.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from . import calc_independent as ci
from . import gst
from .questions import TEMPLATES
from .scoring import norm_text

MIN_TEXT_PX = 9
BLIND_FLAG = 0.6
MIN_GROUPS_FOR_FLAG = 10  # majority rate of tiny samples is noise
GATES = ("dual_calc", "gstin", "visible", "unique")


def _same(a, b) -> bool:
    if a is None or b is None:
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b) and isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 0.005
    return str(a).strip() == str(b).strip()


def check_dual_calc(item: dict, inv: dict) -> tuple[bool, str]:
    t = TEMPLATES[item["template_id"]]
    if item["answer"]["type"] == "unanswerable":
        # nothing to compute, but the source invoice must still be self-consistent
        v = ci.verify_invoice(inv)
        return v["ok"], "" if v["ok"] else "invoice_inconsistent:" + v["mismatches"][0]
    params = item.get("_meta", {}).get("params", {})
    indep = t.recompute(inv, params) if t.recompute else None
    ok = _same(item["answer"]["value"], indep)
    if not ok:
        return False, f"dual_calc_mismatch:{item['answer']['value']}!={indep}"
    lok, why = check_labels(item, invoice_label_options(inv))
    if not lok:
        return False, why
    v = ci.verify_invoice(inv)
    if not v["ok"]:
        return False, "invoice_inconsistent:" + v["mismatches"][0]
    return True, ""


def check_labels(item: dict, options: list) -> tuple[bool, str]:
    """For text answers the scorer also accepts ``answer.display`` and every
    ``answer.aliases`` entry, but only ``answer.value`` is recomputed. Reject an item
    whose display or alias names a *different* answer option on the page (another
    line, state, chart category ...). ``options`` is a list of sets of surface forms,
    one set per option. Added after mutation testing showed such labels survived."""
    a = item["answer"]
    if a.get("type") != "text" or a.get("value") is None:
        return True, ""
    v = norm_text(a["value"])
    others: set[str] = set()
    for forms in options:
        nf = {norm_text(f) for f in forms if f}
        if v not in nf:
            others |= nf
    others.discard("")
    for lab in [a.get("display")] + list(a.get("aliases") or []):
        if lab and norm_text(lab) in others:
            return False, f"label_names_other_option:{lab}"
    return True, ""


def invoice_label_options(inv: dict) -> list:
    opts = [{code, name, hi} for code, (name, hi) in gst.STATE_BY_CODE.items()]
    opts += [{it["description"]} for it in inv["printed_items"]]
    opts += [{str(it["hsn"])} for it in inv["printed_items"]]
    opts += [{inv["seller"]["name"]}, {inv["buyer"]["name"]}, {inv["invoice_no"]}]
    opts += [{inv[f]} for f in ("po_number", "vehicle_no") if inv.get(f)]
    return opts


def check_gstin(item: dict, inv: dict) -> tuple[bool, str]:
    seller_ok = ci.gstin_valid(inv["seller"]["gstin"])
    buyer_ok = ci.gstin_valid(inv["buyer"]["gstin"])
    want_seller = inv.get("anomaly") != "invalid_gstin"
    if seller_ok != want_seller:
        return False, f"gstin_seller_valid={seller_ok}_expected={want_seller}"
    if not buyer_ok:
        return False, "gstin_buyer_invalid"
    return True, ""


def _inside(b, size) -> bool:
    w, h = size
    return 0 <= b[0] < b[2] <= w and 0 <= b[1] < b[3] <= h


def _intersects(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _contains(outer, inner) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def check_visible(item: dict, boxes: dict, img_size, occlusion=None, text_heights: dict | None = None
                  ) -> tuple[bool, str]:
    """Required boxes lie fully inside the image, are not occluded (unless the item is
    an occlusion-abstain item, in which case the occlusion must fully cover them),
    and their text is at least MIN_TEXT_PX tall."""
    occl_field = item.get("_meta", {}).get("occlude")
    for f in item["required_fields"]:
        if f not in boxes:
            return False, f"missing_box:{f}"
        b = boxes[f]
        if not _inside(b, img_size):
            return False, f"out_of_bounds:{f}"
        if occl_field:
            if occlusion is None or not _contains(occlusion, b):
                return False, f"occlusion_incomplete:{f}"
            continue
        if occlusion is not None and _intersects(occlusion, b):
            return False, f"occluded:{f}"
        hgt = (text_heights or {}).get(f, b[3] - b[1])
        if hgt < MIN_TEXT_PX:
            return False, f"text_too_small:{f}:{hgt:.1f}px"
    return True, ""


def check_unique(item: dict, inv: dict) -> tuple[bool, str]:
    t = TEMPLATES[item["template_id"]]
    if t.unique is None:
        return True, ""
    ok, reason = t.unique(inv, item.get("_meta", {}).get("params", {}))
    return bool(ok), "" if ok else f"not_unique:{reason}"


def validate_item(item: dict, inv: dict, boxes: dict, img_size, occlusion=None,
                  text_heights: dict | None = None) -> tuple[bool, dict, list[str]]:
    checks, reasons = {}, []
    for name, res in (("dual_calc", check_dual_calc(item, inv)),
                      ("visible", check_visible(item, boxes, img_size, occlusion, text_heights)),
                      ("unique", check_unique(item, inv)),
                      ("gstin", check_gstin(item, inv))):
        checks[name] = bool(res[0])
        if not res[0]:
            reasons.append(f"{name}:{res[1]}")
    return all(checks.values()), checks, reasons


# ------------------------------------------------------------------ dataset level

def _answer_key(a: dict):
    if a["type"] == "unanswerable":
        return "<ABSTAIN>"
    if a["type"] == "number":
        return round(float(a["value"]), 2)
    if a["type"] == "bool":
        return bool(a["value"])
    return str(a["value"]).strip().lower()


def blind_baseline(items: list[dict]) -> dict:
    """Majority-answer accuracy per template, computed without the image. One vote per
    group (invoice x template) so multi-variant groups are not over-counted."""
    by_t: dict[str, dict] = defaultdict(dict)
    tier_of: dict[str, str] = {}
    for it in items:
        by_t[it["template_id"]][it["group_id"]] = _answer_key(it["answer"])
        tier_of[it["template_id"]] = it["tier"]
    out = {}
    for tid, groups in sorted(by_t.items()):
        cnt = Counter(groups.values())
        maj, n_maj = cnt.most_common(1)[0]
        acc = n_maj / len(groups)
        tier = tier_of[tid]
        exempt = tier == "abstain"
        out[tid] = {"tier": tier, "n_groups": len(groups), "majority_answer": maj if not isinstance(maj, float) else maj,
                    "baseline_acc": round(acc, 4), "exempt": exempt,
                    "insufficient_n": len(groups) < MIN_GROUPS_FOR_FLAG,
                    "flagged": (acc > BLIND_FLAG) and not exempt and len(groups) >= MIN_GROUPS_FOR_FLAG}
    return out


def blind_by_question_text(items: list[dict]) -> dict:
    """Text-only shortcut model: for every distinct question text, always answer the
    majority answer seen for that exact text (one vote per group). Reports accuracy
    per tier and, for abstain, the pooled view over all items that share an abstain
    question text (= what a blind model can reach by refusing on that wording)."""
    fam: dict[str, dict] = defaultdict(dict)
    for it in items:
        fam[it["question"]][it["group_id"]] = _answer_key(it["answer"])
    majority = {q: Counter(g.values()).most_common(1)[0][0] for q, g in fam.items()}
    per_tier: dict[str, list] = defaultdict(list)
    for it in items:
        per_tier[it["tier"]].append(_answer_key(it["answer"]) == majority[it["question"]])
    abstain_texts = {it["question"] for it in items if it["tier"] == "abstain"}
    pooled = [it for it in items if it["question"] in abstain_texts]
    n_abs = sum(1 for it in pooled if it["answer"]["type"] == "unanswerable")
    always_abstain_acc = (n_abs / len(pooled)) if pooled else None
    abstain_texts_summary = {}
    for q in sorted(abstain_texts):
        g = fam[q]
        share = sum(1 for v in g.values() if v == "<ABSTAIN>") / len(g)
        abstain_texts_summary[q] = {"n_groups": len(g), "abstain_share": round(share, 4)}
    pooled_acc = (sum(_answer_key(it["answer"]) == majority[it["question"]] for it in pooled) / len(pooled)
                  if pooled else None)
    return {
        "per_tier_acc": {t: round(sum(v) / len(v), 4) for t, v in sorted(per_tier.items())},
        "abstain_pool": {
            "n_items": len(pooled),
            "text_majority_acc": round(pooled_acc, 4) if pooled else None,
            "abstain_share": round(always_abstain_acc, 4) if pooled else None,
            "note": "Over all items whose question text is also used by an abstain item, a blind model that "
                    "refuses on that wording is right only on this share; answering it is right on the rest "
                    "only if it can guess the value without the image.",
            "by_question_text": abstain_texts_summary,
        },
    }


def verify_balance(items: list[dict]) -> dict:
    out: dict[str, dict] = defaultdict(lambda: {"yes": 0, "no": 0})
    for it in items:
        if it["tier"] == "verify":
            out[it["template_id"]]["yes" if it["answer"]["value"] else "no"] += 1
    tot = {"yes": sum(v["yes"] for v in out.values()), "no": sum(v["no"] for v in out.values())}
    n = tot["yes"] + tot["no"]
    return {"per_template": dict(out), "total": tot, "yes_rate": round(tot["yes"] / n, 4) if n else None}


def _reason_key(reason: str) -> str:
    parts = reason.split(":")
    if len(parts) >= 3 and parts[1] == "not_unique":
        return ":".join(parts[:2]) + ":" + re.sub(r"_[0-9.]+", "", parts[2])
    return ":".join(parts[:2])


def summarize(dataset_id: str, passed: list[dict], rejected: list[dict], invoice_checks: dict,
              spot_determinism: dict | None = None) -> dict:
    gates = {g: {"passed": 0, "failed": 0} for g in GATES}
    for it in passed + rejected:
        for g in GATES:
            v = it["validation"]["checks"].get(g)
            if v is None:
                continue
            gates[g]["passed" if v else "failed"] += 1
    reasons = Counter()
    for r in rejected:
        for reason in r.get("reasons", []):
            reasons[_reason_key(reason)] += 1
    blind = blind_baseline(passed)
    flagged = [t for t, v in blind.items() if v["flagged"]]
    tier_blind = defaultdict(list)
    for t, v in blind.items():
        tier_blind[v["tier"]].append(v["baseline_acc"])
    return {
        "dataset_id": dataset_id,
        "n_candidates": len(passed) + len(rejected),
        "n_passed": len(passed),
        "n_rejected": len(rejected),
        "gates": gates,
        "rejection_reasons": dict(reasons.most_common()),
        "blind": {"threshold": BLIND_FLAG, "per_template": blind,
                  "per_tier_mean": {k: round(sum(v) / len(v), 4) for k, v in tier_blind.items()},
                  "note": "abstain templates are exempt: their expected answer is always CANNOT_DETERMINE by "
                          "design; occlusion-abstain questions reuse the exact wording of answerable extract "
                          "questions, so a text-only model cannot tell them apart."},
        "blind_text": blind_by_question_text(passed),
        "flagged_templates": flagged,
        "verify_balance": verify_balance(passed),
        "invoice_checks": invoice_checks,
        "determinism": spot_determinism,
    }
