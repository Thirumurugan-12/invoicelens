"""GST domain rules: GSTIN checksum, state codes, HSN catalogue, slab regimes,
Indian number formatting. Pure functions, no randomness.

Money is always integer paise (1 rupee = 100 paise) to avoid float error.
Rates are illustrative for synthetic data; they are not tax advice.
"""
from __future__ import annotations

GSTIN_CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

# (code, name, hindi name)
STATES = [
    ("07", "Delhi", "दिल्ली"),
    ("09", "Uttar Pradesh", "उत्तर प्रदेश"),
    ("06", "Haryana", "हरियाणा"),
    ("08", "Rajasthan", "राजस्थान"),
    ("24", "Gujarat", "गुजरात"),
    ("27", "Maharashtra", "महाराष्ट्र"),
    ("29", "Karnataka", "कर्नाटक"),
    ("33", "Tamil Nadu", "तमिलनाडु"),
    ("32", "Kerala", "केरल"),
    ("36", "Telangana", "तेलंगाना"),
    ("19", "West Bengal", "पश्चिम बंगाल"),
    ("23", "Madhya Pradesh", "मध्य प्रदेश"),
]
STATE_BY_CODE = {c: (n, h) for c, n, h in STATES}

# Slab regimes. "gst2" = slabs after the Sept-2025 rationalisation (5/18/40),
# "legacy" = 5/12/18/28. Each HSN maps to a rate per regime.
REGIMES = ("gst2", "legacy")

# hsn, description, unit, (min_rate_rupees, max_rate_rupees), {regime: rate%}
HSN_CATALOGUE = [
    ("0402", "Milk Powder 1kg", "PCS", (350, 600), {"gst2": 5, "legacy": 5}),
    ("1006", "Basmati Rice 5kg", "BAG", (450, 900), {"gst2": 5, "legacy": 5}),
    ("0902", "Assam Tea 500g", "PCS", (180, 420), {"gst2": 5, "legacy": 5}),
    ("1905", "Biscuits Carton", "BOX", (240, 600), {"gst2": 5, "legacy": 18}),
    ("3004", "Paracetamol 500mg Strip", "STRIP", (20, 60), {"gst2": 5, "legacy": 12}),
    ("4820", "Ruled Notebook A4", "PCS", (40, 160), {"gst2": 5, "legacy": 12}),
    ("6109", "Cotton T-Shirt", "PCS", (250, 900), {"gst2": 5, "legacy": 5}),
    ("3401", "Bath Soap 4-pack", "PCK", (120, 260), {"gst2": 5, "legacy": 18}),
    ("8471", "Laptop 14in", "PCS", (32000, 78000), {"gst2": 18, "legacy": 18}),
    ("8517", "Smartphone 128GB", "PCS", (9000, 42000), {"gst2": 18, "legacy": 18}),
    ("9403", "Office Chair", "PCS", (3500, 14000), {"gst2": 18, "legacy": 18}),
    ("8415", "Split AC 1.5T", "PCS", (28000, 52000), {"gst2": 18, "legacy": 28}),
    ("8528", "LED TV 43in", "PCS", (18000, 39000), {"gst2": 18, "legacy": 28}),
    ("6403", "Leather Shoes", "PAIR", (1200, 4500), {"gst2": 18, "legacy": 18}),
    ("9983", "IT Consulting (hrs)", "HRS", (1500, 4500), {"gst2": 18, "legacy": 18}),
    ("2202", "Aerated Drink 24x300ml", "CASE", (480, 900), {"gst2": 40, "legacy": 28}),
]

SELLER_NAMES = [
    "Shree Ganesh Traders", "Kaveri Electronics Pvt Ltd", "Annapurna Wholesale",
    "Sahyadri Office Supplies", "Ganga Pharma Distributors", "Navrang Textiles",
    "Deccan Digital Solutions LLP", "Lakshmi General Stores", "Himalaya Retail Mart",
    "Coromandel Agro Foods",
]
BUYER_NAMES = [
    "Arora & Sons", "Iyer Hospitality Pvt Ltd", "Patel Kirana Store",
    "Bose Engineering Works", "Reddy Clinics", "Mehta Logistics",
    "Nair Software Labs", "Khan Caterers", "Sharma Academy", "Das Constructions",
]
STREETS = ["MG Road", "Station Road", "Link Road", "Civil Lines", "Gandhi Nagar",
           "Industrial Area Phase II", "Anna Salai", "Park Street", "Brigade Road"]


def gstin_checksum(first14: str) -> str:
    """Official GSTIN check character (Luhn mod-36 variant)."""
    if len(first14) != 14:
        raise ValueError("need 14 chars")
    total = 0
    for i, ch in enumerate(first14.upper()):
        v = GSTIN_CHARSET.index(ch)
        p = v * (2 if i % 2 else 1)
        total += p // 36 + p % 36
    return GSTIN_CHARSET[(36 - total % 36) % 36]


def gstin_is_valid(gstin: str) -> bool:
    g = gstin.strip().upper()
    if len(g) != 15 or any(c not in GSTIN_CHARSET for c in g):
        return False
    if g[:2] not in STATE_BY_CODE and not g[:2].isdigit():
        return False
    pan = g[2:12]
    if not (pan[:5].isalpha() and pan[5:9].isdigit() and pan[9].isalpha()):
        return False
    if g[13] != "Z":
        return False
    return gstin_checksum(g[:14]) == g[14]


def make_gstin(rng, state_code: str, valid: bool = True) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    pan = ("".join(rng.choice(letters) for _ in range(3)) + rng.choice("PCHFT")
           + rng.choice(letters) + "".join(rng.choice("0123456789") for _ in range(4))
           + rng.choice(letters))
    body = f"{state_code}{pan}{rng.choice('123456789')}Z"
    chk = gstin_checksum(body)
    if not valid:
        chk = rng.choice([c for c in GSTIN_CHARSET if c != chk])
    return body + chk


# ---------- number formatting ----------

def _group_indian(int_str: str) -> str:
    if len(int_str) <= 3:
        return int_str
    head, tail = int_str[:-3], int_str[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def format_paise(paise: int, numfmt: str = "indian", symbol: bool = False) -> str:
    """numfmt: 'indian' -> 1,23,456.78 ; 'western' -> 123,456.78 ; 'plain' -> 123456.78"""
    neg = paise < 0
    paise = abs(paise)
    rupees, p = divmod(paise, 100)
    s = str(rupees)
    if numfmt == "indian":
        s = _group_indian(s)
    elif numfmt == "western":
        s = f"{rupees:,}"
    out = f"{s}.{p:02d}"
    if symbol:
        out = "₹" + out
    return ("-" if neg else "") + out


def round_half_up_div(num: int, den: int) -> int:
    """Integer division rounding half away from zero (num, den >= 0)."""
    q, r = divmod(num, den)
    return q + (1 if 2 * r >= den else 0)
