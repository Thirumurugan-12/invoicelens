"""Live adapters with mocked HTTP (no network)."""
import json

import pytest

from invoicelens import models


class Resp:
    def __init__(self, status, body, headers=None):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body) if not isinstance(body, str) else body
        self.headers = headers or {}

    def json(self):
        return self._body if not isinstance(self._body, str) else json.loads(self._body)


@pytest.fixture()
def img(tmp_path):
    from PIL import Image
    p = tmp_path / "x.png"
    Image.new("RGB", (8, 8), "white").save(p)
    return str(p)


@pytest.fixture(autouse=True)
def nosleep(monkeypatch):
    monkeypatch.setattr(models.time, "sleep", lambda s: None)


ITEM = {"item_id": "i", "question": "What is the total?", "answer": {"type": "number", "value": 1}}


def test_muse_request_shape_and_temperature_fallback(monkeypatch, img):
    monkeypatch.setenv("MODEL_API_KEY", "secret-key")
    monkeypatch.setenv("MUSE_REASONING_EFFORT", "low")
    monkeypatch.delenv("MUSE_BASE_URL", raising=False)
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, dict(json)))
        if "temperature" in json:
            return Resp(400, {"error": {"message": "Unsupported parameter: temperature"}})
        return Resp(200, {"choices": [{"message": {"content": " 1,234.00 "}}]})

    monkeypatch.setattr(models.requests, "post", post)
    a = models.get_adapter("muse")
    assert a.configured() and a.info()["label"] == "Meta Muse Spark"
    assert a.answer(ITEM, img) == "1,234.00"
    url, headers, body = calls[0]
    assert url == "https://api.meta.ai/v1/chat/completions"
    assert headers["Authorization"] == "Bearer secret-key"
    assert body["model"] == "muse-spark-1.1" and body["reasoning_effort"] == "low"
    parts = body["messages"][1]["content"]
    assert parts[0]["type"] == "image_url" and parts[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert parts[1] == {"type": "text", "text": ITEM["question"]}
    assert "CANNOT_DETERMINE" in body["messages"][0]["content"]
    assert len(calls) == 2 and "temperature" not in calls[1][2]


def test_muse_fallback_key_and_no_effort(monkeypatch, img):
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    monkeypatch.delenv("MUSE_REASONING_EFFORT", raising=False)
    monkeypatch.setenv("MUSE_API_KEY", "k2")
    monkeypatch.setenv("MUSE_BASE_URL", "https://example.test/v1/")
    seen = {}

    def post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, body=json, headers=headers)
        return Resp(200, {"choices": [{"message": {"content": "Yes"}}]})

    monkeypatch.setattr(models.requests, "post", post)
    assert models.get_adapter("muse").answer(ITEM, img) == "Yes"
    assert seen["url"] == "https://example.test/v1/chat/completions"
    assert "reasoning_effort" not in seen["body"] and seen["body"]["temperature"] == 0
    assert seen["headers"]["Authorization"] == "Bearer k2"


def test_retry_on_429_then_success(monkeypatch, img):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    seq = [Resp(429, {"error": "rate"}), Resp(503, "unavailable"),
           Resp(200, {"choices": [{"message": {"content": "42"}}]})]
    monkeypatch.setattr(models.requests, "post", lambda *a, **k: seq.pop(0))
    assert models.get_adapter("openai").answer(ITEM, img) == "42"


def test_error_does_not_leak_key(monkeypatch, img):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SECRET")
    monkeypatch.setattr(models.requests, "post", lambda *a, **k: Resp(401, {"error": "invalid x-api-key"}))
    with pytest.raises(models.ModelError) as ei:
        models.get_adapter("anthropic").answer(ITEM, img)
    assert "SECRET" not in str(ei.value) and "401" in str(ei.value)


def test_anthropic_and_gemini_shapes(monkeypatch, img):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    seen = []

    def post(url, headers=None, json=None, timeout=None):
        seen.append((url, headers, json))
        if "anthropic" in url:
            return Resp(200, {"content": [{"type": "text", "text": "No"}]})
        return Resp(200, {"candidates": [{"content": {"parts": [{"text": "CANNOT_DETERMINE"}]}}]})

    monkeypatch.setattr(models.requests, "post", post)
    assert models.get_adapter("anthropic").answer(ITEM, img) == "No"
    assert models.get_adapter("gemini").answer(ITEM, img) == "CANNOT_DETERMINE"
    a_url, a_h, a_b = seen[0]
    assert a_b["model"] == "claude-sonnet-5-5" and a_b["messages"][0]["content"][0]["type"] == "image"
    assert a_h["x-api-key"] == "a"
    g_url, g_h, g_b = seen[1]
    assert "gemini-3-flash-preview:generateContent" in g_url and "key=" not in g_url
    assert g_h["x-goog-api-key"] == "g" and g_b["generationConfig"]["temperature"] == 0


def test_unconfigured_raises(monkeypatch, img):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(models.ModelError):
        models.get_adapter("gemini").answer(ITEM, img)


def test_gemini_vertex_mode(monkeypatch, tmp_path):
    """With GOOGLE_CLOUD_PROJECT and no API key, Gemini goes through Vertex AI with an OAuth token."""
    from PIL import Image
    img = tmp_path / "x.png"
    Image.new("RGB", (8, 8), "white").save(img)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-proj")
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.setattr(models._VertexToken, "get", classmethod(lambda cls: "tok123"))
    monkeypatch.setattr(models._VertexToken, "available", classmethod(lambda cls: True))
    seen = {}

    class Resp:
        status_code = 200
        headers = {}
        text = ""
        def json(self):
            return {"candidates": [{"content": {"parts": [{"thought": True, "text": "hmm"}, {"text": "1905"}]}}]}

    def post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=headers, body=json)
        return Resp()

    monkeypatch.setattr(models.requests, "post", post)
    a = models.get_adapter("gemini")
    assert a.configured() and a.vertex()
    assert a.answer({"question": "HSN?", "answer": {"type": "text", "value": "1905"}}, str(img)) == "1905"
    assert seen["url"] == ("https://aiplatform.googleapis.com/v1/projects/demo-proj/locations/global"
                           "/publishers/google/models/gemini-3-flash-preview:generateContent")
    assert seen["headers"]["Authorization"] == "Bearer tok123"
    assert seen["headers"]["x-goog-user-project"] == "demo-proj"
    assert "inlineData" in seen["body"]["contents"][0]["parts"][0]
