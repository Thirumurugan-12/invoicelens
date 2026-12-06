"""GSTIN checker: structural validation with a per-check breakdown, plus an
optional, pluggable registry-existence lookup.

Format + checksum are verified offline. Whether a GSTIN is actually registered
(active / cancelled / suspended) can only be answered by a GST verification
API (a GSP or similar). Configure one with env vars:

    GSTIN_VERIFY_URL          URL template containing "{gstin}"
    GSTIN_VERIFY_KEY          optional; sent as "Authorization: Bearer <key>"
    GSTIN_VERIFY_STATUS_PATH  dot path to the status field in the JSON (default "status")

We never scrape services.gst.gov.in and never attempt to bypass its captcha.
"""
from __future__ import annotations

import logging
import os
import random
import re
from typing import Any, Optional

from .gst import GSTIN_CHARSET, gstin_checksum, make_gstin

log = logging.getLogger("invoicelens.gstin")

# Official GST state / UT codes (CBIC / GSTN list).
GST_STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman and Diu (merged into 26 from 2020)",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (old)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
    "99": "Centre Jurisdiction",
}

PAN_HOLDER_TYPES: dict[str, str] = {
    "P": "Individual",
    "C": "Company",
    "H": "Hindu Undivided Family (HUF)",
    "F": "Firm / LLP",
    "A": "Association of Persons (AOP)",
    "B": "Body of Individuals (BOI)",
    "G": "Government",
    "J": "Artificial juridical person",
    "L": "Local authority",
    "T": "Trust",
}

NOT_CONFIGURED_DETAIL = (
    "Format and checksum only. Registry lookup needs a GSP / GST verification API "
    "(set GSTIN_VERIFY_URL and GSTIN_VERIFY_KEY). The public portal services.gst.gov.in "
    "requires a captcha and is not automated."
)

_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_ENTITY_CHARS = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
EXISTENCE_STATUSES = ("not_checked", "active", "cancelled", "suspended", "not_found", "error")


def normalize(s: Any) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()


def _check(cid: str, label: str, passed: bool, detail: str) -> dict:
    return {"id": cid, "label": label, "passed": bool(passed), "detail": detail}


def check_format(s: Any) -> dict:
    """Offline structural checks. Never touches the network."""
    raw = "" if s is None else str(s)
    g = normalize(raw)
    n = len(g)
    checks: list[dict] = []

    checks.append(_check("length", "15 characters", n == 15,
                         f"{n} characters" + ("" if n == 15 else " (a GSTIN has exactly 15)")))

    bad = sorted({c for c in g if c not in GSTIN_CHARSET})
    checks.append(_check("charset", "A-Z, 0-9 only", n > 0 and not bad,
                         "empty input" if n == 0 else
                         ("only letters and digits" if not bad
                          else "invalid characters: " + " ".join(repr(c) for c in bad))))

    sc = g[:2]
    sname = GST_STATE_CODES.get(sc)
    checks.append(_check("state_code", "Valid state/UT code", sname is not None,
                         f"{sc} = {sname}" if sname else
                         f"'{sc}' is not a GST state/UT code (01-38, 97, 99)"))

    pan = g[2:12]
    pan_ok = bool(_PAN_RE.match(pan))
    if pan_ok:
        pan_detail = f"{pan} matches 5 letters + 4 digits + 1 letter"
    elif len(pan) < 10:
        pan_detail = f"PAN segment (chars 3-12) incomplete: '{pan}'"
    else:
        pan_detail = f"'{pan}' does not match AAAAA9999A (5 letters, 4 digits, 1 letter)"
    checks.append(_check("pan", "PAN structure (AAAAA9999A)", pan_ok, pan_detail))

    et = g[5] if n > 5 else ""
    et_label = PAN_HOLDER_TYPES.get(et)
    checks.append(_check("entity_type", "PAN holder type", et_label is not None,
                         f"4th PAN char '{et}' = {et_label}" if et_label else
                         f"4th PAN char '{et}' is not a known holder type "
                         f"({', '.join(PAN_HOLDER_TYPES)})"))

    rn = g[12] if n > 12 else ""
    rn_ok = rn != "" and rn in _ENTITY_CHARS
    checks.append(_check("entity_number", "Registration number 1-9/A-Z", rn_ok,
                         f"'{rn}' = registration #{_ENTITY_CHARS.index(rn) + 1} under this PAN in this state"
                         if rn_ok else
                         ("13th char missing" if not rn else f"13th char '{rn}' must be 1-9 or A-Z (not 0)")))

    z = g[13] if n > 13 else ""
    checks.append(_check("z", "14th char is Z", z == "Z",
                         "'Z' (default)" if z == "Z" else
                         ("14th char missing" if not z else f"14th char is '{z}', expected 'Z'")))

    expected: Optional[str] = None
    actual: Optional[str] = g[14] if n >= 15 else None
    if n >= 14 and all(c in GSTIN_CHARSET for c in g[:14]):
        expected = gstin_checksum(g[:14])
    ck_ok = n == 15 and expected is not None and expected == actual
    if expected is None:
        ck_detail = "cannot compute: first 14 characters missing or invalid"
    elif actual is None:
        ck_detail = f"check character missing; expected '{expected}'"
    elif ck_ok:
        ck_detail = f"expected '{expected}', got '{actual}'"
    else:
        ck_detail = f"expected '{expected}', got '{actual}' (typo or fabricated GSTIN)"
    checks.append(_check("checksum", "Check digit (mod-36)", ck_ok, ck_detail))

    return {
        "input": raw,
        "normalized": g,
        "valid": all(c["passed"] for c in checks),
        "checks": checks,
        "state": {"code": sc, "name": sname} if sname else None,
        "pan": pan if pan_ok else None,
        "entity_type": {"code": et, "label": et_label} if et_label else None,
        "registration_number": rn if rn_ok else None,
        "checksum": {"expected": expected, "actual": actual},
    }


# ---------------------------------------------------------------- existence

def _http_get(url: str, headers: dict, timeout: float):
    """Indirection so tests can mock the network. Returns (status_code, json|None)."""
    import httpx
    r = httpx.get(url, headers=headers, timeout=timeout, follow_redirects=True)
    try:
        body = r.json()
    except Exception:
        body = None
    return r.status_code, body


def _dig(obj: Any, path: str) -> Any:
    for part in [p for p in path.split(".") if p]:
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def _map_status(v: Any) -> Optional[str]:
    s = str(v).strip().lower()
    if not s:
        return None
    if "cancel" in s:
        return "cancelled"
    if "suspend" in s:
        return "suspended"
    if "not found" in s or "not_found" in s or "invalid" in s:
        return "not_found"
    if "inactive" in s:
        return "cancelled"
    if s == "act" or "active" in s:
        return "active"
    return None


def lookup_existence(gstin: str) -> dict:
    url_t = os.environ.get("GSTIN_VERIFY_URL", "").strip()
    if not url_t:
        return {"status": "not_checked", "provider": None, "detail": NOT_CONFIGURED_DETAIL}
    from urllib.parse import urlsplit
    provider = urlsplit(url_t.replace("{gstin}", "X")).netloc or "custom"
    if "services.gst.gov.in" in provider:
        return {"status": "error", "provider": provider,
                "detail": "Refusing to call the public GST portal; configure a GSP / verification API."}
    key = os.environ.get("GSTIN_VERIFY_KEY", "").strip()
    path = os.environ.get("GSTIN_VERIFY_STATUS_PATH", "").strip() or "status"
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = url_t.replace("{gstin}", gstin)
    try:
        code, body = _http_get(url, headers, 10.0)
    except Exception as e:  # network error, timeout, ...
        log.warning("GSTIN lookup failed (%s): %s", provider, type(e).__name__)
        return {"status": "error", "provider": provider,
                "detail": f"lookup failed: {type(e).__name__}"}
    if code == 404:
        return {"status": "not_found", "provider": provider,
                "detail": "provider returned 404: GSTIN not in registry"}
    if code >= 400:
        return {"status": "error", "provider": provider, "detail": f"provider returned HTTP {code}"}
    raw = _dig(body, path) if body is not None else None
    if raw is None:
        return {"status": "error", "provider": provider,
                "detail": f"no status field at '{path}' in provider response"}
    mapped = _map_status(raw)
    if mapped is None:
        return {"status": "error", "provider": provider,
                "detail": f"unrecognised status '{raw}' from provider", "raw_status": str(raw)}
    return {"status": mapped, "provider": provider,
            "detail": f"provider reports '{raw}'", "raw_status": str(raw)}


def check_gstin(s: Any, lookup: bool = True) -> dict:
    out = check_format(s)
    if not out["valid"]:
        out["existence"] = {"status": "not_checked", "provider": None,
                            "detail": "Skipped: registry lookup runs only when format and checksum are valid."}
    elif lookup:
        out["existence"] = lookup_existence(out["normalized"])
    else:
        out["existence"] = {"status": "not_checked", "provider": None, "detail": NOT_CONFIGURED_DETAIL}
    return out


# ---------------------------------------------------------------- examples

def make_examples(seed: int = 2026) -> list[dict]:
    """Generated (synthetic) samples: valid ones and one per failure type."""
    rng = random.Random(seed)
    v1 = make_gstin(rng, "27")
    v2 = make_gstin(rng, "29")
    bad_ck = make_gstin(rng, "07", valid=False)
    bad_state_body = "40" + make_gstin(rng, "33")[2:14]
    bad_state = bad_state_body + gstin_checksum(bad_state_body)
    b = make_gstin(rng, "24")
    bad_pan_body = b[:7] + "X" + b[8:14]          # letter where a PAN digit belongs
    bad_pan = bad_pan_body + gstin_checksum(bad_pan_body)
    m = make_gstin(rng, "36")
    no_z_body = m[:13] + "Y"
    no_z = no_z_body + gstin_checksum(no_z_body)
    short = make_gstin(rng, "19")[:14]
    return [
        {"gstin": v1, "expected_valid": True, "why": "Valid: Maharashtra (27), well-formed PAN, correct check digit"},
        {"gstin": v2, "expected_valid": True, "why": "Valid: Karnataka (29), well-formed PAN, correct check digit"},
        {"gstin": bad_ck, "expected_valid": False, "why": "Bad checksum: last character does not match the mod-36 check digit"},
        {"gstin": bad_state, "expected_valid": False, "why": "Bad state code: 40 is not a GST state/UT code"},
        {"gstin": bad_pan, "expected_valid": False, "why": "Bad PAN: a letter where the 4 PAN digits should be"},
        {"gstin": no_z, "expected_valid": False, "why": "Missing Z: 14th character must be 'Z'"},
        {"gstin": short, "expected_valid": False, "why": "Wrong length: 14 characters instead of 15"},
    ]
