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
from .questions import TEMPLATES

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
    v = ci.verify_invoice(inv)
    if not v["ok"]:
        return False, "invoice_inconsistent:" + v["mismatches"][0]
    return True, ""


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
    for it in items:
        by_t[it["template_id"]][it["group_id"]] = _answer_key(it["answer"])
    out = {}
    for tid, groups in sorted(by_t.items()):
        cnt = Counter(groups.values())
        maj, n_maj = cnt.most_common(1)[0]
        acc = n_maj / len(groups)
        tier = TEMPLATES[tid].tier
        exempt = tier == "abstain"
        out[tid] = {"tier": tier, "n_groups": len(groups), "majority_answer": maj if not isinstance(maj, float) else maj,
                    "baseline_acc": round(acc, 4), "exempt": exempt,
                    "insufficient_n": len(groups) < MIN_GROUPS_FOR_FLAG,
                    "flagged": (acc > BLIND_FLAG) and not exempt and len(groups) >= MIN_GROUPS_FOR_FLAG}
    return out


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
        "flagged_templates": flagged,
        "verify_balance": verify_balance(passed),
        "invoice_checks": invoice_checks,
        "determinism": spot_determinism,
    }
