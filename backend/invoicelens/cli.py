"""Command line: python -m invoicelens {build,determinism,samples,mutate}."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import factory

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)

SAMPLES_CONFIG = {
    "seed": 2026, "n_invoices": 10, "layouts": ["classic", "modern", "thermal"], "langs": ["en", "bi"],
    "numfmts": ["indian", "western"], "damages": ["clean", "light", "medium", "heavy"], "regime": "gst2",
    "anomaly_rate": 0.5, "variants_per_invoice": 3, "include_abstain": True, "sweep": None,
    "families": ["invoice", "chart"], "n_charts": 10,
}


def default_data_dir() -> str:
    return os.environ.get("DATA_DIR", os.path.join(BACKEND_DIR, "data"))


def _summary(m: dict) -> str:
    c = m["counts"]
    return (f"{m['dataset_id']}: {m['n_items']} items ({m['n_rejected']} rejected), {m['n_invoices']} invoices, "
            f"{m['n_images']} images in {m['build_seconds']}s\n  by_tier={c['by_tier']}\n  by_layout={c['by_layout']}"
            f"\n  by_damage={c['by_damage']}\n  by_family={c.get('by_family')}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="invoicelens")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build a dataset")
    b.add_argument("--seed", type=int, default=42)
    b.add_argument("--n", type=int, default=40)
    b.add_argument("--out", default=None, help="data dir (default $DATA_DIR or backend/data)")
    b.add_argument("--config", default=None, help="JSON file with a full config")
    b.add_argument("--damages", default=None, help="comma list, e.g. clean,medium,heavy")
    b.add_argument("--anomaly-rate", type=float, default=None)
    b.add_argument("--variants", type=int, default=None)
    b.add_argument("--regime", default=None)
    b.add_argument("--families", default=None, help="comma list of invoice,chart (default both)")
    b.add_argument("--n-charts", type=int, default=None, help="number of charts (chart family)")
    b.add_argument("--sweep", default=None, help="axis=values e.g. damage=clean,light,medium,heavy")
    d = sub.add_parser("determinism", help="rebuild a dataset and compare hashes")
    d.add_argument("dataset_id")
    d.add_argument("--out", default=None)
    s = sub.add_parser("samples", help="build the committed showcase dataset into samples/")
    s.add_argument("--out", default=os.path.join(PROJECT_ROOT, "samples"))
    mu = sub.add_parser("mutate", help="mutation-test the validation gates and the scorer on a built dataset")
    mu.add_argument("dataset_dir", help="path to a dataset directory, e.g. samples/datasets/<id>")
    mu.add_argument("--n", type=int, default=200, help="number of accepted items to mutate")
    mu.add_argument("--seed", type=int, default=0)
    mu.add_argument("--out", default=os.path.join(PROJECT_ROOT, "docs", "validation"))
    a = ap.parse_args(argv)

    if a.cmd == "build":
        cfg = {}
        if a.config:
            with open(a.config) as f:
                cfg = json.load(f)
        cfg.update({"seed": a.seed, "n_invoices": a.n})
        if a.damages:
            cfg["damages"] = a.damages.split(",")
        if a.anomaly_rate is not None:
            cfg["anomaly_rate"] = a.anomaly_rate
        if a.variants is not None:
            cfg["variants_per_invoice"] = a.variants
        if a.regime:
            cfg["regime"] = a.regime
        if a.families:
            cfg["families"] = [f.strip() for f in a.families.split(",") if f.strip()]
        if a.n_charts is not None:
            cfg["n_charts"] = a.n_charts
        if a.sweep:
            axis, vals = a.sweep.split("=", 1)
            cfg["sweep"] = {"axis": axis, "values": [v if axis == "damage" else int(v) for v in vals.split(",")]}
        m = factory.build_dataset(cfg, a.out or default_data_dir())
        print(_summary(m))
        return 0
    if a.cmd == "determinism":
        t = time.time()
        r = factory.check_determinism(a.dataset_id, a.out or default_data_dir())
        print(json.dumps(r, indent=2), f"\n({time.time() - t:.1f}s)")
        return 0 if r["identical"] else 1
    if a.cmd == "samples":
        m = factory.build_dataset(SAMPLES_CONFIG, a.out)
        print(_summary(m))
        print("written to", os.path.join(a.out, "datasets", m["dataset_id"]))
        return 0
    if a.cmd == "mutate":
        from . import mutation
        r = mutation.run(a.dataset_dir, n=a.n, seed=a.seed)
        jp, mp = mutation.write_report(r, a.out)
        g, sc = r["gate"], r["scorer"]
        print(f"gate mutants killed {g['killed']}/{g['total']} ({g['kill_rate']}); "
              f"scorer mutants exposed {sc['n_exposed']}/{sc['n_mutants']}; {len(g['survivors'])} survivors")
        print("wrote", mp, "and", jp)
        return 0 if (g["kill_rate"] or 0) >= 0.95 and sc["n_exposed"] == sc["n_mutants"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
