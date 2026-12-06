"""Model adapters. Common interface: `adapter.answer(item, image_path) -> raw str`.

Kinds
- baseline:  `oracle` (reads ground truth - must score 100%, validates the scorer),
             `blind` (never sees the image; answers the per-template majority answer).
- simulated: `mock` - deterministic noisy simulator for UI demos. NOT a real model.
- live:      `muse` (Meta Muse Spark, OpenAI-compatible), `anthropic`, `openai`, `gemini`.

API keys are read only from environment variables, are never logged, and never
appear in URLs (headers only). `configured` simply means the key env var is set.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import threading
import subprocess
import shutil
import random
import time
from collections import Counter, defaultdict

import requests

from . import scoring

log = logging.getLogger("invoicelens.models")

SYSTEM_PROMPT = (
    "You are reading an image of an Indian GST tax invoice. Answer the user's question "
    "using only what is visible in the image. Reply with ONLY the answer value - no "
    "explanation, no units, no currency symbol unless part of the value. For yes/no "
    "questions reply Yes or No. For amounts reply the number as printed. If the "
    "information is not visible, not legible, or cannot be determined from the image, "
    "reply exactly CANNOT_DETERMINE."
)
TIMEOUT_S = float(os.environ.get("MODEL_TIMEOUT_S", "120"))
MAX_ATTEMPTS = 5
MAX_TOKENS = 256



def _post_with_deadline(http, url, headers, body, deadline_s):
    """POST with a hard wall-clock deadline for the whole exchange.

    requests' `timeout` only bounds each socket read, so a server that keeps trickling
    bytes (e.g. keep-alive whitespace while a reasoning model thinks) can hold a call open
    forever. We stream the body and abort once the deadline passes."""
    start = time.monotonic()
    try:
        resp = http.post(url, headers=headers, json=body, timeout=(10, min(30.0, deadline_s)), stream=True)
    except TypeError:  # test doubles / clients without streaming support
        return http.post(url, headers=headers, json=body, timeout=deadline_s)
    if not hasattr(resp, "iter_content"):
        return resp
    chunks = []
    try:
        for chunk in resp.iter_content(chunk_size=8192):
            chunks.append(chunk)
            if time.monotonic() - start > deadline_s:
                raise requests.Timeout(f"exceeded {deadline_s:.0f}s wall-clock deadline")
    finally:
        resp.close()
    resp._content = b"".join(chunks)
    resp._content_consumed = True
    return resp

class ModelError(RuntimeError):
    pass


def format_answer(item: dict) -> str:
    """How a perfect reader would write the ground-truth answer."""
    a = item.get("answer") or {}
    t = a.get("type")
    if t == "unanswerable":
        return scoring.ABSTAIN_TOKEN
    if t == "bool":
        return "Yes" if a.get("value") else "No"
    if t == "number":
        if a.get("display"):
            return str(a["display"])
        return f"{float(a['value']):.2f}"
    return str(a.get("value", ""))


# --------------------------------------------------------------------------- base

class Adapter:
    id = "base"
    label = "base"
    kind = "baseline"
    env_key: tuple[str, ...] = ()
    concurrency = 1

    def configured(self) -> bool:
        return True

    def info(self) -> dict:
        d = {"id": self.id, "label": self.label, "kind": self.kind, "configured": self.configured()}
        model = getattr(self, "model_name", None)
        if model:
            d["model"] = model() if callable(model) else model
        if self.kind == "simulated":
            d["note"] = "simulated - for UI demo, not a real model"
        if self.env_key:
            d["env"] = list(self.env_key)
        return d

    def prepare(self, items: list[dict]) -> None:
        """Hook: called once with the full item list before a run."""

    def answer(self, item: dict, image_path: str) -> str:
        raise NotImplementedError


class OracleAdapter(Adapter):
    id, label, kind = "oracle", "Oracle (ground truth)", "baseline"

    def answer(self, item, image_path):
        return format_answer(item)


class BlindAdapter(Adapter):
    """No image. Majority canonical answer per template over the dataset; else a prior."""
    id, label, kind = "blind", "Blind baseline (no image)", "baseline"

    def __init__(self):
        self.majority: dict[str, str] = {}

    def prepare(self, items):
        votes: dict[str, Counter] = defaultdict(Counter)
        sample: dict[tuple, dict] = {}
        for it in items:
            key = repr(scoring.canonical_answer(it))
            votes[it.get("template_id")][key] += 1
            sample.setdefault((it.get("template_id"), key), it)
        self.majority = {}
        for tid, c in votes.items():
            # deterministic tie-break: highest count, then lexicographic key
            key = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self.majority[tid] = format_answer(sample[(tid, key)])

    def answer(self, item, image_path):
        tid = item.get("template_id")
        if tid in self.majority:
            return self.majority[tid]
        t = (item.get("answer") or {}).get("type")
        return {"bool": "Yes", "number": "0", "unanswerable": scoring.ABSTAIN_TOKEN}.get(t, "")


class MockAdapter(Adapter):
    """Deterministic simulated VLM (seeded by item_id). For UI demos only."""
    id, label, kind = "mock", "Mock VLM (simulated - not a real model)", "simulated"
    TIER_P = {"extract": 0.93, "lookup": 0.85, "compute": 0.62, "verify": 0.66, "abstain": 0.45}
    DAMAGE_F = {"clean": 1.0, "light": 0.96, "medium": 0.86, "heavy": 0.62}
    LAYOUT_F = {"classic": 1.0, "modern": 0.97, "thermal": 0.88}
    LANG_F = {"en": 1.0, "bi": 0.94}

    def p_correct(self, item):
        v = item.get("variant") or {}
        p = self.TIER_P.get(item.get("tier"), 0.7)
        p *= self.DAMAGE_F.get(v.get("damage"), 0.9)
        p *= self.LAYOUT_F.get(v.get("layout"), 0.95)
        p *= self.LANG_F.get(v.get("lang"), 1.0)
        if v.get("numfmt") == "western" and (item.get("answer") or {}).get("type") == "number":
            p *= 0.97
        n_items = (item.get("difficulty") or {}).get("n_items") or 4
        if item.get("tier") == "compute":
            p *= max(0.6, 1.0 - 0.04 * max(0, n_items - 3))
        return max(0.02, min(0.995, p))

    def answer(self, item, image_path):
        seed = int(hashlib.sha256(f"mock:{item['item_id']}".encode()).hexdigest()[:12], 16)
        rng = random.Random(seed)
        if rng.random() < self.p_correct(item):
            return format_answer(item)
        a = item.get("answer") or {}
        t = a.get("type")
        dmg = (item.get("variant") or {}).get("damage")
        if t != "unanswerable" and dmg in ("medium", "heavy") and rng.random() < 0.3:
            return scoring.ABSTAIN_TOKEN
        if t == "bool":
            return "No" if a.get("value") else "Yes"
        if t == "number":
            v = float(a["value"])
            if v.is_integer() and v < 50:
                return str(int(v) + rng.choice([-1, 1, 2]))
            choice = rng.random()
            if choice < 0.4:  # digit transposition-ish
                s = f"{v:.2f}"
                digits = [i for i, ch in enumerate(s) if ch.isdigit()]
                if len(digits) >= 2:
                    i = rng.choice(digits[:-1])
                    j = digits[digits.index(i) + 1]
                    lst = list(s)
                    lst[i], lst[j] = lst[j], lst[i]
                    if "".join(lst) != s:
                        return "".join(lst)
            if choice < 0.7:
                return f"{v * rng.choice([0.82, 0.9, 1.09, 1.18]):.2f}"  # picked a neighbouring field
            return f"{round(v):.0f}" if abs(v - round(v)) > 0.01 else f"{v + rng.choice([-100, 100, 9]):.2f}"
        if t == "unanswerable":
            return rng.choice(["MH12AB4521", "29-07-2026", "EWB 1812 3344 5566", "N.A. Logistics"])
        s = str(a.get("value", ""))
        if len(s) >= 2:
            i = rng.randrange(len(s))
            ch = s[i]
            repl = {"0": "8", "8": "3", "1": "7", "5": "6", "O": "0", "S": "5", "B": "8", "I": "1"}
            lst = list(s)
            lst[i] = repl.get(ch, "X" if ch.isalpha() else "9")
            return "".join(lst)
        return s + "?"


# --------------------------------------------------------------------------- live

def _image_b64(image_path: str) -> tuple[str, str]:
    ext = os.path.splitext(image_path)[1].lower()
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "image/png")
    with open(image_path, "rb") as f:
        return mime, base64.b64encode(f.read()).decode("ascii")


def _short(text: str, n: int = 300) -> str:
    text = (text or "").replace("\n", " ")
    return text[:n]


class LiveAdapter(Adapter):
    kind = "live"
    concurrency = 4
    default_model = ""
    model_env = ""

    def _key(self) -> str | None:
        for k in self.env_key:
            v = os.environ.get(k)
            if v:
                return v.strip()
        return None

    def configured(self) -> bool:
        return bool(self._key())

    def model_name(self) -> str:
        return os.environ.get(self.model_env) or self.default_model

    def _post(self, url, headers, body, session=None) -> requests.Response:
        """POST with retries on 429/5xx/network errors. Returns the final response."""
        last_exc = None
        for attempt in range(MAX_ATTEMPTS):
            try:
                resp = _post_with_deadline(session or requests, url, headers, body, TIMEOUT_S)
            except (requests.ConnectionError, requests.Timeout) as e:
                last_exc = e
                resp = None
            if resp is not None and resp.status_code < 400:
                return resp
            if resp is not None and resp.status_code not in (408, 409, 429) and resp.status_code < 500:
                return resp  # non-retryable client error: caller decides
            if attempt == MAX_ATTEMPTS - 1:
                break
            delay = min(30.0, 1.5 * (2 ** attempt)) + random.random()
            if resp is not None and resp.headers.get("retry-after"):
                try:
                    delay = max(delay, min(60.0, float(resp.headers["retry-after"])))
                except ValueError:
                    pass
            time.sleep(delay)
        if resp is not None:
            return resp
        raise ModelError(f"{self.id}: network error after {MAX_ATTEMPTS} attempts: {type(last_exc).__name__}")

    def _check(self, resp: requests.Response) -> dict:
        if resp.status_code >= 400:
            raise ModelError(f"{self.id}: HTTP {resp.status_code}: {_short(resp.text)}")
        try:
            return resp.json()
        except ValueError:
            raise ModelError(f"{self.id}: non-JSON response")

    def answer(self, item, image_path):
        if not self.configured():
            raise ModelError(f"{self.id}: not configured (set {' or '.join(self.env_key)})")
        return self._call(item["question"], image_path).strip()

    def _call(self, question: str, image_path: str) -> str:
        raise NotImplementedError


class OpenAICompatAdapter(LiveAdapter):
    """Generic OpenAI-compatible /chat/completions adapter (OpenAI, Meta Muse, ...)."""
    base_url_env = ""
    default_base_url = "https://api.openai.com/v1"
    reasoning_env = ""
    max_tokens = MAX_TOKENS

    def base_url(self) -> str:
        return (os.environ.get(self.base_url_env) if self.base_url_env else None) or self.default_base_url

    def _call(self, question, image_path):
        mime, b64 = _image_b64(image_path)
        body = {
            "model": self.model_name(),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    {"type": "text", "text": question},
                ]},
            ],
            "temperature": 0,
            "max_tokens": self.max_tokens,
        }
        effort = os.environ.get(self.reasoning_env) if self.reasoning_env else None
        if effort:
            body["reasoning_effort"] = effort
            body.pop("max_tokens")  # reasoning models count thinking against the cap
        headers = {"Authorization": f"Bearer {self._key()}", "Content-Type": "application/json"}
        url = self.base_url().rstrip("/") + "/chat/completions"
        resp = self._post(url, headers, body)
        if resp.status_code == 400:
            txt = resp.text.lower()
            changed = False
            if "temperature" in txt:      # some models reject temperature != default
                body.pop("temperature", None)
                changed = True
            if "max_tokens" in txt and "max_tokens" in body:
                body["max_completion_tokens"] = body.pop("max_tokens")
                changed = True
            if changed:
                resp = self._post(url, headers, body)
        data = self._check(resp)
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelError(f"{self.id}: unexpected response shape")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if not content and choice.get("finish_reason") == "length":
            # reasoning models spend the token budget thinking; an empty, truncated reply is a
            # harness error, not a model answer, so it must not be scored as a wrong answer
            raise ModelError(f"{self.id}: output truncated at max_tokens={body.get('max_tokens')} "
                             "before any answer (reasoning budget exhausted)")
        return content or ""


class MuseAdapter(OpenAICompatAdapter):
    id, label = "muse", "Meta Muse Spark"
    env_key = ("MODEL_API_KEY", "META_MODEL_API_KEY", "MUSE_API_KEY")
    model_env, default_model = "MUSE_MODEL", "muse-spark-1.1"
    base_url_env, default_base_url = "MUSE_BASE_URL", "https://api.meta.ai/v1"
    reasoning_env = "MUSE_REASONING_EFFORT"
    # Muse Spark is a reasoning model: thinking tokens count against max_tokens.
    max_tokens = int(os.environ.get("MUSE_MAX_TOKENS", "4096"))


class OpenAIAdapter(OpenAICompatAdapter):
    id, label = "openai", "OpenAI"
    env_key = ("OPENAI_API_KEY",)
    model_env, default_model = "OPENAI_MODEL", "gpt-4o-mini"
    base_url_env, default_base_url = "OPENAI_BASE_URL", "https://api.openai.com/v1"


class AnthropicAdapter(LiveAdapter):
    id, label = "anthropic", "Anthropic Claude"
    env_key = ("ANTHROPIC_API_KEY",)
    model_env, default_model = "ANTHROPIC_MODEL", "claude-sonnet-5-5"
    url = "https://api.anthropic.com/v1/messages"

    def _call(self, question, image_path):
        mime, b64 = _image_b64(image_path)
        body = {
            "model": self.model_name(),
            "max_tokens": MAX_TOKENS,
            "temperature": 0,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
                {"type": "text", "text": question},
            ]}],
        }
        headers = {"x-api-key": self._key(), "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        resp = self._post(self.url, headers, body)
        if resp.status_code == 400 and "temperature" in resp.text.lower():
            body.pop("temperature")
            resp = self._post(self.url, headers, body)
        data = self._check(resp)
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class _VertexToken:
    """OAuth access token for Vertex AI. Prefers Application Default Credentials via
    google-auth (works in Docker with a mounted ADC file); falls back to the local
    gcloud CLI (`gcloud auth print-access-token`). Tokens are cached and refreshed."""
    _lock = threading.Lock()
    _token: str | None = None
    _expires: float = 0.0

    @classmethod
    def available(cls) -> bool:
        try:
            import google.auth  # noqa: F401
            from google.auth import default
            default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            return True
        except Exception:
            pass
        return shutil.which("gcloud") is not None

    @classmethod
    def get(cls) -> str:
        with cls._lock:
            if cls._token and time.time() < cls._expires - 120:
                return cls._token
            try:
                from google.auth import default
                from google.auth.transport.requests import Request
                creds, _ = default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
                creds.refresh(Request())
                cls._token = creds.token
                exp = getattr(creds, "expiry", None)
                cls._expires = exp.timestamp() if exp else time.time() + 3000
                return cls._token
            except Exception:
                pass
            if shutil.which("gcloud"):
                out = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True,
                                     text=True, timeout=30)
                if out.returncode == 0 and out.stdout.strip():
                    cls._token = out.stdout.strip()
                    cls._expires = time.time() + 3000
                    return cls._token
            raise ModelError("gemini (Vertex): no Google credentials — run "
                             "`gcloud auth application-default login` or `gcloud auth login`")


class GeminiAdapter(LiveAdapter):
    """Gemini via Vertex AI (GOOGLE_CLOUD_PROJECT set; auth from gcloud/ADC) or via the
    Gemini API with GEMINI_API_KEY."""
    id, label = "gemini", "Google Gemini"
    env_key = ("GEMINI_API_KEY",)
    model_env, default_model = "GEMINI_MODEL", "gemini-3-flash-preview"

    @staticmethod
    def _project() -> str | None:
        return os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("VERTEX_PROJECT")

    def vertex(self) -> bool:
        return bool(self._project()) and not self._key()

    def configured(self) -> bool:
        if self._key():
            return True
        return bool(self._project()) and _VertexToken.available()

    def _call(self, question, image_path):
        mime, b64 = _image_b64(image_path)
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": mime, "data": b64}},
                {"text": question},
            ]}],
            "generationConfig": {"temperature": 0},
        }
        if self.vertex():
            project = self._project()
            loc = os.environ.get("GOOGLE_CLOUD_LOCATION", "global")
            host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
            url = (f"https://{host}/v1/projects/{project}/locations/{loc}"
                   f"/publishers/google/models/{self.model_name()}:generateContent")
            headers = {"Authorization": f"Bearer {_VertexToken.get()}",
                       "x-goog-user-project": project, "Content-Type": "application/json"}
            body["contents"][0]["parts"][0] = {"inlineData": {"mimeType": mime, "data": b64}}
        else:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name()}:generateContent"
            headers = {"x-goog-api-key": self._key(), "Content-Type": "application/json"}
        data = self._check(self._post(url, headers, body))
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            reason = (data.get("promptFeedback") or {}).get("blockReason") or \
                     ((data.get("candidates") or [{}])[0].get("finishReason"))
            raise ModelError(f"gemini: no content (reason={reason})")
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))


# Order matters: shown in this order in the UI. Muse is the primary live model.
_REGISTRY = [OracleAdapter, BlindAdapter, MockAdapter,
             MuseAdapter, AnthropicAdapter, OpenAIAdapter, GeminiAdapter]
_BY_ID = {cls.id: cls for cls in _REGISTRY}


def list_models() -> list[dict]:
    return [cls().info() for cls in _REGISTRY]


def get_adapter(model_id: str, items: list[dict] | None = None) -> Adapter:
    cls = _BY_ID.get(model_id)
    if cls is None:
        raise KeyError(f"unknown model {model_id!r}; choose from {sorted(_BY_ID)}")
    a = cls()
    if items is not None:
        a.prepare(items)
    return a


def model_ids() -> list[str]:
    return list(_BY_ID)
