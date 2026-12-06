"""Pillow renderer for synthetic GST invoices.

    render_invoice(inv, layout, lang, numfmt) -> (PIL.Image RGB, boxes)

* layouts: ``classic`` (A4 tax invoice, bordered table), ``modern`` (coloured
  header band, zebra table, different column order), ``thermal`` (narrow
  monospace POS receipt).
* lang: ``en`` or ``bi`` (Hindi + English labels).
* numfmt: ``indian`` / ``western`` - all money goes through gst.format_paise.

The renderer prints ``printed_items`` / ``printed_totals`` /
``printed_intra_state`` (what the document claims), never the true arithmetic.

``boxes`` maps dotted field paths to pixel boxes (x0, y0, x1, y1) of the
rendered value text. Item paths use the **0-based index** into
``printed_items``: ``items.<idx>.<field>`` (``sl`` = idx + 1). Keys always
present in every layout: invoice_no, date, seller.name, seller.gstin,
seller.state_code, buyer.name, buyer.gstin, place_of_supply,
items.<i>.{description,hsn,qty,rate,gst_rate,taxable},
printed_totals.{taxable,total_tax,round_off,grand_total}. classic/modern also
have printed_totals.{cgst,sgst,igst} and per-line cgst/sgst/igst/total.

Fonts are resolved from a candidate list covering macOS and Debian
(fonts-noto-core / fonts-noto-mono / fonts-dejavu) with graceful fallback.
Pillow without libraqm cannot shape Devanagari, so Hindi labels are chosen to
avoid conjuncts and the pre-base vowel sign i is reordered manually.
"""
from __future__ import annotations

import os
import random
from datetime import date as _date
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont, features

from . import gst

# ------------------------------------------------------------------ fonts

_MAC = "/System/Library/Fonts"
_SUP = "/System/Library/Fonts/Supplemental"
_NOTO = "/usr/share/fonts/truetype/noto"
_DEJ = "/usr/share/fonts/truetype/dejavu"

FONT_CANDIDATES: dict[str, list[tuple[str, int]]] = {
    "sans": [(f"{_SUP}/Arial.ttf", 0), (f"{_MAC}/Helvetica.ttc", 0),
             (f"{_NOTO}/NotoSans-Regular.ttf", 0), (f"{_DEJ}/DejaVuSans.ttf", 0)],
    "sans_bold": [(f"{_SUP}/Arial Bold.ttf", 0), (f"{_MAC}/Helvetica.ttc", 1),
                  (f"{_NOTO}/NotoSans-Bold.ttf", 0), (f"{_DEJ}/DejaVuSans-Bold.ttf", 0)],
    "mono": [(f"{_SUP}/Courier New Bold.ttf", 0), (f"{_MAC}/Menlo.ttc", 0),
             (f"{_NOTO}/NotoSansMono-Regular.ttf", 0), (f"{_NOTO}/NotoMono-Regular.ttf", 0),
             (f"{_DEJ}/DejaVuSansMono.ttf", 0)],
    "mono_bold": [(f"{_SUP}/Courier New Bold.ttf", 0), (f"{_MAC}/Menlo.ttc", 1),
                  (f"{_NOTO}/NotoSansMono-Bold.ttf", 0), (f"{_DEJ}/DejaVuSansMono-Bold.ttf", 0)],
    "deva": [(f"{_MAC}/Kohinoor.ttc", 0), (f"{_NOTO}/NotoSansDevanagari-Regular.ttf", 0),
             (f"{_SUP}/Arial Unicode.ttf", 0), (f"{_SUP}/Devanagari Sangam MN.ttc", 0),
             ("/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf", 0)],
    "deva_bold": [(f"{_MAC}/Kohinoor.ttc", 3), (f"{_NOTO}/NotoSansDevanagari-Bold.ttf", 0),
                  (f"{_NOTO}/NotoSansDevanagari-Regular.ttf", 0), (f"{_SUP}/Arial Unicode.ttf", 0)],
}
_BOLD_DEVA = {"sans_bold": "deva_bold", "mono_bold": "deva_bold"}


@lru_cache(maxsize=None)
def _font_path(kind: str):
    for path, idx in FONT_CANDIDATES[kind]:
        if os.path.exists(path):
            return path, idx
    return None


@lru_cache(maxsize=512)
def font(kind: str, size: int):
    fp = _font_path(kind)
    if fp is None and kind != "sans":
        fp = _font_path("sans") or _font_path("deva")
    if fp is None:
        return ImageFont.load_default(size=size)
    return ImageFont.truetype(fp[0], size, index=fp[1])


@lru_cache(maxsize=4096)
def _has_glyph(kind: str, size: int, ch: str) -> bool:
    f = font(kind, size)
    try:
        a = f.getmask(ch)
        b = f.getmask("")
        return not (a.size == b.size and bytes(a) == bytes(b))
    except Exception:
        return False


_RAQM = features.check("raqm")


def _is_deva(ch: str) -> bool:
    return "ऀ" <= ch <= "ॿ"


def _shape_deva(s: str) -> str:
    """Poor man's shaping for Pillow's basic layout: move vowel sign I (U+093F)
    before the consonant it follows."""
    if _RAQM:
        return s
    out = list(s)
    for i in range(1, len(out)):
        if out[i] == "ि":
            out[i - 1], out[i] = out[i], out[i - 1]
    return "".join(out)


def _runs(s: str, kind: str, size: int):
    """Split text into (text, font_kind) runs; Devanagari and glyphs the primary
    font lacks (e.g. the rupee sign) go to the Devanagari-capable font."""
    deva_kind = _BOLD_DEVA.get(kind, "deva")
    runs: list[list] = []
    for ch in s:
        use = deva_kind if (_is_deva(ch) or (ch == "₹" and not _has_glyph(kind, size, ch))) else kind
        # combining marks/spaces stick to the current run
        if runs and (runs[-1][1] == use or (ch == " " and runs[-1][1] == deva_kind and False)):
            runs[-1][0] += ch
        else:
            runs.append([ch, use])
    return [(_shape_deva(t) if k.startswith("deva") else t, k) for t, k in runs]


# ------------------------------------------------------------------ labels

LABELS = {
    "tax_invoice": ("कर चालान", "TAX INVOICE"),
    "original": (None, "(Original for Recipient)"),
    "invoice_no": ("बीजक सं.", "Invoice No."),
    "date": ("दिनांक", "Dated"),
    "pos": ("माल पहुँचने की जगह", "Place of Supply"),
    "terms": (None, "Payment Terms"),
    "po": (None, "Buyer's Order No."),
    "vehicle": (None, "Vehicle No."),
    "reverse": (None, "Reverse Charge"),
    "seller": ("बेचने वाला", "Seller"),
    "buyer": ("खरीदार", "Buyer (Bill to)"),
    "sl": ("क्र", "Sl"),
    "desc": ("माल का विवरण", "Description of Goods"),
    "hsn": (None, "HSN/SAC"),
    "qty": ("नग", "Qty"),
    "unit": (None, "Unit"),
    "rate": ("दर", "Rate"),
    "disc": ("छूट", "Disc %"),
    "taxable": ("कीमत", "Taxable Value"),
    "gstp": ("जीएसटी", "GST %"),
    "cgst": ("सीजीएसटी", "CGST"),
    "sgst": ("एसजीएसटी", "SGST"),
    "igst": ("आईजीएसटी", "IGST"),
    "amount": ("रकम", "Amount"),
    "total": ("कुल", "Total"),
    "total_tax": ("कुल कर", "Total Tax"),
    "round_off": ("राउंड ऑफ", "Round Off"),
    "grand_total": ("कुल योग", "Grand Total"),
    "subtotal": ("उप-योग", "Subtotal"),
    "words": (None, "Amount Chargeable (in words)"),
    "thanks": ("आभार! फिर पधारें", "Thank you! Visit again"),
    "address": ("पता", "Address"),
}
# 'क्र' contains a conjunct; we never show it shaped - replace with plain form
LABELS["sl"] = ("क्रम", "Sl") if _RAQM else ("नं.", "Sl")


def L(key: str, lang: str, sep: str = " / ") -> str:
    hi, en = LABELS[key]
    if lang == "bi" and hi:
        return f"{hi}{sep}{en}"
    return en


def L2(key: str, lang: str):
    """(hindi_or_None, english) for two-line headers."""
    hi, en = LABELS[key]
    return (hi if lang == "bi" else None), en


# ------------------------------------------------------------------ words

_ONES = ("Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen "
         "Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen").split()
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _below_1000(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(_ONES[n // 100] + " Hundred")
        n %= 100
    if n >= 20:
        parts.append(_TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10]))
    elif n > 0:
        parts.append(_ONES[n])
    return " ".join(parts)


def amount_in_words(rupees: int, numfmt: str = "indian") -> str:
    if rupees == 0:
        return "Zero"
    parts = []
    n = rupees
    if numfmt == "indian":
        for div, name in ((10**7, "Crore"), (10**5, "Lakh"), (1000, "Thousand")):
            if n >= div:
                parts.append(f"{amount_in_words(n // div, 'indian') if n // div >= 1000 else _below_1000(n // div)} {name}")
                n %= div
    else:
        for div, name in ((10**9, "Billion"), (10**6, "Million"), (1000, "Thousand")):
            if n >= div:
                parts.append(f"{_below_1000(n // div)} {name}")
                n %= div
    if n:
        parts.append(_below_1000(n))
    return " ".join(parts)


# ------------------------------------------------------------------ canvas

class Canvas:
    def __init__(self, w: int, h: int, bg=(255, 255, 255)):
        self.img = Image.new("RGB", (w, h), bg)
        self.d = ImageDraw.Draw(self.img)
        self.boxes: dict[str, tuple[int, int, int, int]] = {}

    def width(self, s: str, kind: str, size: int) -> float:
        return sum(font(k, size).getlength(t) for t, k in _runs(s, kind, size))

    def text(self, x, y, s, kind="sans", size=16, fill=(20, 20, 20), align="left", key=None):
        """Draw `s` with its baseline at y. align: left|right|center relative to x."""
        s = str(s)
        w = self.width(s, kind, size)
        if align == "right":
            x = x - w
        elif align == "center":
            x = x - w / 2
        bb = None
        cx = x
        for t, k in _runs(s, kind, size):
            f = font(k, size)
            self.d.text((cx, y), t, font=f, fill=fill, anchor="ls")
            b = self.d.textbbox((cx, y), t, font=f, anchor="ls")
            if t.strip():
                bb = b if bb is None else (min(bb[0], b[0]), min(bb[1], b[1]), max(bb[2], b[2]), max(bb[3], b[3]))
            cx += f.getlength(t)
        if bb is None:
            bb = (int(x), int(y - size), int(x + w), int(y))
        bb = (int(bb[0]), int(bb[1]), int(bb[2] + 0.999), int(bb[3] + 0.999))
        if key:
            self.boxes[key] = bb
        return bb

    def line(self, x0, y0, x1, y1, fill=(40, 40, 40), width=1):
        self.d.line([(x0, y0), (x1, y1)], fill=fill, width=width)

    def rect(self, box, outline=None, fill=None, width=1):
        self.d.rectangle(box, outline=outline, fill=fill, width=width)

    def dashed(self, x0, x1, y, dash=8, gap=5, fill=(60, 60, 60), width=2):
        x = x0
        while x < x1:
            self.d.line([(x, y), (min(x + dash, x1), y)], fill=fill, width=width)
            x += dash + gap


def _money(p: int, numfmt: str) -> str:
    return gst.format_paise(p, numfmt)


def _round_off(p: int, numfmt: str) -> str:
    s = gst.format_paise(p, numfmt)
    return s if p < 0 else "+" + s if p > 0 else s


def _fmt_date(iso: str, style: str) -> str:
    d = _date.fromisoformat(iso)
    if style == "dash":
        return d.strftime("%d-%m-%Y")
    if style == "slash":
        return d.strftime("%d/%m/%Y")
    return d.strftime("%d %b %Y")


def _terms(days: int) -> str:
    return "Immediate" if days == 0 else f"{days} Days"


def _deco_rng(inv) -> random.Random:
    return random.Random(f"render-deco:{inv['invoice_id']}:{inv['seed']}")


_BANKS = ["State Bank of India", "HDFC Bank", "ICICI Bank", "Axis Bank", "Canara Bank",
          "Bank of Baroda", "Kotak Mahindra Bank", "Punjab National Bank"]
_IFSC = {"State Bank of India": "SBIN", "HDFC Bank": "HDFC", "ICICI Bank": "ICIC", "Axis Bank": "UTIB",
         "Canara Bank": "CNRB", "Bank of Baroda": "BARB", "Kotak Mahindra Bank": "KKBK",
         "Punjab National Bank": "PUNB"}


# ------------------------------------------------------------------ classic

def _classic(inv: dict, lang: str, numfmt: str) -> Canvas:
    W = 1240
    M = 56
    n = len(inv["printed_items"])
    intra = bool(inv["printed_intra_state"])
    est_h = 1754 + max(0, n - 9) * 34
    c = Canvas(W, est_h)
    ink = (25, 25, 25)
    grey = (95, 95, 95)
    x0, x1 = M, W - M
    seller, buyer = inv["seller"], inv["buyer"]

    y = 78
    c.text(W / 2, y, L("tax_invoice", lang), "sans_bold", 30, ink, "center")
    y += 26
    c.text(W / 2, y, L("original", lang), "sans", 14, grey, "center")
    y += 18
    top = y
    mid = x0 + 600
    lh = 25

    # ---- seller (left top)
    yy = top + 30
    c.text(x0 + 12, yy, L("seller", lang) + ":", "sans", 14, grey)
    yy += 26
    c.text(x0 + 12, yy, seller["name"], "sans_bold", 21, ink, key="seller.name")
    yy += lh
    c.text(x0 + 12, yy, seller["address"], "sans", 16, ink, key="seller.address")
    yy += lh
    lab = "GSTIN/UIN: "
    c.text(x0 + 12, yy, lab, "sans", 16, ink)
    c.text(x0 + 12 + c.width(lab, "sans", 16), yy, seller["gstin"], "sans_bold", 16, ink, key="seller.gstin")
    yy += lh
    lab = f"State Name: {seller['state']}, Code: "
    c.text(x0 + 12, yy, lab, "sans", 16, ink)
    c.text(x0 + 12 + c.width(lab, "sans", 16), yy, seller["state_code"], "sans", 16, ink, key="seller.state_code")
    yy += 18
    sep_y = yy
    # ---- buyer (left bottom)
    yy = sep_y + 28
    c.text(x0 + 12, yy, L("buyer", lang) + ":", "sans", 14, grey)
    yy += 26
    c.text(x0 + 12, yy, buyer["name"], "sans_bold", 21, ink, key="buyer.name")
    yy += lh
    c.text(x0 + 12, yy, buyer["address"], "sans", 16, ink, key="buyer.address")
    yy += lh
    lab = "GSTIN/UIN: "
    c.text(x0 + 12, yy, lab, "sans", 16, ink)
    c.text(x0 + 12 + c.width(lab, "sans", 16), yy, buyer["gstin"], "sans_bold", 16, ink, key="buyer.gstin")
    yy += lh
    lab = f"State Name: {buyer['state']}, Code: "
    c.text(x0 + 12, yy, lab, "sans", 16, ink)
    c.text(x0 + 12 + c.width(lab, "sans", 16), yy, buyer["state_code"], "sans", 16, ink, key="buyer.state_code")
    yy += 18
    head_bottom = yy

    # ---- invoice meta (right) as a ruled grid
    pos_name = gst.STATE_BY_CODE[inv["place_of_supply"]][0]
    meta = [
        ("invoice_no", inv["invoice_no"], "invoice_no", True),
        ("date", _fmt_date(inv["date"], "dash"), "date", True),
        ("pos", f"{inv['place_of_supply']}-{pos_name}", "place_of_supply", False),
    ]
    if inv.get("po_number"):
        meta.append(("po", inv["po_number"], "po_number", False))
    if inv.get("vehicle_no"):
        meta.append(("vehicle", inv["vehicle_no"], "vehicle_no", False))
    meta.append(("terms", _terms(inv["payment_terms_days"]), None, False))
    if len(meta) < 5:
        meta.append(("reverse", "No", None, False))
    rows_h = (head_bottom - top) / len(meta)
    for i, (lk, val, key, bold) in enumerate(meta):
        ry = top + i * rows_h
        if i:
            c.line(mid, ry, x1, ry, fill=(120, 120, 120))
        c.text(mid + 12, ry + rows_h * 0.42, L(lk, lang), "sans", 14, grey)
        c.text(mid + 12, ry + rows_h * 0.42 + 24, val, "sans_bold" if bold else "sans", 17, ink, key=key)

    c.rect((x0, top, x1, head_bottom), outline=ink, width=2)
    c.line(mid, top, mid, head_bottom, fill=ink, width=1)
    c.line(x0, sep_y, mid, sep_y, fill=ink, width=1)

    # ---- items table
    fs = 15
    items = inv["printed_items"]
    cols = [("sl", "center"), ("desc", "left"), ("hsn", "center"), ("qty", "right"),
            ("unit", "center"), ("rate", "right"), ("disc", "right"), ("taxable", "right"),
            ("gstp", "right")]
    cols += [("cgst", "right"), ("sgst", "right")] if intra else [("igst", "right")]
    cols += [("amount", "right")]

    def cell(it, col):
        return {
            "sl": (str(it["sl"]), None),
            "desc": (it["description"], "description"),
            "hsn": (it["hsn"], "hsn"),
            "qty": (str(it["qty"]), "qty"),
            "unit": (it["unit"], None),
            "rate": (_money(it["rate"], numfmt), "rate"),
            "disc": (f"{it['discount_pct']}%" if it["discount_pct"] else "-", "discount_pct"),
            "taxable": (_money(it["taxable"], numfmt), "taxable"),
            "gstp": (f"{it['gst_rate']}%", "gst_rate"),
            "cgst": (_money(it["cgst"], numfmt), "cgst"),
            "sgst": (_money(it["sgst"], numfmt), "sgst"),
            "igst": (_money(it["igst"], numfmt), "igst"),
            "amount": (_money(it["total"], numfmt), "total"),
        }[col]

    tot = inv["printed_totals"]
    tot_row = {"taxable": _money(tot["taxable"], numfmt), "cgst": _money(tot["cgst"], numfmt),
               "sgst": _money(tot["sgst"], numfmt), "igst": _money(tot["igst"], numfmt),
               "amount": _money(tot["exact_total"], numfmt), "desc": L("total", lang)}
    widths = {}
    for col, _ in cols:
        hi, en = L2(col, lang)
        wmax = max(c.width(en, "sans_bold", 13), c.width(hi, "sans_bold", 13) if hi else 0)
        for it in items:
            wmax = max(wmax, c.width(cell(it, col)[0], "sans", fs))
        if col in tot_row:
            wmax = max(wmax, c.width(tot_row[col], "sans_bold", fs))
        widths[col] = wmax + 14
    avail = x1 - x0
    spare = avail - sum(widths.values())
    widths["desc"] += max(0, spare)
    xs = [x0]
    for col, _ in cols:
        xs.append(xs[-1] + widths[col])

    ty = head_bottom + 14
    hh = 52 if lang == "bi" else 38
    c.rect((x0, ty, x1, ty + hh), fill=(236, 236, 236))
    for k, (col, al) in enumerate(cols):
        hi, en = L2(col, lang)
        cx = (xs[k] + xs[k + 1]) / 2
        if hi:
            c.text(cx, ty + 21, hi, "sans_bold", 13, ink, "center")
            c.text(cx, ty + 41, en, "sans_bold", 13, ink, "center")
        else:
            c.text(cx, ty + 24, en, "sans_bold", 13, ink, "center")
    ry = ty + hh
    c.line(x0, ry, x1, ry, fill=ink, width=1)
    rh = 32
    for idx, it in enumerate(items):
        base = ry + 21
        for k, (col, al) in enumerate(cols):
            txt, fkey = cell(it, col)
            if al == "left":
                xx = xs[k] + 7
            elif al == "right":
                xx = xs[k + 1] - 7
            else:
                xx = (xs[k] + xs[k + 1]) / 2
            c.text(xx, base, txt, "sans", fs, ink, al, key=f"items.{idx}.{fkey}" if fkey else None)
        ry += rh
    ry += rh  # one blank row like real ledgers
    c.line(x0, ry, x1, ry, fill=ink, width=1)
    base = ry + 22
    for k, (col, al) in enumerate(cols):
        if col in tot_row:
            xx = xs[k + 1] - 7 if al == "right" else xs[k] + 7
            c.text(xx, base, tot_row[col], "sans_bold", fs, ink, al)
    ry += 34
    c.rect((x0, ty, x1, ry), outline=ink, width=2)
    for xv in xs[1:-1]:
        c.line(xv, ty, xv, ry, fill=(90, 90, 90), width=1)

    # ---- totals block (right) and words/bank (left)
    by = ry + 18
    tx0 = x0 + 700
    rows = [("taxable", tot["taxable"], "printed_totals.taxable"),
            ("cgst", tot["cgst"], "printed_totals.cgst"),
            ("sgst", tot["sgst"], "printed_totals.sgst"),
            ("igst", tot["igst"], "printed_totals.igst"),
            ("total_tax", tot["total_tax"], "printed_totals.total_tax")]
    yy = by + 28
    for lk, val, key in rows:
        c.text(tx0 + 10, yy, L(lk, lang), "sans", 16, ink)
        c.text(x1 - 10, yy, _money(val, numfmt), "sans", 16, ink, "right", key=key)
        yy += 28
    c.text(tx0 + 10, yy, L("round_off", lang), "sans", 16, ink)
    c.text(x1 - 10, yy, _round_off(tot["round_off"], numfmt), "sans", 16, ink, "right",
           key="printed_totals.round_off")
    yy += 16
    c.line(tx0, yy, x1, yy, fill=ink, width=1)
    yy += 34
    c.text(tx0 + 10, yy, L("grand_total", lang), "sans_bold", 19, ink)
    c.text(x1 - 10, yy, "₹ " + _money(tot["grand_total"], numfmt), "sans_bold", 21, ink, "right")
    # box only the number
    gw = c.width(_money(tot["grand_total"], numfmt), "sans_bold", 21)
    c.text(x1 - 10, yy, _money(tot["grand_total"], numfmt), "sans_bold", 21, ink, "right",
           key="printed_totals.grand_total")
    _ = gw
    yy += 16
    c.rect((tx0, by, x1, yy), outline=ink, width=2)
    tot_bottom = yy

    # words + bank on the left
    wy = by + 26
    c.text(x0 + 4, wy, L("words", lang) + ":", "sans", 14, grey)
    wy += 24
    words = f"INR {amount_in_words(tot['grand_total'] // 100, numfmt)} Only"
    # wrap
    line_s = ""
    for wtok in words.split():
        trial = (line_s + " " + wtok).strip()
        if c.width(trial, "sans_bold", 16) > tx0 - x0 - 30:
            c.text(x0 + 4, wy, line_s, "sans_bold", 16, ink)
            wy += 22
            line_s = wtok
        else:
            line_s = trial
    if line_s:
        c.text(x0 + 4, wy, line_s, "sans_bold", 16, ink)
    wy += 40
    r = _deco_rng(inv)
    bank = r.choice(_BANKS)
    acct = "".join(r.choice("0123456789") for _ in range(12))
    ifsc = _IFSC[bank] + "0" + "".join(r.choice("0123456789") for _ in range(6))
    c.text(x0 + 4, wy, "Company's Bank Details", "sans", 14, grey)
    wy += 22
    for s in (f"Bank Name: {bank}", f"A/c No.: {acct}", f"Branch & IFSC: {seller['state']} & {ifsc}"):
        c.text(x0 + 4, wy, s, "sans", 15, ink)
        wy += 21

    # ---- declaration & signature
    fy = max(tot_bottom, wy) + 40
    c.line(x0, fy, x1, fy, fill=ink, width=1)
    fy += 26
    c.text(x0 + 4, fy, "Declaration", "sans", 14, grey)
    c.text(x1 - 10, fy, f"for {seller['name']}", "sans_bold", 16, ink, "right")
    fy += 22
    c.text(x0 + 4, fy, "We declare that this invoice shows the actual price of the goods", "sans", 14, ink)
    fy += 19
    c.text(x0 + 4, fy, "described and that all particulars are true and correct.", "sans", 14, ink)
    fy += 40
    c.text(x1 - 10, fy, "Authorised Signatory", "sans", 15, ink, "right")
    fy += 40
    c.text(W / 2, fy, "This is a Computer Generated Invoice", "sans", 13, grey, "center")
    fy += 30
    return _fit(c, fy + 60)


def _fit(c: Canvas, content_h: int, min_h: int = 1400) -> Canvas:
    """Crop (or extend) the page to the content height, keeping a page-like minimum."""
    h = max(int(content_h), min_h)
    if h == c.img.height:
        return c
    nc = Canvas(c.img.width, h, bg=c.img.getpixel((c.img.width - 2, c.img.height - 2)))
    nc.img.paste(c.img.crop((0, 0, c.img.width, min(h, c.img.height))), (0, 0))
    nc.boxes = c.boxes
    return nc


# ------------------------------------------------------------------ modern

_ACCENTS = [(22, 78, 140), (14, 116, 104), (98, 55, 150), (176, 62, 48), (33, 37, 41), (196, 112, 18)]


def _modern(inv: dict, lang: str, numfmt: str) -> Canvas:
    W = 1240
    M = 64
    n = len(inv["printed_items"])
    intra = bool(inv["printed_intra_state"])
    c = Canvas(W, 1754 + max(0, n - 10) * 44)
    acc = _ACCENTS[inv["seed"] % len(_ACCENTS)]
    light = tuple(int(v + (255 - v) * 0.92) for v in acc)
    ink = (34, 34, 40)
    grey = (118, 118, 128)
    white = (255, 255, 255)
    seller, buyer, tot = inv["seller"], inv["buyer"], inv["printed_totals"]
    x0, x1 = M, W - M

    band_h = 210
    c.rect((0, 0, W, band_h), fill=acc)
    c.text(x0, 82, seller["name"], "sans_bold", 34, white, key="seller.name")
    c.text(x0, 116, seller["address"], "sans", 17, white, key="seller.address")
    c.text(x0, 148, "GSTIN  ", "sans", 17, white)
    c.text(x0 + c.width("GSTIN  ", "sans", 17), 148, seller["gstin"], "sans_bold", 17, white, key="seller.gstin")
    lab = f"{seller['state']}  ·  State Code "
    c.text(x0, 178, lab, "sans", 17, white)
    c.text(x0 + c.width(lab, "sans", 17), 178, seller["state_code"], "sans_bold", 17, white,
           key="seller.state_code")
    hi, en = L2("tax_invoice", lang)
    if hi:
        c.text(x1, 70, hi, "sans_bold", 26, white, "right")
        c.text(x1, 112, en, "sans_bold", 38, white, "right")
    else:
        c.text(x1, 104, en, "sans_bold", 42, white, "right")
    c.text(x1, 150, inv["invoice_no"], "sans_bold", 19, white, "right", key="invoice_no")
    nw = c.width(inv["invoice_no"], "sans_bold", 19)
    c.text(x1 - nw - 8, 150, L("invoice_no", lang), "sans", 16, white, "right")

    # info row
    y = band_h + 52
    colx = [x0, x0 + 470, x0 + 800]
    c.text(colx[0], y, L("buyer", lang).upper() if lang == "en" else L("buyer", lang), "sans_bold", 13, grey)
    c.text(colx[0], y + 34, buyer["name"], "sans_bold", 23, ink, key="buyer.name")
    c.text(colx[0], y + 62, buyer["address"], "sans", 16, ink, key="buyer.address")
    c.text(colx[0], y + 88, "GSTIN ", "sans", 16, grey)
    c.text(colx[0] + c.width("GSTIN ", "sans", 16), y + 88, buyer["gstin"], "sans_bold", 16, ink, key="buyer.gstin")
    lab = f"{buyer['state']} · State Code "
    c.text(colx[0], y + 114, lab, "sans", 16, grey)
    c.text(colx[0] + c.width(lab, "sans", 16), y + 114, buyer["state_code"], "sans_bold", 16, ink,
           key="buyer.state_code")

    c.text(colx[1], y, L("date", lang).upper() if lang == "en" else L("date", lang), "sans_bold", 13, grey)
    c.text(colx[1], y + 32, _fmt_date(inv["date"], "long"), "sans_bold", 20, ink, key="date")
    c.text(colx[1], y + 74, "PAYMENT TERMS", "sans_bold", 13, grey)
    c.text(colx[1], y + 104, _terms(inv["payment_terms_days"]), "sans", 18, ink)

    pos_name = gst.STATE_BY_CODE[inv["place_of_supply"]][0]
    c.text(colx[2], y, L("pos", lang).upper() if lang == "en" else L("pos", lang), "sans_bold", 13, grey)
    c.text(colx[2], y + 32, f"{pos_name} ({inv['place_of_supply']})", "sans_bold", 20, ink, key="place_of_supply")
    c.text(colx[2], y + 74, "TAX TYPE", "sans_bold", 13, grey)
    c.text(colx[2], y + 104, "CGST + SGST" if intra else "IGST", "sans", 18, ink)

    extra = [(lab, inv[k], k) for lab, k in (("Buyer's Order No. ", "po_number"), ("Vehicle No. ", "vehicle_no"))
             if inv.get(k)]
    for j, (lab, val, k) in enumerate(extra):
        c.text(colx[1] + 330 * j, y + 146, lab, "sans", 16, grey)
        c.text(colx[1] + 330 * j + c.width(lab, "sans", 16), y + 146, val, "sans_bold", 16, ink, key=k)
    # table: Item | HSN | GST% | Qty | Rate | Disc | Taxable | Tax | Amount
    ty = y + 170 + (30 if extra else 0)
    items = inv["printed_items"]
    fs = 16
    cols = ["desc", "hsn", "gstp", "qty", "rate", "disc", "taxable", "tax", "amount"]
    head = {"desc": L2("desc", lang), "hsn": (None, "HSN"), "gstp": L2("gstp", lang), "qty": L2("qty", lang),
            "rate": L2("rate", lang), "disc": L2("disc", lang), "taxable": L2("taxable", lang),
            "tax": (None, "CGST+SGST" if intra else "IGST"), "amount": L2("amount", lang)}

    def cell(it, col):
        tax = it["cgst"] + it["sgst"] + it["igst"]
        return {
            "desc": (it["description"], "description"),
            "hsn": (it["hsn"], "hsn"),
            "gstp": (f"{it['gst_rate']}%", "gst_rate"),
            "qty": (f"{it['qty']}", "qty"),
            "rate": (_money(it["rate"], numfmt), "rate"),
            "disc": (f"{it['discount_pct']}%" if it["discount_pct"] else "—", "discount_pct"),
            "taxable": (_money(it["taxable"], numfmt), "taxable"),
            "tax": (_money(tax, numfmt), "tax"),
            "amount": (_money(it["total"], numfmt), "total"),
        }[col]

    widths = {}
    for col in cols:
        hi, en = head[col]
        wmax = max(c.width(en.upper(), "sans_bold", 13), c.width(hi, "sans_bold", 13) if hi else 0)
        for it in items:
            wmax = max(wmax, c.width(cell(it, col)[0], "sans", fs) + (c.width(" " + it["unit"], "sans", 12) if col == "qty" else 0))
        widths[col] = wmax + 22
    widths["desc"] += max(0, (x1 - x0) - sum(widths.values()))
    xs = [x0]
    for col in cols:
        xs.append(xs[-1] + widths[col])
    hh = 50 if lang == "bi" else 40
    c.rect((x0, ty, x1, ty + hh), fill=light)
    for k, col in enumerate(cols):
        hi, en = head[col]
        right = col != "desc"
        xx = xs[k + 1] - 10 if right else xs[k] + 12
        al = "right" if right else "left"
        if hi:
            c.text(xx, ty + 21, hi, "sans_bold", 13, acc, al)
            c.text(xx, ty + 41, en.upper(), "sans_bold", 12, acc, al)
        else:
            c.text(xx, ty + 26, en.upper(), "sans_bold", 13, acc, al)
    ry = ty + hh
    rh = 44
    for idx, it in enumerate(items):
        if idx % 2 == 1:
            c.rect((x0, ry, x1, ry + rh), fill=(247, 247, 249))
        base = ry + 28
        for k, col in enumerate(cols):
            txt, fkey = cell(it, col)
            right = col != "desc"
            if col == "qty":
                uw = c.width(" " + it["unit"], "sans", 12)
                c.text(xs[k + 1] - 10, base, " " + it["unit"], "sans", 12, grey, "right")
                c.text(xs[k + 1] - 10 - uw, base, txt, "sans", fs, ink, "right", key=f"items.{idx}.qty")
                continue
            xx = xs[k + 1] - 10 if right else xs[k] + 12
            c.text(xx, base, txt, "sans_bold" if col == "amount" else "sans", fs, ink,
                   "right" if right else "left", key=f"items.{idx}.{fkey}")
        ry += rh
    c.line(x0, ry, x1, ry, fill=acc, width=2)

    # totals card
    cy = ry + 30
    cx0 = x0 + 640
    rows = [("subtotal", tot["taxable"], "printed_totals.taxable"),
            ("cgst", tot["cgst"], "printed_totals.cgst"),
            ("sgst", tot["sgst"], "printed_totals.sgst"),
            ("igst", tot["igst"], "printed_totals.igst"),
            ("total_tax", tot["total_tax"], "printed_totals.total_tax")]
    yy = cy + 10
    for lk, val, key in rows:
        yy += 32
        c.text(cx0 + 8, yy, L(lk, lang), "sans", 17, grey)
        c.text(x1 - 8, yy, _money(val, numfmt), "sans", 17, ink, "right", key=key)
    yy += 32
    c.text(cx0 + 8, yy, L("round_off", lang), "sans", 17, grey)
    c.text(x1 - 8, yy, _round_off(tot["round_off"], numfmt), "sans", 17, ink, "right", key="printed_totals.round_off")
    yy += 22
    c.rect((cx0, yy, x1, yy + 64), fill=acc)
    lab = "TOTAL DUE" if lang == "en" else L("grand_total", lang)
    c.text(cx0 + 16, yy + 41, lab, "sans_bold", 19, white)
    c.text(x1 - 16, yy + 43, _money(tot["grand_total"], numfmt), "sans_bold", 26, white, "right",
           key="printed_totals.grand_total")
    gw = c.width(_money(tot["grand_total"], numfmt), "sans_bold", 26)
    c.text(x1 - 22 - gw, yy + 43, "₹", "sans_bold", 24, white, "right")
    yy += 64

    # left: notes
    ny = cy + 42
    c.text(x0, ny, "NOTES", "sans_bold", 13, grey)
    ny += 28
    for s in (f"Payment due: {_terms(inv['payment_terms_days'])} from invoice date.",
              "Please quote the invoice number with your payment.",
              "Goods once sold will not be taken back."):
        c.text(x0, ny, s, "sans", 15, ink)
        ny += 23
    r = _deco_rng(inv)
    bank = r.choice(_BANKS)
    acct = "".join(r.choice("0123456789") for _ in range(12))
    ny += 18
    c.text(x0, ny, "BANK", "sans_bold", 13, grey)
    ny += 26
    c.text(x0, ny, f"{bank} · A/c {acct}", "sans", 15, ink)
    ny += 23
    c.text(x0, ny, f"IFSC {_IFSC[bank]}0{''.join(r.choice('0123456789') for _ in range(6))}", "sans", 15, ink)

    fy = max(yy, ny) + 90
    c.line(x0, fy, x1, fy, fill=(220, 220, 225), width=1)
    fy += 32
    thanks = "Thank you for your business!" if lang == "en" else L("thanks", lang)
    c.text(x0, fy, thanks, "sans_bold", 17, acc)
    c.text(x1, fy, f"Authorised signatory, {seller['name']}", "sans", 15, grey, "right")
    return _fit(c, fy + 70)


# ------------------------------------------------------------------ thermal

def _thermal(inv: dict, lang: str, numfmt: str) -> Canvas:
    W = 576
    M = 22
    n = len(inv["printed_items"])
    c = Canvas(W, 900 + n * 90 + 400, bg=(252, 252, 249))
    ink = (28, 28, 28)
    fs = 19
    mono = "mono"
    seller, buyer, tot = inv["seller"], inv["buyer"], inv["printed_totals"]
    intra = bool(inv["printed_intra_state"])
    x0, x1 = M, W - M
    cw = font(mono, fs).getlength("0")
    y = 58
    c.text(W / 2, y, seller["name"].upper(), "mono_bold", 23, ink, "center", key="seller.name")
    y += 28
    c.text(W / 2, y, seller["address"], mono, 17, ink, "center", key="seller.address")
    y += 26

    def kv_center(label, value, key, size=fs, kind=mono):
        full = label + value
        w = c.width(full, kind, size)
        lx = W / 2 - w / 2
        c.text(lx, y, label, kind, size, ink)
        c.text(lx + c.width(label, kind, size), y, value, kind, size, ink, key=key)

    kv_center("GSTIN:", seller["gstin"], "seller.gstin")
    y += 25
    kv_center(f"State: {seller['state']} Code:", seller["state_code"], "seller.state_code", 17)
    y += 34
    c.text(W / 2, y, L("tax_invoice", lang), "mono_bold", 21, ink, "center")
    y += 18
    c.dashed(x0, x1, y)
    y += 30

    def kv(label, value, key, kind=mono, size=fs):
        c.text(x0, y, label, kind, size, ink)
        c.text(x0 + c.width(label, kind, size), y, value, "mono_bold" if kind == mono else kind, size, ink, key=key)

    kv("Bill No: ", inv["invoice_no"], "invoice_no")
    y += 26
    kv("Date   : ", _fmt_date(inv["date"], "slash"), "date")
    y += 26
    kv("Cust   : ", buyer["name"], "buyer.name")
    y += 26
    kv("GSTIN  : ", buyer["gstin"], "buyer.gstin")
    y += 26
    kv("Cust St: ", f"{buyer['state']} (", None)
    c.text(x0 + c.width(f"Cust St: {buyer['state']} (", mono, fs), y, buyer["state_code"], mono, fs, ink,
           key="buyer.state_code")
    c.text(x0 + c.width(f"Cust St: {buyer['state']} ({buyer['state_code']}", mono, fs), y, ")", mono, fs, ink)
    y += 26
    pos_label = "POS    : " if lang == "en" else "POS / " + LABELS["pos"][0] + ": "
    c.text(x0, y, pos_label, mono, fs, ink)
    c.text(x0 + c.width(pos_label, mono, fs), y, f"{inv['place_of_supply']}-{gst.STATE_BY_CODE[inv['place_of_supply']][0]}",
           mono, fs, ink, key="place_of_supply")
    for lab, k in (("PO No  : ", "po_number"), ("Vehicle: ", "vehicle_no")):
        if inv.get(k):
            y += 26
            kv(lab, inv[k], k)
    y += 16
    c.dashed(x0, x1, y)
    y += 28
    c.text(x0, y, "ITEM", "mono_bold", fs, ink)
    c.text(x1, y, "AMOUNT", "mono_bold", fs, ink, "right")
    c.text(x0 + cw * 20, y, "QTY x RATE", "mono_bold", fs, ink)
    y += 14
    c.dashed(x0, x1, y)
    y += 28
    for idx, it in enumerate(inv["printed_items"]):
        c.text(x0, y, f"{it['sl']}.", mono, fs, ink)
        c.text(x0 + cw * 3, y, it["description"], "mono_bold", fs, ink, key=f"items.{idx}.description")
        y += 24
        xx = x0 + cw * 3
        c.text(xx, y, "HSN:", mono, 17, ink)
        xx += c.width("HSN:", mono, 17)
        c.text(xx, y, it["hsn"], mono, 17, ink, key=f"items.{idx}.hsn")
        xx += c.width(it["hsn"] + "  ", mono, 17)
        c.text(xx, y, "GST:", mono, 17, ink)
        xx += c.width("GST:", mono, 17)
        c.text(xx, y, f"{it['gst_rate']}%", mono, 17, ink, key=f"items.{idx}.gst_rate")
        xx += c.width(f"{it['gst_rate']}%  ", mono, 17)
        if it["discount_pct"]:
            c.text(xx, y, "Disc:", mono, 17, ink)
            xx += c.width("Disc:", mono, 17)
            c.text(xx, y, f"{it['discount_pct']}%", mono, 17, ink, key=f"items.{idx}.discount_pct")
        y += 24
        xx = x0 + cw * 3
        q = str(it["qty"])
        c.text(xx, y, q, mono, fs, ink, key=f"items.{idx}.qty")
        xx += c.width(q + " x ", mono, fs)
        c.text(xx - c.width("x ", mono, fs), y, "x", mono, fs, ink)
        c.text(xx, y, _money(it["rate"], numfmt), mono, fs, ink, key=f"items.{idx}.rate")
        c.text(x1, y, _money(it["taxable"], numfmt), mono, fs, ink, "right", key=f"items.{idx}.taxable")
        y += 32
    y -= 12
    c.dashed(x0, x1, y)
    y += 30

    def tline(label, value, key, kind=mono, size=fs):
        c.text(x0, y, label, kind, size, ink)
        c.text(x1, y, value, kind, size, ink, "right", key=key)

    tline(L("taxable", lang) if lang == "bi" else "Taxable Amt", _money(tot["taxable"], numfmt), "printed_totals.taxable")
    y += 26
    if intra:
        tline("CGST", _money(tot["cgst"], numfmt), "printed_totals.cgst")
        y += 26
        tline("SGST", _money(tot["sgst"], numfmt), "printed_totals.sgst")
        y += 26
    else:
        tline("IGST", _money(tot["igst"], numfmt), "printed_totals.igst")
        y += 26
    tline(L("total_tax", lang), _money(tot["total_tax"], numfmt), "printed_totals.total_tax")
    y += 26
    tline(L("round_off", lang), _round_off(tot["round_off"], numfmt), "printed_totals.round_off")
    y += 14
    c.dashed(x0, x1, y, dash=4, gap=3)
    y += 6
    c.dashed(x0, x1, y, dash=4, gap=3)
    y += 36
    lab = "TOTAL Rs." if lang == "en" else LABELS["grand_total"][0] + "/TOTAL"
    tline(lab, _money(tot["grand_total"], numfmt), "printed_totals.grand_total", "mono_bold", 26)
    y += 16
    c.dashed(x0, x1, y)
    y += 34
    c.text(W / 2, y, f"Terms: {_terms(inv['payment_terms_days'])}", mono, 17, ink, "center")
    y += 30
    c.text(W / 2, y, L("thanks", lang, sep=" | ") if lang == "bi" else "*** THANK YOU! VISIT AGAIN ***",
           "mono_bold", 18, ink, "center")
    y += 26
    c.text(W / 2, y, "Goods once sold will not be taken back", mono, 15, ink, "center")
    y += 40
    out = Canvas(W, y)
    out.img.paste(c.img.crop((0, 0, W, y)), (0, 0))
    out.boxes = c.boxes
    return out


# ------------------------------------------------------------------ public

LAYOUTS = ("classic", "modern", "thermal")


def render_invoice(inv: dict, layout: str = "classic", lang: str = "en", numfmt: str = "indian"):
    """Render an invoice dict. Returns (PIL.Image RGB, boxes dict)."""
    if layout == "classic":
        c = _classic(inv, lang, numfmt)
    elif layout == "modern":
        c = _modern(inv, lang, numfmt)
    elif layout == "thermal":
        c = _thermal(inv, lang, numfmt)
    else:
        raise ValueError(f"unknown layout {layout!r}")
    return c.img.convert("RGB"), dict(c.boxes)
