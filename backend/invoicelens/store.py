"""Filesystem layout helpers for datasets and runs (see SPEC "Dataset dir" / "Runs")."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

_DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data"
_cache: dict = {}
_cache_lock = threading.Lock()


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR") or _DEFAULT_DATA)


def datasets_root(root: str | os.PathLike | None = None) -> Path:
    return Path(root or data_dir()) / "datasets"


def runs_root(root: str | os.PathLike | None = None) -> Path:
    return Path(root or data_dir()) / "runs"


def safe_id(x: str) -> str:
    """Reject path traversal in ids/filenames coming from URLs."""
    if not x or "/" in x or "\\" in x or x.startswith(".") or "\x00" in x:
        raise ValueError(f"bad id: {x!r}")
    return x


def dataset_dir(dataset_id: str, root=None) -> Path:
    return datasets_root(root) / safe_id(dataset_id)


def read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue  # tolerate a torn last line (crash mid-write)
    except FileNotFoundError:
        pass
    return out


def _cached_jsonl(path: Path) -> list[dict]:
    try:
        mtime = path.stat().st_mtime_ns
    except FileNotFoundError:
        return []
    key = str(path)
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] == mtime:
            return hit[1]
    rows = read_jsonl(path)
    with _cache_lock:
        _cache[key] = (mtime, rows)
    return rows


def dataset_exists(dataset_id: str, root=None) -> bool:
    try:
        return (dataset_dir(dataset_id, root) / "items.jsonl").exists()
    except ValueError:
        return False


def list_datasets(root=None) -> list[dict]:
    base = datasets_root(root)
    if not base.exists():
        return []
    out = []
    for d in base.iterdir():
        m = read_json(d / "manifest.json")
        if m and (d / "items.jsonl").exists():
            out.append(m)
    out.sort(key=lambda m: m.get("created_at") or "", reverse=True)
    return out


def load_manifest(dataset_id: str, root=None) -> dict | None:
    return read_json(dataset_dir(dataset_id, root) / "manifest.json")


def load_validation(dataset_id: str, root=None) -> dict | None:
    return read_json(dataset_dir(dataset_id, root) / "validation.json")


def load_items(dataset_id: str, root=None) -> list[dict]:
    return _cached_jsonl(dataset_dir(dataset_id, root) / "items.jsonl")


def items_by_id(dataset_id: str, root=None) -> dict:
    return {it["item_id"]: it for it in load_items(dataset_id, root)}


def load_invoices(dataset_id: str, root=None) -> dict:
    return {inv["invoice_id"]: inv for inv in _cached_jsonl(dataset_dir(dataset_id, root) / "invoices.jsonl")}


def run_dir(run_id: str, root=None) -> Path:
    return runs_root(root) / safe_id(run_id)


def list_runs(root=None) -> list[dict]:
    base = runs_root(root)
    if not base.exists():
        return []
    out = [r for r in (read_json(d / "run.json") for d in base.iterdir() if d.is_dir()) if r]
    out.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return out
