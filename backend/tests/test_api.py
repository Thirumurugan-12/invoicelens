import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from invoicelens import api

FIX = Path(__file__).parent / "fixtures" / "data"
DS = "ds_fixture"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    shutil.copytree(FIX / "datasets", tmp_path / "datasets")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INVOICELENS_NO_BOOTSTRAP", "1")
    with TestClient(api.app) as c:
        yield c


def _wait(c, rid, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = c.get(f"/api/runs/{rid}").json()
        if r["status"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_health_options_models(client):
    h = client.get("/api/health").json()
    assert h["ok"] is True and "version" in h
    o = client.get("/api/config/options").json()
    assert "classic" in o["options"]["layouts"] and o["defaults"]["seed"] == 42
    ms = client.get("/api/models").json()
    assert [m["id"] for m in ms][:3] == ["oracle", "blind", "mock"]
    assert all({"id", "label", "kind", "configured"} <= set(m) for m in ms)


def test_datasets_and_items(client):
    ds = client.get("/api/datasets").json()
    assert [d["dataset_id"] for d in ds] == [DS]
    d = client.get(f"/api/datasets/{DS}").json()
    assert d["manifest"]["n_items"] == 28 and d["validation"] is not None
    r = client.get(f"/api/datasets/{DS}/items", params={"limit": 5}).json()
    assert r["total"] == 28 and len(r["items"]) == 5
    assert r["items"][0]["image_url"].startswith(f"/api/datasets/{DS}/images/")
    assert client.get(f"/api/datasets/{DS}/items", params={"tier": "verify"}).json()["total"] == 4
    assert client.get(f"/api/datasets/{DS}/items", params={"damage": "medium", "lang": "bi"}).json()["total"] == 14
    assert client.get(f"/api/datasets/{DS}/items", params={"anomaly": "total_mismatch"}).json()["total"] == 14
    assert client.get(f"/api/datasets/{DS}/items", params={"anomaly": "none"}).json()["total"] == 14
    iid = r["items"][0]["item_id"]
    one = client.get(f"/api/datasets/{DS}/items/{iid}").json()
    assert one["invoice"]["invoice_id"] == one["invoice_id"] and len(one["group_items"]) == 1
    img = client.get(one["image_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content[:4] == b"\x89PNG"


def test_404s_and_400s(client):
    assert client.get("/api/datasets/nope").status_code == 404
    assert client.get(f"/api/datasets/{DS}/items/nope").status_code == 404
    assert client.get(f"/api/datasets/{DS}/images/nope.png").status_code == 404
    assert client.get(f"/api/datasets/{DS}/images/..%2Fmanifest.json").status_code in (400, 404)
    assert client.get("/api/runs/nope").status_code == 404
    assert client.post("/api/runs", json={"dataset_id": DS, "model": "nope"}).status_code == 400
    assert client.post("/api/runs", json={"dataset_id": "nope", "model": "oracle"}).status_code == 404
    assert client.post("/api/runs", json={"dataset_id": DS}).status_code == 422
    assert client.post("/api/datasets", json={"n_invoices": 999}).status_code == 400
    assert client.post("/api/datasets", json={"layouts": ["bogus"]}).status_code == 400


def test_runs_flow(client):
    ids = {}
    for m in ("oracle", "blind", "mock"):
        r = client.post("/api/runs", json={"dataset_id": DS, "model": m})
        assert r.status_code == 200, r.text
        ids[m] = r.json()["run_id"]
    for m, rid in ids.items():
        r = _wait(client, rid)
        assert r["status"] == "done", r
        assert r["progress"] == {"done": 28, "total": 28}
        assert r["metrics"]["n"] == 28
    assert client.get(f"/api/runs/{ids['oracle']}").json()["metrics"]["accuracy"] == 1.0
    runs = client.get("/api/runs").json()
    assert {r["run_id"] for r in runs} == set(ids.values())
    res = client.get(f"/api/runs/{ids['blind']}/results", params={"correct": "false", "limit": 100}).json()
    assert res["total"] > 0 and all(not r["correct"] for r in res["results"])
    assert "item" in res["results"][0] and res["results"][0]["item"]["image_url"]
    tier = client.get(f"/api/runs/{ids['blind']}/results", params={"tier": "abstain"}).json()
    assert tier["total"] == 4
    f = client.get(f"/api/runs/{ids['blind']}/failures").json()
    assert f["total"] == res["total"] and f["failures"][0]["image_url"] and "expected" in f["failures"][0]
    assert client.get(f"/api/runs/{ids['oracle']}/failures").json()["total"] == 0
    cmp = client.get("/api/compare", params={"runs": f"{ids['oracle']},{ids['blind']}"}).json()
    assert len(cmp["runs"]) == 2 and cmp["paired"]["n"] == 28
    assert cmp["paired"]["only_b"] == 0
    assert client.get(f"/api/runs/{ids['oracle']}/results", params={"correct": "maybe"}).status_code == 400


def test_run_limit(client):
    rid = client.post("/api/runs", json={"dataset_id": DS, "model": "oracle", "limit": 10}).json()["run_id"]
    r = _wait(client, rid)
    assert r["progress"]["total"] == 10 and r["metrics"]["n"] == 10
    assert set(r["metrics"]["by_tier"]) == {"extract", "lookup", "compute", "verify", "abstain"}


def test_unconfigured_live_model(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = client.post("/api/runs", json={"dataset_id": DS, "model": "anthropic"})
    assert r.status_code == 400 and "not configured" in r.text


def test_determinism_endpoint_without_or_with_factory(client):
    import importlib.util
    r = client.post(f"/api/datasets/{DS}/determinism")
    if importlib.util.find_spec("invoicelens.factory") is None:
        assert r.status_code == 503
    else:
        assert r.status_code in (200, 503)
