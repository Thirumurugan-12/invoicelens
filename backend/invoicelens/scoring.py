"""Answer parsing, normalisation and scoring.

`score(item, raw) -> {"parsed", "abstained", "correct"}`

Ground truth comes from the item (`item["answer"]`), never from pixels. The
parser is deliberately forgiving about *format* (currency prefixes, Indian vs
western digit grouping, date styles, yes/no wording, Hindi) but strict about
*value* (numbers within 0.01, or within ``answer.tolerance`` when the item asks
for a value read off an unlabelled chart axis; GSTIN exact; trend words up/down/flat
with synonyms such as increasing/rising -> up).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

NUMBER_TOL = 0.01          # rupees
ROUNDING_TOL = 1.0         # only when answer["rounding_allowed"] is true

ABSTAIN_TOKEN = "CANNOT_DETERMINE"
_ABSTAIN_PATTERNS = [
    r"cannot[\s_-]*determine", r"can'?t[\s_-]*determine", r"can ?not be determined",
    r"cannot be determined", r"not determinable", r"undeterminable",
    r"not visible", r"isn'?t visible", r"not legible", r"illegible", r"unreadable",
    r"not readable", r"not present", r"not shown", r"not available", r"not provided",
    r"not mentioned", r"not specified", r"not found", r"no such", r"unable to",
    r"cannot be read", r"cannot read", r"can'?t read", r"cannot see", r"can'?t see",
    r"obscured", r"occluded", r"^\s*n/?a\s*$", r"^\s*unknown\s*$", r"^\s*none\s*$",
    r"निर्धारित नहीं", r"दिखाई नहीं",
]
_ABSTAIN_RE = re.compile("|".join(_ABSTAIN_PATTERNS), re.IGNORECASE)

_GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b")
_GSTIN_LOOSE_RE = re.compile(r"[0-9A-Z]{15}")

_TRUE_WORDS = {"yes", "true", "valid", "correct", "matches", "match", "consistent",
               "agree", "agrees", "हाँ", "हां", "हा", "सही", "जी"}
_FALSE_WORDS = {"no", "false", "invalid", "incorrect", "mismatch", "inconsistent",
                "wrong", "nope", "नहीं", "नही", "गलत", "not"}

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


# ---------------------------------------------------------------- helpers

def _clean(raw: str) -> str:
    s = unicodedata.normalize("NFKC", str(raw))
    s = s.replace("​", "").strip()
    # strip markdown emphasis / code fences / surrounding quotes
    s = re.sub(r"^```\w*|```$", "", s).strip()
    s = s.strip("*`\"' \t\n")
    # strip an "Answer:" style lead-in
    s = re.sub(r"^(final\s+)?answer\s*[:\-]\s*", "", s, flags=re.IGNORECASE)
    return s.strip()


def is_abstention(raw: str | None) -> bool:
    if raw is None:
        return False
    s = _clean(raw)
    if not s:
        return False
    if ABSTAIN_TOKEN.lower() in s.lower().replace(" ", "_"):
        return True
    return bool(_ABSTAIN_RE.search(s))


# ---------------------------------------------------------------- numbers

_CURRENCY_RE = re.compile(r"(₹|\bRs\.?|\bINR\b|\brupees?\b|\bpaise\b|/-)", re.IGNORECASE)
_NUM_RE = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?|(?<![\w\d])-?\.\d+")


def parse_number(raw: str | None) -> float | None:
    """Parse a money/quantity value. Handles ₹ / Rs. / INR prefixes, Indian
    (1,23,456.78) and western (123,456.78) grouping, trailing '/-', 'rupees'."""
    if raw is None:
        return None
    s = _clean(raw)
    if not s:
        return None
    s = _CURRENCY_RE.sub(" ", s)
    # remove thin spaces used as group separators: "1 23 456.00" is too risky; keep simple
    matches = _NUM_RE.findall(s)
    if not matches:
        return None
    # If the model wrote a derivation ("a + b = c"), the value after the last '=' wins.
    if "=" in s:
        tail = s.rsplit("=", 1)[1]
        tm = _NUM_RE.findall(tail)
        if tm:
            matches = tm
    tok = matches[0].replace(",", "")
    try:
        v = float(tok)
    except ValueError:
        return None
    return round(v, 2)


# ---------------------------------------------------------------- booleans

def parse_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    s = _clean(raw).lower()
    if not s:
        return None
    toks = re.findall(r"[\wऀ-ॿ']+", s)
    if len(toks) == 1 and toks[0] in ("y", "n"):
        return toks[0] == "y"
    for i, t in enumerate(toks):
        t = t.replace("'", "")
        if t in ("doesnt", "dont", "isnt", "cannot"):
            return False
        if t == "not":
            # "not valid" / "not correct" -> False ; a bare 'not' early also -> False
            return False
        if t in _TRUE_WORDS:
            return True
        if t in _FALSE_WORDS:
            return False
    return None


# ---------------------------------------------------------------- dates

def parse_date(raw: str | None) -> date | None:
    if raw is None:
        return None
    s = _clean(raw)
    m = re.search(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", s)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.search(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b", s)
        if m:  # Indian convention: DD/MM/YYYY
            return date(int(m[3]), int(m[2]), int(m[1]))
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/]+([A-Za-z]{3,9})\.?,?[\s\-/]+(\d{4})\b", s)
        if m and m[2][:3].lower() in _MONTHS:
            return date(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1]))
        m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", s)
        if m and m[1][:3].lower() in _MONTHS:
            return date(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]))
    except ValueError:
        return None
    return None


# ---------------------------------------------------------------- text

def norm_text(raw: str | None) -> str:
    """Case/whitespace/punctuation-insensitive key."""
    if raw is None:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).casefold()
    return "".join(ch for ch in s if ch.isalnum())


def looks_like_gstin(v: str) -> bool:
    return bool(_GSTIN_RE.fullmatch(str(v).strip().upper()))


def parse_gstin(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = _clean(raw).upper()
    m = _GSTIN_RE.search(s)
    if m:
        return m.group(0)
    compact = re.sub(r"[\s\-]", "", s)
    m = _GSTIN_RE.search(compact) or _GSTIN_LOOSE_RE.search(compact)
    return m.group(0) if m else None


def _text_candidates(raw: str) -> list[str]:
    s = _clean(raw)
    cands = [s]
    first = s.splitlines()[0] if s else s
    cands.append(first)
    if ":" in s:
        cands.append(s.split(":", 1)[1])
    cands.append(re.sub(r"\.$", "", s))
    return cands


# ---------------------------------------------------------------- trends

TREND_VALUES = ("up", "down", "flat")
_TREND_SYNONYMS = {
    "up": ["up", "increase", "increased", "increasing", "increases", "rise", "rising", "rose", "risen", "rises",
           "grew", "grow", "growing", "growth", "upward", "upwards", "higher", "climbed", "climbing", "gained"],
    "down": ["down", "decrease", "decreased", "decreasing", "decreases", "fall", "falling", "fell", "fallen",
             "falls", "decline", "declined", "declining", "drop", "dropped", "dropping", "downward", "downwards",
             "lower", "reduced", "shrank"],
    "flat": ["flat", "stable", "unchanged", "same", "steady", "constant", "level", "stagnant", "stayed",
             "nochange", "sideways"],
}
_TREND_OF = {w: k for k, ws in _TREND_SYNONYMS.items() for w in ws}


def is_trend_answer(a: dict) -> bool:
    return a.get("type") == "text" and str(a.get("value", "")).strip().lower() in TREND_VALUES


def parse_trend(raw: str | None) -> str | None:
    """First trend word in the answer ("increasing" -> up, "stayed flat" -> flat)."""
    if raw is None:
        return None
    s = _clean(raw).lower().replace("no change", "nochange")
    for tok in re.findall(r"[a-z]+", s):
        if tok in _TREND_OF:
            return _TREND_OF[tok]
    return None


# ---------------------------------------------------------------- scoring

def answer_type(item: dict) -> str:
    return (item.get("answer") or {}).get("type", "text")


def parse(item: dict, raw: str | None):
    """Parse raw output according to the item's answer type. Returns a
    JSON-serialisable canonical value (used for consistency comparisons)."""
    a = item.get("answer") or {}
    t = a.get("type")
    if raw is None:
        return None
    if t == "number":
        return parse_number(raw)
    if t == "bool":
        return parse_bool(raw)
    if t == "unanswerable":
        s = _clean(raw)
        return norm_text(s) or None
    # text
    expected = a.get("value")
    if is_trend_answer(a):
        return parse_trend(raw) or norm_text(_clean(raw)) or None
    if expected is not None and looks_like_gstin(expected):
        return parse_gstin(raw)
    if expected is not None and parse_date(str(expected)) is not None:
        d = parse_date(raw)
        return d.isoformat() if d else norm_text(raw) or None
    return norm_text(_clean(raw)) or None


def _text_correct(item: dict, raw: str) -> bool:
    a = item["answer"]
    expected = a.get("value")
    if expected is None:
        return False
    if is_trend_answer(a):
        return parse_trend(raw) == str(expected).strip().lower()
    if looks_like_gstin(expected):
        return parse_gstin(raw) == str(expected).strip().upper()
    exp_date = parse_date(str(expected))
    if exp_date is not None:
        return parse_date(raw) == exp_date
    targets = {norm_text(expected)}
    for alias in a.get("aliases") or []:
        targets.add(norm_text(alias))
    if a.get("display"):
        targets.add(norm_text(a["display"]))
    targets.discard("")
    return any(norm_text(c) in targets for c in _text_candidates(raw))


def score(item: dict, raw: str | None) -> dict:
    a = item.get("answer") or {}
    t = a.get("type")
    abstained = is_abstention(raw)
    if raw is None:
        return {"parsed": None, "abstained": False, "correct": False}
    if t == "unanswerable":
        return {"parsed": None if abstained else parse(item, raw),
                "abstained": abstained, "correct": abstained}
    if abstained:
        return {"parsed": None, "abstained": True, "correct": False}
    parsed = parse(item, raw)
    correct = False
    if t == "number":
        if parsed is not None and a.get("value") is not None:
            tol = ROUNDING_TOL if a.get("rounding_allowed") else NUMBER_TOL
            if a.get("tolerance") is not None:   # value read off an unlabelled chart axis
                tol = max(tol, float(a["tolerance"]))
            correct = abs(float(parsed) - float(a["value"])) <= tol + 1e-9
    elif t == "bool":
        correct = parsed is not None and parsed == bool(a.get("value"))
    else:
        correct = _text_correct(item, raw)
        if correct:
            # canonicalise so that all correct variants share one parsed value
            exp = a.get("value")
            if is_trend_answer(a):
                parsed = str(exp).strip().lower()
            elif looks_like_gstin(exp):
                parsed = str(exp).strip().upper()
            elif parse_date(str(exp)) is not None:
                parsed = parse_date(str(exp)).isoformat()
            else:
                parsed = norm_text(exp)
    return {"parsed": parsed, "abstained": False, "correct": bool(correct)}


def canonical_answer(item: dict):
    """The parsed value a perfect model would produce (used by metrics/oracle)."""
    a = item.get("answer") or {}
    t = a.get("type")
    v = a.get("value")
    if t == "number":
        return round(float(v), 2)
    if t == "bool":
        return bool(v)
    if t == "unanswerable":
        return None
    if is_trend_answer(a):
        return str(v).strip().lower()
    if looks_like_gstin(v):
        return str(v).strip().upper()
    d = parse_date(str(v))
    return d.isoformat() if d else norm_text(v)
