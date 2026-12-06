"""Dataset factory.

    build_dataset(config, data_dir) -> manifest
    check_determinism(dataset_id, data_dir) -> {identical, n_checked, mismatches}

Writes ``<data_dir>/datasets/<dataset_id>/`` with config.json, manifest.json,
items.jsonl, rejected.jsonl, validation.json, invoices.jsonl, images/*.png.
The dataset id is ``ds_<seed>_<sha256(config)[:6]>`` so the same config always
maps to the same id and (byte-identical) content.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import random
import shutil
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from itertools import product

from . import calc_independent as ci
from . import charts, generator, perturb, questions, render, validate

DEFAULT_CONFIG = {
    "seed": 42, "n_invoices": 40, "layouts": ["classic", "modern", "thermal"], "langs": ["en", "bi"],
    "numfmts": ["indian", "western"], "damages": ["clean", "medium"], "regime": "gst2",
    "anomaly_rate": 0.35, "variants_per_invoice": 3, "include_abstain": True, "sweep": None,
    "families": ["invoice", "chart"], "n_charts": 24,
}
FAMILIES = ["invoice", "chart"]
MAX_CHARTS = 200
OPTIONS = {
    "layouts": list(render.LAYOUTS), "langs": ["en", "bi"], "numfmts": ["indian", "western"],
    "damages": list(perturb.DAMAGE_LEVELS), "regimes": ["gst2", "legacy"],
    "sweep_axes": ["damage", "n_items"],
    "families": list(FAMILIES), "chart_types": list(charts.CHART_TYPES), "palettes": list(charts.PALETTES),
}
DAMAGE_SCALE = {"clean": 1.0, "light": 1.0, "medium": 1.0, "heavy": 0.82}


# ------------------------------------------------------------------ config

def normalize_config(config: dict | None) -> dict:
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    cfg["seed"] = int(cfg["seed"])
    cfg["n_invoices"] = max(1, int(cfg["n_invoices"]))
    for k, allowed in (("layouts", OPTIONS["layouts"]), ("langs", OPTIONS["langs"]),
                       ("numfmts", OPTIONS["numfmts"]), ("damages", OPTIONS["damages"])):
        v = cfg[k]
        if isinstance(v, str):
            v = [v]
        v = [x for x in v if x in allowed]
        cfg[k] = sorted(set(v), key=allowed.index) or list(DEFAULT_CONFIG[k])
    if cfg["regime"] not in OPTIONS["regimes"]:
        cfg["regime"] = "gst2"
    cfg["anomaly_rate"] = min(1.0, max(0.0, float(cfg["anomaly_rate"])))
    cfg["variants_per_invoice"] = max(1, int(cfg["variants_per_invoice"]))
    cfg["include_abstain"] = bool(cfg["include_abstain"])
    fams = cfg.get("families")
    if isinstance(fams, str):
        fams = [f.strip() for f in fams.split(",")]
    fams = [f for f in (fams or []) if f in FAMILIES]
    cfg["families"] = sorted(set(fams), key=FAMILIES.index) or list(DEFAULT_CONFIG["families"])
    cfg["n_charts"] = max(0, min(MAX_CHARTS, int(cfg.get("n_charts") or 0)))
    sw = cfg.get("sweep")
    if sw:
        axis = sw.get("axis")
        vals = sw.get("values")
        if axis == "damage":
            vals = [v for v in (vals or list(perturb.DAMAGE_LEVELS)) if v in perturb.DAMAGE_LEVELS]
        elif axis == "n_items":
            vals = [max(1, min(16, int(v))) for v in (vals or [2, 4, 6, 8, 10])]
        else:
            vals = None
        cfg["sweep"] = {"axis": axis, "values": vals} if vals else None
    else:
        cfg["sweep"] = None
    if "templates_per_tier" in cfg and cfg["templates_per_tier"] is not None:
        cfg["templates_per_tier"] = {k: int(v) for k, v in cfg["templates_per_tier"].items()}
    else:
        cfg.pop("templates_per_tier", None)
    return cfg


def dataset_id_for(cfg: dict) -> str:
    h = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:6]
    return f"ds_{cfg['seed']}_{h}"


# ------------------------------------------------------------------ planning

def _variants(cfg: dict, rng: random.Random, i: int) -> list[dict]:
    lays, langs, nfs, dmgs = cfg["layouts"], cfg["langs"], cfg["numfmts"], cfg["damages"]
    order = lays[i % len(lays):] + lays[:i % len(lays)]
    sw = cfg["sweep"]
    if sw and sw["axis"] == "damage":
        lay, lang, nf = order[0], rng.choice(langs), rng.choice(nfs)
        return [{"layout": lay, "lang": lang, "numfmt": nf, "damage": d, "regime": cfg["regime"]}
                for d in sw["values"]]
    combos = list(product(lays, langs, nfs, dmgs))
    clean = "clean" if "clean" in dmgs else dmgs[0]
    k = min(cfg["variants_per_invoice"], len(combos))
    chosen = [(order[0], rng.choice(langs), rng.choice(nfs), clean)]
    for j in range(1, k):
        lay = order[j % len(order)]
        cands = [c for c in combos if c[0] == lay and c not in chosen] or [c for c in combos if c not in chosen]
        damaged = [c for c in cands if c[3] != clean] or cands
        # vary at least one styling axis vs the clean anchor where possible
        chosen.append(rng.choice(damaged))
    return [{"layout": a, "lang": b, "numfmt": c, "damage": d, "regime": cfg["regime"]} for a, b, c, d in chosen]


def _plan_invoices(cfg: dict) -> list[dict]:
    seed, n = cfg["seed"], cfg["n_invoices"]
    rng = random.Random(f"anomaly:{seed}")
    n_anom = round(n * cfg["anomaly_rate"])
    idx = sorted(rng.sample(range(n), n_anom)) if n_anom else []
    types = list(generator.ANOMALY_TYPES)
    rng.shuffle(types)
    anomalies = {k: types[j % len(types)] for j, k in enumerate(idx)}
    sw = cfg["sweep"]
    out = []
    for i in range(n):
        n_items = sw["values"][i % len(sw["values"])] if sw and sw["axis"] == "n_items" else None
        out.append({"index": i, "seed": seed * 1000 + i, "anomaly": anomalies.get(i), "n_items": n_items})
    return out


def _verify_assignments(invs: list[dict], seed: int) -> dict[int, list[str]]:
    """Balance every verify template ~50/50: each anomaly invoice gets the template
    that detects its anomaly (answer 'no'); the same number of other invoices get that
    template with answer 'yes' (clean invoices first, then other anomaly types)."""
    rng = random.Random(f"verify:{seed}")
    assign: dict[int, list[str]] = {i: [] for i in range(len(invs))}
    clean = [i for i, inv in enumerate(invs) if inv["anomaly"] is None]
    rng.shuffle(clean)
    for tid, anom in questions.VERIFY_ANOMALY.items():
        negatives = [i for i, inv in enumerate(invs) if inv["anomaly"] == anom]
        for i in negatives:
            assign[i].append(tid)
        need = len(negatives)
        pool = [i for i in clean if not assign[i]]
        pool += [i for i in clean if assign[i] and tid not in assign[i]]
        others = [i for i, inv in enumerate(invs) if inv["anomaly"] not in (None, anom) and tid not in assign[i]]
        rng.shuffle(others)
        pool += others
        for i in pool[:need]:
            assign[i].append(tid)
    return assign


_RTO = {"07": "DL", "09": "UP", "06": "HR", "08": "RJ", "24": "GJ", "27": "MH", "29": "KA", "33": "TN",
        "32": "KL", "36": "TS", "19": "WB", "23": "MP"}


def _optional_value(field: str, inv: dict, rng: random.Random) -> str:
    if field == "po_number":
        return f"PO/{inv['date'][:4]}/{rng.randint(1000, 99999):05d}"
    letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
    return (f"{_RTO.get(inv['seller']['state_code'], 'MH')}{rng.randint(1, 40):02d}"
            f"{rng.choice(letters)}{rng.choice(letters)}{rng.randint(1000, 9999)}")


def _abstain_assignments(invs: list[dict], seed: int, enabled: bool):
    """>= 80 % of abstain items are occlusion-based (question text identical to an
    answerable extract question). The rest ask for an optional field (PO number /
    vehicle number) that is absent on that invoice; for every such item one *other*
    invoice gets the field printed and the identical question asked as an answerable
    extract item, so question text alone cannot reveal unanswerability.
    Mutates invs (adds inv['po_number'] / inv['vehicle_no']). Returns
    (abstain_spec_by_index, extra_answerable_templates_by_index)."""
    abstain: dict[int, tuple] = {}
    extra: dict[int, list[str]] = {}
    if not enabled:
        return abstain, extra
    rng = random.Random(f"absent:{seed}")
    n = len(invs)
    for i in range(n):
        if i % 5 == 4:
            abstain[i] = ("nonexist", questions.NONEXIST_ABSTAIN[(i // 5) % len(questions.NONEXIST_ABSTAIN)])
        else:
            abstain[i] = ("occluded", None)
    for i in sorted(abstain):
        kind, tid = abstain[i]
        if kind != "nonexist":
            continue
        field = questions.ABSENT_FIELD_OF[tid]
        ans_tid = questions.OPTIONAL_FIELDS[field][0]
        cands = [j for j in range(n) if j != i and not invs[j].get(field) and abstain[j] != ("nonexist", tid)]
        if not cands:
            continue
        j = rng.choice(cands)
        invs[j][field] = _optional_value(field, invs[j], rng)
        extra.setdefault(j, []).append(ans_tid)
    return abstain, extra


def _balance_bool(plans: dict[int, list], invs: list[dict], tid: str, seed: int) -> None:
    """Drop surplus majority answers of a non-verify bool template so the blind
    baseline stays ~0.5; replace with another applicable template of the same tier."""
    t = questions.TEMPLATES[tid]
    holders = [i for i, p in plans.items() if any(x[0] == tid for x in p)]
    yes = [i for i in holders if t.answer(invs[i], {}, "indian")["value"]]
    no = [i for i in holders if not t.answer(invs[i], {}, "indian")["value"]]
    major, minor = (yes, no) if len(yes) > len(no) else (no, yes)
    surplus = len(major) - len(minor)
    if surplus <= 1:
        return
    rng = random.Random(f"balance:{seed}:{tid}")
    drop = rng.sample(major, surplus - 1)
    for i in drop:
        plan = plans[i]
        used = {x[0] for x in plan}
        alt = [a for a in questions.BY_TIER[t.tier] if a not in used and a != tid]
        new = None
        for a in alt:
            params = questions.TEMPLATES[a].choose(invs[i], rng)
            if params is not None:
                new = (a, params)
                break
        plans[i] = [x if x[0] != tid else new for x in plan if x[0] != tid or new is not None]


# ------------------------------------------------------------------ io helpers

def _png_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _write_jsonl(path: str, rows: list[dict]) -> bytes:
    data = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows).encode()
    with open(path, "wb") as f:
        f.write(data)
    return data


def _render_variant(inv: dict, v: dict, seed: int):
    img, boxes = render.render_invoice(inv, v["layout"], v["lang"], v["numfmt"])
    drng_seed = f"damage:{seed}:{inv['invoice_id']}:{questions.variant_key(v)}"
    return img, boxes, drng_seed


# ------------------------------------------------------------------ build

def _build_into(cfg: dict, ds_dir: str, dataset_id: str) -> dict:
    t0 = time.time()
    img_dir = os.path.join(ds_dir, "images")
    os.makedirs(img_dir, exist_ok=True)
    seed = cfg["seed"]
    counts = {**questions.DEFAULT_COUNTS, **cfg.get("templates_per_tier", {})}
    if not cfg["include_abstain"]:
        counts["abstain"] = 0

    specs = _plan_invoices(cfg)
    invs = [generator.generate_invoice(s["seed"], n_items=s["n_items"], regime=cfg["regime"],
                                       anomaly=s["anomaly"]) for s in specs]
    verify = _verify_assignments(invs, seed)
    abstain, extra = _abstain_assignments(invs, seed, counts.get("abstain", 0) > 0)
    plans: dict[int, list] = {}
    for i, inv in enumerate(invs):
        prng = random.Random(f"plan:{seed}:{inv['invoice_id']}")
        plans[i] = questions.plan_for_invoice(inv, prng, counts=counts, verify=verify[i], offset=i,
                                              abstain=abstain.get(i))
        plans[i] += [(tid, {}) for tid in extra.get(i, [])]
    _balance_bool(plans, invs, "q_intra_state", seed)

    invoice_checks = {"n": len(invs), "dual_calc_ok": 0, "failures": []}
    passed, rejected = [], []
    image_hashes: dict[str, str] = {}
    do_invoice = "invoice" in cfg["families"]
    for i, inv in enumerate(invs):
        vres = ci.verify_invoice(inv)
        if vres["ok"]:
            invoice_checks["dual_calc_ok"] += 1
        else:
            invoice_checks["failures"].append({"invoice_id": inv["invoice_id"], "mismatches": vres["mismatches"][:5]})
        if not do_invoice:
            continue
        vrng = random.Random(f"variants:{seed}:{inv['invoice_id']}")
        for v in _variants(cfg, vrng, i):
            img, boxes, dseed = _render_variant(inv, v, seed)
            dimg, dboxes = perturb.apply_damage(img, boxes, v["damage"], random.Random(dseed))
            scale = DAMAGE_SCALE.get(v["damage"], 1.0)
            heights = {k: (b[3] - b[1]) * scale for k, b in boxes.items()}
            rel = f"images/{inv['invoice_id']}-{questions.variant_key(v)}.png"
            data = _png_bytes(dimg)
            with open(os.path.join(ds_dir, rel), "wb") as f:
                f.write(data)
            image_hashes[rel] = _sha(data)
            for tid, params in plans[i]:
                occl = None
                use_boxes, use_size, use_rel = dboxes, dimg.size, rel
                if tid == "q_abstain_occluded":
                    field = params["field"]
                    if field in boxes:
                        orng = random.Random(f"occlude:{seed}:{inv['invoice_id']}:{field}")
                        oimg = perturb.occlude(img, boxes, field, orng)
                        b2 = dict(boxes)
                        b2[perturb.OCCLUSION_KEY] = perturb.occlusion_rect(boxes[field], img.size)
                        oimg, ob = perturb.apply_damage(oimg, b2, v["damage"], random.Random(dseed))
                        occl = ob.pop(perturb.OCCLUSION_KEY)
                        use_rel = f"images/{inv['invoice_id']}-{questions.variant_key(v)}-occ.png"
                        odata = _png_bytes(oimg)
                        with open(os.path.join(ds_dir, use_rel), "wb") as f:
                            f.write(odata)
                        image_hashes[use_rel] = _sha(odata)
                        use_boxes, use_size = ob, oimg.size
                item = questions.build_item(inv, tid, params, v, use_rel, dataset_id)
                ok, checks, reasons = validate.validate_item(item, inv, use_boxes, use_size, occl, heights)
                item["validation"] = {"passed": ok, "checks": checks}
                pub = questions.public_item(item)
                if ok:
                    passed.append(pub)
                else:
                    rejected.append({**pub, "reasons": reasons})

    # spot determinism: re-render first invoice's first variant in-memory
    chart_list = []
    if "chart" in cfg["families"]:
        cp, cr, chart_list = charts.build_family(invs, cfg, ds_dir, dataset_id, image_hashes, DAMAGE_SCALE)
        passed += cp
        rejected += cr

    spot = None
    if invs and do_invoice:
        inv = invs[0]
        v = _variants(cfg, random.Random(f"variants:{seed}:{inv['invoice_id']}"), 0)[0]
        img, boxes, dseed = _render_variant(json.loads(json.dumps(inv)), v, seed)
        dimg, _ = perturb.apply_damage(img, boxes, v["damage"], random.Random(dseed))
        rel = f"images/{inv['invoice_id']}-{questions.variant_key(v)}.png"
        spot = {"kind": "spot_rerender", "image": rel, "identical": _sha(_png_bytes(dimg)) == image_hashes.get(rel)}

    items_bytes = _write_jsonl(os.path.join(ds_dir, "items.jsonl"), passed)
    _write_jsonl(os.path.join(ds_dir, "rejected.jsonl"), rejected)
    _write_jsonl(os.path.join(ds_dir, "invoices.jsonl"), invs)
    if chart_list:
        _write_jsonl(os.path.join(ds_dir, "charts.jsonl"), chart_list)
        if spot is None:
            spot = charts.spot_check(chart_list, cfg, image_hashes)
    vjson = validate.summarize(dataset_id, passed, rejected, invoice_checks, spot)
    with open(os.path.join(ds_dir, "validation.json"), "w") as f:
        json.dump(vjson, f, indent=2, ensure_ascii=False, default=str)
    with open(os.path.join(ds_dir, "config.json"), "w") as f:
        json.dump(cfg, f, indent=2, sort_keys=True)

    h = hashlib.sha256(items_bytes)
    for rel in sorted(image_hashes):
        h.update(f"{rel}:{image_hashes[rel]}\n".encode())

    def cnt(key, sub=None):
        return dict(sorted(Counter((it[key] if sub is None else it[key][sub]) for it in passed).items()))

    manifest = {
        "dataset_id": dataset_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": cfg,
        "n_items": len(passed),
        "n_invoices": len(invs),
        "n_charts": len(chart_list),
        "n_rejected": len(rejected),
        "n_images": len(image_hashes),
        "n_groups": len({it["group_id"] for it in passed}),
        "counts": {"by_tier": cnt("tier"), "by_layout": cnt("variant", "layout"), "by_lang": cnt("variant", "lang"),
                   "by_numfmt": cnt("variant", "numfmt"), "by_damage": cnt("variant", "damage"),
                   "by_template": cnt("template_id"),
                   "by_family": dict(sorted(Counter(it.get("family", "invoice") for it in passed).items())),
                   "by_anomaly": dict(sorted(Counter(str(inv["anomaly"]) for inv in invs).items()))},
        "content_hash": h.hexdigest(),
        "build_seconds": round(time.time() - t0, 2),
    }
    with open(os.path.join(ds_dir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    return manifest


def build_dataset(config: dict, data_dir: str) -> dict:
    """Build (or deterministically rebuild) a dataset. Returns the manifest."""
    cfg = normalize_config(config)
    dataset_id = dataset_id_for(cfg)
    ds_dir = os.path.join(data_dir, "datasets", dataset_id)
    if os.path.isdir(ds_dir):
        shutil.rmtree(ds_dir)
    os.makedirs(ds_dir, exist_ok=True)
    return _build_into(cfg, ds_dir, dataset_id)


def _hash_tree(ds_dir: str) -> dict[str, str]:
    out = {}
    for name in ("items.jsonl", "rejected.jsonl", "invoices.jsonl", "charts.jsonl"):
        p = os.path.join(ds_dir, name)
        if os.path.exists(p):
            with open(p, "rb") as f:
                out[name] = _sha(f.read())
    img_dir = os.path.join(ds_dir, "images")
    if os.path.isdir(img_dir):
        for fn in sorted(os.listdir(img_dir)):
            with open(os.path.join(img_dir, fn), "rb") as f:
                out[f"images/{fn}"] = _sha(f.read())
    return out


def check_determinism(dataset_id: str, data_dir: str) -> dict:
    """Rebuild the dataset from its config.json in a temp dir and compare SHA-256 of
    items/rejected/invoices JSONL and every image. Records the result in
    validation.json["determinism"]."""
    ds_dir = os.path.join(data_dir, "datasets", dataset_id)
    with open(os.path.join(ds_dir, "config.json")) as f:
        cfg = json.load(f)
    tmp = tempfile.mkdtemp(prefix="il_det_")
    try:
        _build_into(normalize_config(cfg), tmp, dataset_id)
        a, b = _hash_tree(ds_dir), _hash_tree(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    mismatches = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    res = {"identical": not mismatches, "n_checked": len(set(a) | set(b)), "mismatches": mismatches[:50],
           "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    vp = os.path.join(ds_dir, "validation.json")
    try:
        with open(vp) as f:
            vj = json.load(f)
        vj["determinism"] = {"kind": "full_rebuild", **res}
        with open(vp, "w") as f:
            json.dump(vj, f, indent=2, ensure_ascii=False)
    except (OSError, ValueError):
        pass
    return {k: res[k] for k in ("identical", "n_checked", "mismatches")}
