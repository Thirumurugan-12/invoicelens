import pytest
from fastapi.testclient import TestClient

from invoicelens import api, gstin_check
from invoicelens.calc_independent import gstin_valid as independent_valid
from invoicelens.gstin_check import check_gstin

VALID = "27AAPFU0939F1ZV"


def _by_id(res):
    return {c["id"]: c for c in res["checks"]}


@pytest.fixture(autouse=True)
def _no_provider(monkeypatch):
    for k in ("GSTIN_VERIFY_URL", "GSTIN_VERIFY_KEY", "GSTIN_VERIFY_STATUS_PATH"):
        monkeypatch.delenv(k, raising=False)


def test_known_valid():
    r = check_gstin(VALID)
    assert r["valid"] is True
    assert all(c["passed"] for c in r["checks"])
    assert [c["id"] for c in r["checks"]] == [
        "length", "charset", "state_code", "pan", "entity_type", "entity_number", "z", "checksum"]
    assert r["state"] == {"code": "27", "name": "Maharashtra"}
    assert r["pan"] == "AAPFU0939F"
    assert r["entity_type"] == {"code": "F", "label": "Firm / LLP"}
    assert r["registration_number"] == "1"
    assert r["checksum"] == {"expected": "V", "actual": "V"}
    assert r["existence"]["status"] == "not_checked"
    assert r["existence"]["provider"] is None
    assert "GSTIN_VERIFY_URL" in r["existence"]["detail"]
    assert all(c["detail"] for c in r["checks"])


def test_lowercase_and_spaces():
    r = check_gstin("  27aapfu 0939f1zv ")
    assert r["valid"] and r["normalized"] == VALID
    assert r["input"] == "  27aapfu 0939f1zv "


def test_bad_checksum():
    r = check_gstin(VALID[:14] + "A")
    c = _by_id(r)
    assert not r["valid"] and not c["checksum"]["passed"]
    assert r["checksum"] == {"expected": "V", "actual": "A"}
    assert all(v["passed"] for k, v in c.items() if k != "checksum")


def test_bad_state_code():
    body = "40AAPFU0939F1Z"
    from invoicelens.gst import gstin_checksum
    r = check_gstin(body + gstin_checksum(body))
    c = _by_id(r)
    assert not r["valid"] and not c["state_code"]["passed"] and c["checksum"]["passed"]
    assert r["state"] is None


def test_all_official_state_codes():
    codes = [f"{i:02d}" for i in range(1, 39)] + ["97", "99"]
    assert set(codes) == set(gstin_check.GST_STATE_CODES)
    assert gstin_check.GST_STATE_CODES["38"] == "Ladakh"
    assert gstin_check.GST_STATE_CODES["37"] == "Andhra Pradesh"
    assert "Daman" in gstin_check.GST_STATE_CODES["26"]
    assert "00" not in gstin_check.GST_STATE_CODES


def test_bad_pan_and_entity_type():
    from invoicelens.gst import gstin_checksum
    body = "27AAPFU09X9F1Z"
    r = check_gstin(body + gstin_checksum(body))
    assert not _by_id(r)["pan"]["passed"] and r["pan"] is None
    body = "27AAPXU0939F1Z"  # X is not a PAN holder type
    r = check_gstin(body + gstin_checksum(body))
    c = _by_id(r)
    assert c["pan"]["passed"] and not c["entity_type"]["passed"] and not r["valid"]


def test_entity_number_zero():
    from invoicelens.gst import gstin_checksum
    body = "27AAPFU0939F0Z"
    r = check_gstin(body + gstin_checksum(body))
    assert not _by_id(r)["entity_number"]["passed"]


def test_missing_z():
    from invoicelens.gst import gstin_checksum
    body = "27AAPFU0939F1Y"
    r = check_gstin(body + gstin_checksum(body))
    c = _by_id(r)
    assert not r["valid"] and not c["z"]["passed"] and c["checksum"]["passed"]


def test_wrong_length_and_charset():
    r = check_gstin(VALID[:14])
    c = _by_id(r)
    assert not c["length"]["passed"] and not c["checksum"]["passed"]
    assert r["checksum"]["expected"] == "V" and r["checksum"]["actual"] is None
    r = check_gstin("27AAPFU0939F1Z@")
    assert not _by_id(r)["charset"]["passed"]
    r = check_gstin("")
    assert not r["valid"] and len(r["checks"]) == 8


def test_agrees_with_independent_checksum():
    for ex in gstin_check.make_examples():
        r = check_gstin(ex["gstin"])
        assert r["valid"] == ex["expected_valid"], ex
        assert _by_id(r)["checksum"]["passed"] == independent_valid(ex["gstin"]) or not r["valid"]


# ---------------------------------------------------------------- provider

@pytest.fixture()
def provider(monkeypatch):
    calls = []

    def setup(code=200, body=None, exc=None, path=None):
        monkeypatch.setenv("GSTIN_VERIFY_URL", "https://gsp.example.com/v1/gstin/{gstin}")
        monkeypatch.setenv("GSTIN_VERIFY_KEY", "sekret")
        if path:
            monkeypatch.setenv("GSTIN_VERIFY_STATUS_PATH", path)

        def fake(url, headers, timeout):
            calls.append((url, headers, timeout))
            if exc:
                raise exc
            return code, body
        monkeypatch.setattr(gstin_check, "_http_get", fake)
        return calls
    return setup


def test_provider_active(provider):
    calls = provider(body={"status": "Active"})
    r = check_gstin(VALID)
    assert r["existence"]["status"] == "active"
    assert r["existence"]["provider"] == "gsp.example.com"
    url, headers, timeout = calls[0]
    assert url.endswith("/" + VALID) and headers["Authorization"] == "Bearer sekret" and timeout == 10.0
    assert "sekret" not in str(r)


def test_provider_act_nested_path(provider):
    provider(body={"data": {"sts": "ACT"}}, path="data.sts")
    assert check_gstin(VALID)["existence"]["status"] == "active"


def test_provider_cancelled_and_suspended(provider):
    provider(body={"status": "Cancelled"})
    assert check_gstin(VALID)["existence"]["status"] == "cancelled"
    provider(body={"status": "SUSPENDED"})
    assert check_gstin(VALID)["existence"]["status"] == "suspended"
    provider(body={"status": "Inactive"})
    assert check_gstin(VALID)["existence"]["status"] == "cancelled"


def test_provider_404(provider):
    provider(code=404, body=None)
    assert check_gstin(VALID)["existence"]["status"] == "not_found"


def test_provider_errors(provider):
    provider(exc=TimeoutError("boom"))
    e = check_gstin(VALID)["existence"]
    assert e["status"] == "error" and "TimeoutError" in e["detail"]
    provider(code=500, body={"status": "Active"})
    assert check_gstin(VALID)["existence"]["status"] == "error"
    provider(body={"other": 1})
    assert check_gstin(VALID)["existence"]["status"] == "error"
    provider(body={"status": "weird"})
    assert check_gstin(VALID)["existence"]["status"] == "error"


def test_provider_skipped_when_invalid(provider):
    calls = provider(body={"status": "Active"})
    r = check_gstin(VALID[:14] + "A")
    assert r["existence"]["status"] == "not_checked" and calls == []


def test_not_configured_never_calls_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network called")
    monkeypatch.setattr(gstin_check, "_http_get", boom)
    e = check_gstin(VALID)["existence"]
    assert e == {"status": "not_checked", "provider": None, "detail": gstin_check.NOT_CONFIGURED_DETAIL}


# ---------------------------------------------------------------- API

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INVOICELENS_NO_BOOTSTRAP", "1")
    with TestClient(api.app) as c:
        yield c


def test_api_check(client):
    r = client.post("/api/gstin/check", json={"gstin": "27aapfu0939f1zv"})
    assert r.status_code == 200
    j = r.json()
    assert j["valid"] and j["normalized"] == VALID and j["existence"]["status"] == "not_checked"
    assert client.post("/api/gstin/check", json={}).status_code in (400, 422)


def test_api_batch(client):
    r = client.post("/api/gstin/batch", json={"gstins": [VALID, VALID[:14] + "A"]})
    assert r.status_code == 200
    assert [x["valid"] for x in r.json()] == [True, False]
    assert client.post("/api/gstin/batch", json={"gstins": [VALID] * 201}).status_code == 400
    assert client.post("/api/gstin/batch", json={"gstins": [VALID] * 200}).status_code == 200
    assert client.post("/api/gstin/batch", json={"gstins": "nope"}).status_code == 400


def test_api_examples(client):
    r = client.get("/api/gstin/examples")
    assert r.status_code == 200
    ex = r.json()
    assert len(ex) >= 6 and all(e["why"] for e in ex)
    assert sum(e["expected_valid"] for e in ex) >= 1
    assert r.json() == client.get("/api/gstin/examples").json()  # deterministic
