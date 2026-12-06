"""Run a model over a dataset in a background thread.

Writes `$DATA_DIR/runs/<run_id>/{run.json, results.jsonl, metrics.json}`.
Resumable: results.jsonl is append-only; on resume, items that already have a
non-error result are skipped. `limit` takes a deterministic sample stratified
across tiers that keeps whole consistency groups together.
"""
from __future__ import annotations

import json
import logging
import random
import secrets
import threading
import time
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import metrics as metrics_mod
from . import models, scoring, store

log = logging.getLogger("invoicelens.runner")

_active: dict[str, dict] = {}   # run_id -> {"done", "total", "thread"}
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def select_items(items: list[dict], limit: int | None, salt: str = "") -> list[dict]:
    """Stratified (by tier) deterministic sample of whole groups, up to `limit` items."""
    if not limit or limit >= len(items):
        return list(items)
    groups: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        groups[it.get("group_id") or it["item_id"]].append(it)
    by_tier: dict[str, list[str]] = defaultdict(list)
    for gid, its in groups.items():
        by_tier[its[0].get("tier")].append(gid)
    rng = random.Random(f"sample:{salt}:{limit}")
    order = [t for t in metrics_mod.TIERS if t in by_tier] + sorted(t for t in by_tier if t not in metrics_mod.TIERS)
    for t in order:
        by_tier[t].sort()
        rng.shuffle(by_tier[t])
    chosen: list[dict] = []
    idx = {t: 0 for t in order}
    while len(chosen) < limit and any(idx[t] < len(by_tier[t]) for t in order):
        for t in order:
            if len(chosen) >= limit:
                break
            if idx[t] < len(by_tier[t]):
                g = groups[by_tier[t][idx[t]]]
                idx[t] += 1
                chosen.extend(g[: limit - len(chosen)])
    keep = {it["item_id"] for it in chosen}
    return [it for it in items if it["item_id"] in keep]  # preserve dataset order


def _write_run(run: dict, root=None):
    store.write_json(store.run_dir(run["run_id"], root) / "run.json", run)


def create_run(dataset_id: str, model: str, limit: int | None = None, root=None) -> dict:
    if not store.dataset_exists(dataset_id, root):
        raise FileNotFoundError(f"dataset {dataset_id} not found")
    adapter = models.get_adapter(model)  # raises KeyError for unknown
    if not adapter.configured():
        raise PermissionError(f"model {model} is not configured (set {' or '.join(adapter.env_key)})")
    items = select_items(store.load_items(dataset_id, root), limit, dataset_id)
    run_id = f"run_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}_{model}_{secrets.token_hex(2)}"
    info = adapter.info()
    run = {
        "run_id": run_id, "dataset_id": dataset_id, "model": model,
        "model_label": info["label"], "model_kind": info["kind"], "model_name": info.get("model"),
        "limit": limit, "n_total": len(items), "status": "running",
        "created_at": _now(), "finished_at": None, "error": None,
    }
    _write_run(run, root)
    return run


def start_run(dataset_id: str, model: str, limit: int | None = None, root=None, background=True) -> str:
    run = create_run(dataset_id, model, limit, root)
    _launch(run, root, background)
    return run["run_id"]


def _launch(run: dict, root, background: bool):
    rid = run["run_id"]
    state = {"done": 0, "total": run["n_total"], "thread": None}
    with _lock:
        _active[rid] = state
    if background:
        t = threading.Thread(target=execute, args=(rid, root), name=f"run-{rid}", daemon=True)
        state["thread"] = t
        t.start()
    else:
        execute(rid, root)


def resume_run(run_id: str, root=None, background=True) -> bool:
    run = store.read_json(store.run_dir(run_id, root) / "run.json")
    if not run:
        return False
    with _lock:
        st = _active.get(run_id)
        if st and st.get("thread") and st["thread"].is_alive():
            return False
    run["status"] = "running"
    run["error"] = None
    _write_run(run, root)
    _launch(run, root, background)
    return True


def resume_interrupted(root=None) -> list[str]:
    """Resume runs left in 'running' state by a previous process."""
    resumed = []
    for r in store.list_runs(root):
        if r.get("status") == "running" and r["run_id"] not in _active:
            try:
                if resume_run(r["run_id"], root):
                    resumed.append(r["run_id"])
            except Exception:  # pragma: no cover
                log.exception("resume failed for %s", r["run_id"])
    return resumed


def execute(run_id: str, root=None):
    rdir = store.run_dir(run_id, root)
    run = store.read_json(rdir / "run.json")
    try:
        all_items = store.load_items(run["dataset_id"], root)
        items = select_items(all_items, run.get("limit"), run["dataset_id"])
        ds_dir = store.dataset_dir(run["dataset_id"], root)
        adapter = models.get_adapter(run["model"], all_items)
        res_path = rdir / "results.jsonl"
        prior = {r["item_id"]: r for r in store.read_jsonl(res_path) if not r.get("error")}
        # compact: rewrite file without stale error rows so the latest result wins
        with open(res_path, "w", encoding="utf-8") as f:
            for r in prior.values():
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        todo = [it for it in items if it["item_id"] not in prior]
        state = _active.setdefault(run_id, {"done": 0, "total": len(items), "thread": None})
        state["total"] = len(items)
        state["done"] = len(items) - len(todo)
        wlock = threading.Lock()

        def one(it):
            t0 = time.perf_counter()
            raw, err = None, None
            try:
                raw = adapter.answer(it, str(ds_dir / it["image"]))
            except Exception as e:  # recorded per item; never includes keys
                err = f"{type(e).__name__}: {str(e)[:300]}"
            latency = round((time.perf_counter() - t0) * 1000, 1)
            sc = scoring.score(it, raw)
            row = {"item_id": it["item_id"], "model": run["model"], "raw": raw, **sc,
                   "latency_ms": latency, "error": err}
            with wlock:
                with open(res_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                state["done"] += 1

        workers = max(1, int(getattr(adapter, "concurrency", 1)))
        if workers == 1:
            for it in todo:
                one(it)
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(one, todo))
        results = finalize(run_id, root)
        run = store.read_json(rdir / "run.json")
        run["status"] = "done"
        run["finished_at"] = _now()
        run["accuracy"] = results.get("accuracy")
        n_err = results.get("errors", 0)
        if n_err and n_err == results.get("n"):
            run["status"] = "error"
            run["error"] = "every item failed; see results for details"
        _write_run(run, root)
    except Exception as e:
        log.exception("run %s failed", run_id)
        run = store.read_json(rdir / "run.json") or {"run_id": run_id}
        run["status"] = "error"
        run["error"] = f"{type(e).__name__}: {e}"
        run["traceback"] = traceback.format_exc()[-2000:]
        run["finished_at"] = _now()
        _write_run(run, root)
    finally:
        with _lock:
            st = _active.get(run_id)
            if st:
                st["thread"] = None


def finalize(run_id: str, root=None) -> dict:
    rdir = store.run_dir(run_id, root)
    run = store.read_json(rdir / "run.json")
    results = load_results(run_id, root)
    m = metrics_mod.compute_metrics(results, store.items_by_id(run["dataset_id"], root), run)
    store.write_json(rdir / "metrics.json", m)
    return m


def load_results(run_id: str, root=None) -> list[dict]:
    rows = store.read_jsonl(store.run_dir(run_id, root) / "results.jsonl")
    latest = {}
    for r in rows:
        latest[r["item_id"]] = r  # last write wins
    return list(latest.values())


def progress(run_id: str, root=None) -> dict:
    run = store.read_json(store.run_dir(run_id, root) / "run.json") or {}
    with _lock:
        st = _active.get(run_id)
    if st and run.get("status") == "running":
        return {"done": st["done"], "total": st["total"]}
    done = len(load_results(run_id, root))
    return {"done": done, "total": run.get("n_total", done)}


def is_active(run_id: str) -> bool:
    with _lock:
        st = _active.get(run_id)
        return bool(st and st.get("thread") and st["thread"].is_alive())


def wait(run_id: str, timeout: float = 120.0) -> None:
    with _lock:
        st = _active.get(run_id)
    t = st.get("thread") if st else None
    if t:
        t.join(timeout)
