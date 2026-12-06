"""FastAPI app: `uvicorn invoicelens.api:app`. Endpoints per SPEC "HTTP API"."""
from __future__ import annotations

import importlib
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import models, runner, store

VERSION = "0.1.0"
MAX_INVOICES = 60
log = logging.getLogger("invoicelens.api")

OPTIONS = {
    "layouts": ["classic", "modern", "thermal"],
    "langs": ["en", "bi"],
    "numfmts": ["indian", "western"],
    "damages": ["clean", "light", "medium", "heavy"],
    "regimes": ["gst2", "legacy"],
    "tiers": ["extract", "lookup", "compute", "verify", "abstain"],
    "anomalies": ["total_mismatch", "invalid_gstin", "wrong_tax_split"],
    "sweep_axes": ["damage", "n_items"],
    "max_invoices": MAX_INVOICES,
    "families": ["invoice", "chart"],
    "max_charts": 60,
}
DEFAULT_CONFIG = {
    "seed": 42, "n_invoices": 40, "layouts": ["classic", "modern", "thermal"], "langs": ["en", "bi"],
    "numfmts": ["indian", "western"], "damages": ["clean", "medium"], "regime": "gst2",
    "anomaly_rate": 0.35, "variants_per_invoice": 3, "include_abstain": True, "sweep": None,
    "families": ["invoice", "chart"], "n_charts": 24,
}
DEMO_CONFIG = {**DEFAULT_CONFIG, "n_invoices": 16}
DEMO_MODELS = ["oracle", "blind", "mock"]

bootstrap_state: dict[str, Any] = {"status": "idle", "detail": None}


def _factory():
    """Import lazily so the API starts even before factory.py exists."""
    try:
        return importlib.import_module("invoicelens.factory")
    except ImportError as e:
        raise HTTPException(503, f"dataset factory unavailable: {e}")


def _options() -> dict:
    """Static options, overridden by the factory's (render/perturb are the source of truth)."""
    opts = dict(OPTIONS)
    try:
        f = importlib.import_module("invoicelens.factory")
        opts.update({k: list(v) for k, v in (getattr(f, "OPTIONS", {}) or {}).items()})
    except ImportError:
        pass
    return opts


def _root() -> Path:
    return store.data_dir()


def bootstrap(root: Path | None = None) -> None:
    """Build a small demo dataset + baseline runs if the data dir is empty."""
    root = root or _root()
    try:
        resumed = runner.resume_interrupted(root)
        if resumed:
            log.info("resumed runs: %s", resumed)
        if store.list_datasets(root):
            bootstrap_state.update(status="skipped", detail="datasets already present")
            return
        bootstrap_state.update(status="building", detail="building demo dataset (seed 42, 16 invoices)")
        try:
            factory = importlib.import_module("invoicelens.factory")
        except ImportError as e:
            bootstrap_state.update(status="unavailable", detail=f"factory not importable: {e}")
            return
        manifest = factory.build_dataset(dict(DEMO_CONFIG), str(root))
        ds = manifest["dataset_id"]
        for m in DEMO_MODELS:
            bootstrap_state.update(status="running", detail=f"running {m} on {ds}")
            runner.start_run(ds, m, root=root, background=False)
        bootstrap_state.update(status="done", detail=ds)
    except Exception as e:  # never crash the server because of the demo
        log.exception("bootstrap failed")
        bootstrap_state.update(status="error", detail=f"{type(e).__name__}: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not os.environ.get("INVOICELENS_NO_BOOTSTRAP"):
        threading.Thread(target=bootstrap, name="bootstrap", daemon=True).start()
    yield


app = FastAPI(title="InvoiceLens", version=VERSION, lifespan=lifespan)
_origins = os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in _origins if o.strip()],
                   allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------ helpers

def _need_dataset(dataset_id: str) -> str:
    try:
        store.safe_id(dataset_id)
    except ValueError:
        raise HTTPException(400, "invalid dataset id")
    if not store.dataset_exists(dataset_id, _root()):
        raise HTTPException(404, f"dataset {dataset_id} not found")
    return dataset_id


def _need_run(run_id: str) -> dict:
    try:
        store.safe_id(run_id)
    except ValueError:
        raise HTTPException(400, "invalid run id")
    run = store.read_json(store.run_dir(run_id, _root()) / "run.json")
    if not run:
        raise HTTPException(404, f"run {run_id} not found")
    return run


def image_url(dataset_id: str, image: str | None) -> str | None:
    if not image:
        return None
    return f"/api/datasets/{dataset_id}/images/{os.path.basename(image)}"


def _with_url(it: dict) -> dict:
    return {**it, "image_url": image_url(it.get("dataset_id"), it.get("image"))}


def _anomaly_match(it: dict, anomaly: str | None) -> bool:
    if anomaly in (None, ""):
        return True
    a = it.get("anomaly")
    if anomaly in ("none", "false", "clean"):
        return a is None
    if anomaly in ("any", "true"):
        return a is not None
    return a == anomaly


# ------------------------------------------------------------------ meta

@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION, "bootstrap": bootstrap_state}


@app.get("/api/config/options")
def config_options():
    defaults = dict(DEFAULT_CONFIG)
    try:
        f = importlib.import_module("invoicelens.factory")
        defaults.update(getattr(f, "DEFAULT_CONFIG", {}) or {})
    except ImportError:
        pass
    opts = _options()
    # knob lists are also exposed at top level (the frontend reads them there)
    return {**opts, "options": opts, "defaults": defaults, "demo": DEMO_CONFIG}


# ------------------------------------------------------------------ datasets

@app.post("/api/datasets")
def create_dataset(config: dict = Body(default_factory=dict)):
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    try:
        n = int(cfg.get("n_invoices", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "n_invoices must be an integer")
    if not 1 <= n <= MAX_INVOICES:
        raise HTTPException(400, f"n_invoices must be between 1 and {MAX_INVOICES}")
    options = _options()
    for key, opt in (("layouts", "layouts"), ("langs", "langs"), ("numfmts", "numfmts"), ("damages", "damages")):
        vals = cfg.get(key)
        if not isinstance(vals, list) or not vals or any(v not in options[opt] for v in vals):
            raise HTTPException(400, f"{key} must be a non-empty subset of {options[opt]}")
    if cfg.get("regime") not in options["regimes"]:
        raise HTTPException(400, f"regime must be one of {options['regimes']}")
    fams = cfg.get("families")
    if not isinstance(fams, list) or not fams or any(f not in options["families"] for f in fams):
        raise HTTPException(400, f"families must be a non-empty subset of {options['families']}")
    try:
        n_charts = int(cfg.get("n_charts", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "n_charts must be an integer")
    if not 0 <= n_charts <= OPTIONS["max_charts"]:
        raise HTTPException(400, f"n_charts must be between 0 and {OPTIONS['max_charts']}")
    factory = _factory()
    try:
        manifest = factory.build_dataset(cfg, str(_root()))
    except (ValueError, KeyError) as e:
        raise HTTPException(400, f"invalid config: {e}")
    return {"dataset_id": manifest["dataset_id"], "manifest": manifest}


@app.get("/api/datasets")
def list_datasets():
    return store.list_datasets(_root())


@app.get("/api/datasets/{dataset_id}")
def get_dataset(dataset_id: str):
    _need_dataset(dataset_id)
    root = _root()
    return {"manifest": store.load_manifest(dataset_id, root),
            "validation": _with_dataset_gates(store.load_validation(dataset_id, root))}


def _with_dataset_gates(v: Optional[dict]) -> Optional[dict]:
    """Expose the dataset-level gates (blind, determinism) alongside the per-item gates."""
    if not v:
        return v
    v = dict(v)
    gates = dict(v.get("gates") or {})
    per = (v.get("blind") or {}).get("per_template") or {}
    scored = [t for t, b in per.items() if not b.get("exempt")]
    flagged = v.get("flagged_templates") or []
    gates["blind"] = {"passed": len(scored) - len(flagged), "total": len(scored), "ok": not flagged,
                      "note": f"{len(flagged)} template(s) flagged" if flagged else "no leaky templates"}
    det = v.get("determinism")
    if det:
        gates["determinism"] = {"identical": bool(det.get("identical")), "n_checked": det.get("n_checked"),
                                "note": "identical" if det.get("identical") else "mismatch"}
    v["gates"] = gates
    return v


@app.get("/api/datasets/{dataset_id}/items")
def list_items(dataset_id: str, tier: Optional[str] = None, layout: Optional[str] = None,
               damage: Optional[str] = None, lang: Optional[str] = None, numfmt: Optional[str] = None,
               anomaly: Optional[str] = None, template: Optional[str] = None, group: Optional[str] = None,
               family: Optional[str] = None,
               offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=1000)):
    _need_dataset(dataset_id)
    items = store.load_items(dataset_id, _root())
    v = lambda it, k: (it.get("variant") or {}).get(k)  # noqa: E731
    sel = [it for it in items
           if (not tier or it.get("tier") == tier)
           and (not layout or v(it, "layout") == layout)
           and (not damage or v(it, "damage") == damage)
           and (not lang or v(it, "lang") == lang)
           and (not numfmt or v(it, "numfmt") == numfmt)
           and (not template or it.get("template_id") == template)
           and (not group or it.get("group_id") == group)
           and (not family or (it.get("family") or "invoice") == family)
           and _anomaly_match(it, anomaly)]
    return {"total": len(sel), "items": [_with_url(it) for it in sel[offset:offset + limit]]}


@app.get("/api/datasets/{dataset_id}/items/{item_id}")
def get_item(dataset_id: str, item_id: str):
    _need_dataset(dataset_id)
    root = _root()
    it = store.items_by_id(dataset_id, root).get(item_id)
    if not it:
        raise HTTPException(404, f"item {item_id} not found")
    inv = store.load_invoices(dataset_id, root).get(it.get("invoice_id"))
    siblings = [s["item_id"] for s in store.load_items(dataset_id, root)
                if s.get("group_id") == it.get("group_id") and s["item_id"] != item_id]
    return {**_with_url(it), "invoice": inv, "group_items": siblings}


@app.get("/api/datasets/{dataset_id}/images/{filename}")
def get_image(dataset_id: str, filename: str):
    _need_dataset(dataset_id)
    try:
        store.safe_id(filename)
    except ValueError:
        raise HTTPException(400, "invalid filename")
    path = store.dataset_dir(dataset_id, _root()) / "images" / filename
    if not path.is_file():
        raise HTTPException(404, "image not found")
    media = "image/jpeg" if filename.lower().endswith((".jpg", ".jpeg")) else "image/png"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=3600"})


@app.post("/api/datasets/{dataset_id}/determinism")
def determinism(dataset_id: str):
    _need_dataset(dataset_id)
    factory = _factory()
    if not hasattr(factory, "check_determinism"):
        raise HTTPException(503, "factory.check_determinism not available")
    res = factory.check_determinism(dataset_id, str(_root()))
    return res


# ------------------------------------------------------------------ models & runs

@app.get("/api/models")
def get_models():
    return models.list_models()


class RunRequest(BaseModel):
    dataset_id: str
    model: str
    limit: Optional[int] = Field(default=None, ge=1, le=100000)


@app.post("/api/runs")
def create_run(req: RunRequest):
    _need_dataset(req.dataset_id)
    try:
        run_id = runner.start_run(req.dataset_id, req.model, req.limit, root=_root())
    except KeyError as e:
        raise HTTPException(400, str(e).strip("'\""))
    except PermissionError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return {"run_id": run_id}


@app.get("/api/runs")
def list_runs(dataset_id: Optional[str] = None):
    runs = store.list_runs(_root())
    if dataset_id:
        runs = [r for r in runs if r.get("dataset_id") == dataset_id]
    return runs


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    run = _need_run(run_id)
    root = _root()
    m = store.read_json(store.run_dir(run_id, root) / "metrics.json") if run.get("status") != "running" else None
    return {"run": run, "metrics": m, "progress": runner.progress(run_id, root), "status": run.get("status")}


@app.post("/api/runs/{run_id}/resume")
def resume(run_id: str):
    run = _need_run(run_id)
    if runner.is_active(run_id):
        return {"run_id": run_id, "resumed": False, "detail": "already running"}
    if run.get("status") == "done":
        return {"run_id": run_id, "resumed": False, "detail": "already done"}
    return {"run_id": run_id, "resumed": runner.resume_run(run_id, _root())}


def _joined_results(run: dict) -> list[dict]:
    root = _root()
    items = store.items_by_id(run["dataset_id"], root)
    out = []
    for r in runner.load_results(run["run_id"], root):
        it = items.get(r["item_id"])
        if it:
            out.append({**r, "item": _with_url(it)})
    order = {iid: i for i, iid in enumerate(items)}
    out.sort(key=lambda r: order.get(r["item_id"], 0))
    return out


def _parse_bool(v: Optional[str]) -> Optional[bool]:
    if v is None or v == "":
        return None
    if v.lower() in ("true", "1", "yes"):
        return True
    if v.lower() in ("false", "0", "no"):
        return False
    raise HTTPException(400, "boolean query param must be true/false")


@app.get("/api/runs/{run_id}/results")
def run_results(run_id: str, correct: Optional[str] = None, tier: Optional[str] = None,
                layout: Optional[str] = None, damage: Optional[str] = None,
                abstained: Optional[str] = None, family: Optional[str] = None,
                offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=1000)):
    run = _need_run(run_id)
    c, ab = _parse_bool(correct), _parse_bool(abstained)
    rows = [r for r in _joined_results(run)
            if (c is None or bool(r.get("correct")) == c)
            and (ab is None or bool(r.get("abstained")) == ab)
            and (not tier or r["item"].get("tier") == tier)
            and (not layout or r["item"]["variant"].get("layout") == layout)
            and (not damage or r["item"]["variant"].get("damage") == damage)
            and (not family or (r["item"].get("family") or "invoice") == family)]
    return {"total": len(rows), "results": rows[offset:offset + limit]}


@app.get("/api/runs/{run_id}/failures")
def run_failures(run_id: str, tier: Optional[str] = None, offset: int = Query(0, ge=0),
                 limit: int = Query(24, ge=1, le=500), family: Optional[str] = None):
    """Gallery-friendly list of wrong answers."""
    run = _need_run(run_id)
    rows = [r for r in _joined_results(run) if not r.get("correct")
            and (not tier or r["item"].get("tier") == tier)
            and (not family or (r["item"].get("family") or "invoice") == family)]
    out = []
    for r in rows[offset:offset + limit]:
        it = r["item"]
        out.append({
            "item_id": r["item_id"], "image_url": it.get("image_url"), "question": it.get("question"),
            "expected": it.get("answer"), "raw": r.get("raw"), "parsed": r.get("parsed"),
            "abstained": r.get("abstained"), "error": r.get("error"), "tier": it.get("tier"),
            "template_id": it.get("template_id"), "variant": it.get("variant"), "anomaly": it.get("anomaly"),
            "item": it,
        })
    return {"total": len(rows), "failures": out}


@app.get("/api/compare")
def compare(runs: str = Query(..., description="comma-separated run ids")):
    ids = [r.strip() for r in runs.split(",") if r.strip()]
    if not ids:
        raise HTTPException(400, "runs is required")
    root = _root()
    entries = []
    for rid in ids:
        run = _need_run(rid)
        entries.append({"run": run, "metrics": store.read_json(store.run_dir(rid, root) / "metrics.json")})
    out: dict[str, Any] = {"runs": entries}
    if len(ids) == 2 and entries[0]["run"]["dataset_id"] == entries[1]["run"]["dataset_id"]:
        a = {r["item_id"]: r for r in runner.load_results(ids[0], root)}
        b = {r["item_id"]: r for r in runner.load_results(ids[1], root)}
        common = set(a) & set(b)
        both = sum(1 for i in common if a[i].get("correct") and b[i].get("correct"))
        only_a = sum(1 for i in common if a[i].get("correct") and not b[i].get("correct"))
        only_b = sum(1 for i in common if b[i].get("correct") and not a[i].get("correct"))
        out["paired"] = {"n": len(common), "both_correct": both, "only_a": only_a, "only_b": only_b,
                         "neither": len(common) - both - only_a - only_b}
    return out



# ---------------------------------------------------------------- GSTIN checker (SPEC addendum B)
from . import gstin_check  # noqa: E402

GSTIN_BATCH_MAX = 200


@app.post("/api/gstin/check")
def gstin_check_one(body: dict = Body(...)):
    if not isinstance(body, dict) or not isinstance(body.get("gstin"), str):
        raise HTTPException(400, "body must be {\"gstin\": \"...\"}")
    return gstin_check.check_gstin(body["gstin"])


@app.post("/api/gstin/batch")
def gstin_check_batch(body: dict = Body(...)):
    items = body.get("gstins") if isinstance(body, dict) else None
    if not isinstance(items, list) or not all(isinstance(g, str) for g in items):
        raise HTTPException(400, "body must be {\"gstins\": [\"...\", ...]}")
    if len(items) > GSTIN_BATCH_MAX:
        raise HTTPException(400, f"at most {GSTIN_BATCH_MAX} GSTINs per batch")
    return [gstin_check.check_gstin(g) for g in items]


@app.get("/api/gstin/examples")
def gstin_examples():
    return gstin_check.make_examples()
