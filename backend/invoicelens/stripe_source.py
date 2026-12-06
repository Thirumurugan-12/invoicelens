"""Stripe TEST-mode invoices as a second, real-world renderer + independent calculator.

Safety
- TEST MODE ONLY: any STRIPE_SECRET_KEY not starting with `sk_test_` / `rk_test_` is
  refused. The key is never printed, logged or stored.
- Invoices are created with collection_method=send_invoice and are finalized so Stripe
  renders a PDF, but they are NEVER sent and NEVER paid. Every object carries
  metadata `invoicelens=1`.

Mapping (our invoice -> Stripe)
- Customer: buyer name + `in_gst` tax id (buyer GSTIN) + IN address.
- TaxRates: CGST/SGST (intra-state, each half of the GST rate) or IGST (inter-state),
  jurisdiction IN, inclusive=false; created once and reused (looked up by
  metadata+display_name+percentage).
- Lines / discounts: Stripe has no per-line percentage discount for one-off invoice
  items (only coupons, which Stripe prints as a separate discount line and applies
  *before* tax with its own pro-rata rounding - that would make the printed line
  amounts differ from the taxable values our calculator taxes). So:
    * undiscounted line -> quantity=qty, unit_amount_decimal=rate (Stripe prints
      Qty, Unit price and Amount exactly as on our invoice);
    * discounted line   -> amount=taxable (discount already applied), and the
      description states "qty x rate less d% discount". The taxable amount
      printed by Stripe is then exactly what is taxed, so every printed number is
      reproducible by our calculator. Quantity questions are only asked about
      undiscounted lines (where Stripe's Qty column is authoritative).
- Rounding / `stripe_agree` gate: Stripe computes tax per line item per tax rate and
  rounds each to the paisa. Our calculator also rounds per line per component
  (half-up). Subtotal involves no rounding so it must match EXACTLY. Tax may differ
  only through rounding-tie handling, bounded by 1 paisa per (line, tax rate) pair,
  so the gate allows |tax diff| <= n_lines * rates_per_line paise (2 per line for
  CGST+SGST, 1 per line for IGST). Stripe does not round the total to the rupee, so
  questions use Stripe's printed total/amount due, and we record the diff against
  our rupee-rounded grand total separately (informational).
- `visible` gate: the PDF text layer must contain each answer's display string
  (numbers compared with digits only, so ₹1,23,456.00 and 123,456.00 both match).
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import generator, gst, store

log = logging.getLogger("invoicelens.stripe")

TEST_PREFIXES = ("sk_test_", "rk_test_")
META = {"invoicelens": "1"}
DPI = 150


class StripeSourceError(RuntimeError):
    pass


class StripeNotConfigured(StripeSourceError):
    pass


# ------------------------------------------------------------------ config

def _key() -> str | None:
    k = os.environ.get("STRIPE_SECRET_KEY")
    return k.strip() if k else None


def status() -> dict:
    k = _key()
    if not k:
        return {"configured": False, "test_mode": False, "detail": "STRIPE_SECRET_KEY not set"}
    if not k.startswith(TEST_PREFIXES):
        return {"configured": False, "test_mode": False,
                "detail": "refusing STRIPE_SECRET_KEY: only test-mode keys (sk_test_/rk_test_) are allowed"}
    return {"configured": True, "test_mode": True, "detail": "test mode"}


def make_client():
    k = _key()
    if not k:
        raise StripeNotConfigured("STRIPE_SECRET_KEY not set")
    if not k.startswith(TEST_PREFIXES):
        raise StripeNotConfigured("refusing non-test Stripe key: only sk_test_/rk_test_ keys are allowed")
    import stripe
    return stripe.StripeClient(k, max_network_retries=2)


def _g(obj, key, default=None):
    """Read a field from a StripeObject or a plain dict."""
    if obj is None:
        return default
    try:
        v = obj[key]
    except (KeyError, TypeError, IndexError):
        v = getattr(obj, key, default)
    return default if v is None else v


# ------------------------------------------------------------------ tax rates

class TaxRateCache:
    def __init__(self, client):
        self.client = client
        self.rates: dict[tuple[str, float], str] = {}
        self._loaded = False

    def _load(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            res = self.client.v1.tax_rates.list(params={"active": True, "limit": 100})
            for tr in _g(res, "data", []) or []:
                meta = _g(tr, "metadata", {}) or {}
                if _g(meta, "invoicelens") == "1" and not _g(tr, "inclusive", False):
                    self.rates[(_g(tr, "display_name"), float(_g(tr, "percentage")))] = _g(tr, "id")
        except Exception as e:  # listing is an optimisation only
            log.warning("tax rate listing failed: %s", type(e).__name__)

    def get(self, name: str, pct: float) -> str:
        self._load()
        key = (name, float(pct))
        if key not in self.rates:
            tr = self.client.v1.tax_rates.create(params={
                "display_name": name, "percentage": float(pct), "inclusive": False,
                "jurisdiction": "IN", "country": "IN",
                "tax_type": "igst" if name == "IGST" else "gst",
                "description": f"InvoiceLens synthetic {name} {pct}%", "metadata": META,
            })
            self.rates[key] = _g(tr, "id")
        return self.rates[key]


def line_tax_specs(item: dict, intra: bool) -> list[tuple[str, float]]:
    r = item["gst_rate"]
    if intra:
        half = r / 2
        half = int(half) if float(half).is_integer() else half
        return [("CGST", half), ("SGST", half)]
    return [("IGST", r)]


def line_description(item: dict) -> str:
    base = f"{item['description']} (HSN {item['hsn']})"
    if item["discount_pct"]:
        return (f"{base} - {item['qty']} {item['unit']} x Rs.{gst.format_paise(item['rate'], 'western')} "
                f"less {item['discount_pct']}% discount")
    return base


def line_params(item: dict, customer: str, invoice: str, tax_rate_ids: list[str]) -> dict:
    p = {"customer": customer, "invoice": invoice, "currency": "inr",
         "description": line_description(item), "tax_rates": tax_rate_ids,
         "metadata": {**META, "sl": str(item["sl"]), "hsn": item["hsn"]}}
    if item["discount_pct"]:
        p["amount"] = int(item["taxable"])
    else:
        p["quantity"] = int(item["qty"])
        p["unit_amount_decimal"] = str(int(item["rate"]))
    return p


# ------------------------------------------------------------------ one invoice

def create_stripe_invoice(client, inv: dict, rates: TaxRateCache) -> dict:
    """Create customer + invoice + items, finalize (never send). Returns finalized invoice."""
    meta = {**META, "invoice_id": inv["invoice_id"], "seed": str(inv["seed"])}
    buyer, seller = inv["buyer"], inv["seller"]
    cust_params = {
        "name": buyer["name"], "metadata": meta,
        # send_invoice needs an email; example.com is reserved (RFC 2606) and invoices are never sent
        "email": f"ap+{inv['invoice_id'].lower()}@example.com",
        "address": {"line1": buyer["address"][:200], "country": "IN", "state": buyer["state"]},
        "tax_id_data": [{"type": "in_gst", "value": buyer["gstin"]}],
    }
    try:
        cust = client.v1.customers.create(params=cust_params)
    except Exception as e:
        log.warning("customer with tax id rejected (%s); retrying without tax id", type(e).__name__)
        cust_params.pop("tax_id_data")
        cust = client.v1.customers.create(params=cust_params)
    cid = _g(cust, "id")
    pos_name = gst.STATE_BY_CODE[inv["place_of_supply"]][0]
    draft = client.v1.invoices.create(params={
        "customer": cid, "collection_method": "send_invoice",
        "days_until_due": max(1, int(inv.get("payment_terms_days") or 0)),
        "currency": "inr", "auto_advance": False, "pending_invoice_items_behavior": "exclude",
        "metadata": meta,
        "custom_fields": [
            {"name": "Seller", "value": seller["name"][:140]},
            {"name": "Seller GSTIN", "value": seller["gstin"]},
            {"name": "Place of supply", "value": f"{inv['place_of_supply']}-{pos_name}"[:140]},
        ],
        "footer": "Synthetic test invoice generated by InvoiceLens (Stripe test mode). Not a real supply.",
    })
    iid = _g(draft, "id")
    intra = bool(inv["intra_state"])
    for item in inv["items"]:
        ids = [rates.get(n, p) for n, p in line_tax_specs(item, intra)]
        client.v1.invoice_items.create(params=line_params(item, cid, iid, ids))
    final = client.v1.invoices.finalize_invoice(iid, params={"auto_advance": False})
    if not _g(final, "invoice_pdf"):
        for _ in range(5):
            time.sleep(1.0)
            final = client.v1.invoices.retrieve(iid)
            if _g(final, "invoice_pdf"):
                break
    return final


def stripe_tax(final) -> int:
    taxes = _g(final, "total_taxes")
    if taxes:
        return int(sum(int(_g(t, "amount", 0)) for t in taxes))
    if _g(final, "tax") is not None:
        return int(_g(final, "tax"))
    excl = _g(final, "total_excluding_tax")
    if excl is not None:
        return int(_g(final, "total")) - int(excl)
    return 0


def tax_components(final) -> list[int]:
    """Aggregated printed tax amounts per tax rate (what the PDF summary shows)."""
    agg: dict[str, int] = defaultdict(int)
    for t in _g(final, "total_taxes", []) or []:
        details = _g(t, "tax_rate_details", {}) or {}
        key = _g(details, "tax_rate") or _g(t, "tax_rate") or str(len(agg))
        agg[str(key)] += int(_g(t, "amount", 0))
    return list(agg.values())


def compare(inv: dict, final) -> dict:
    tt = inv["true_totals"]
    n_lines = len(inv["items"])
    rates_per_line = 2 if inv["intra_state"] else 1
    s_sub, s_tax, s_total = int(_g(final, "subtotal")), stripe_tax(final), int(_g(final, "total"))
    d_sub = s_sub - tt["taxable"]
    d_tax = s_tax - tt["total_tax"]
    tol = n_lines * rates_per_line
    return {
        "stripe": {"subtotal": s_sub, "tax": s_tax, "total": s_total,
                   "amount_due": int(_g(final, "amount_due", s_total))},
        "ours": {"subtotal": tt["taxable"], "tax": tt["total_tax"], "exact_total": tt["exact_total"],
                 "grand_total": tt["grand_total"]},
        "diff_paise": {"subtotal": d_sub, "tax": d_tax, "total": s_total - tt["exact_total"],
                       "vs_rounded_grand_total": s_total - tt["grand_total"]},
        "tax_tolerance_paise": tol,
        "stripe_agree": d_sub == 0 and abs(d_tax) <= tol,
    }


def dual_calc_ok(inv: dict) -> bool:
    """Our primary calculator vs the independent Decimal calculator (if present)."""
    try:
        from . import calc_independent as ci
    except ImportError:
        return True
    t = ci.totals(ci.true_lines(inv))
    return (ci.to_paise(t["taxable"]) == inv["true_totals"]["taxable"]
            and ci.to_paise(t["total_tax"]) == inv["true_totals"]["total_tax"])


# ------------------------------------------------------------------ PDF

def fetch_pdf(url: str) -> bytes:
    last = None
    for attempt in range(4):
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 200 and r.content[:4] == b"%PDF":
                return r.content
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = type(e).__name__
        time.sleep(1.5 * (attempt + 1))
    raise StripeSourceError(f"could not download invoice PDF ({last})")


def rasterise(pdf_bytes: bytes, dpi: int = DPI):
    """Return (PIL image of page 1, full text layer of all pages)."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        page = pdf[0]
        img = page.render(scale=dpi / 72).to_pil().convert("RGB")
        texts = []
        for i in range(len(pdf)):
            tp = pdf[i].get_textpage()
            texts.append(tp.get_text_range())
        return img, "\n".join(texts)
    finally:
        pdf.close()


def _digits(s: str) -> str:
    return re.sub(r"[^0-9.]", "", s)


def text_has(text: str, needle: str, numeric: bool = False) -> bool:
    if numeric:
        hay = re.sub(r"[,\s ₹]", "", text)
        return re.sub(r"[,\s₹]", "", needle) in hay
    norm = lambda s: re.sub(r"\s+", " ", s).strip().casefold()  # noqa: E731
    return norm(needle) in norm(text)


# ------------------------------------------------------------------ questions

def _money(paise: int) -> dict:
    return {"type": "number", "value": round(paise / 100, 2), "display": gst.format_paise(paise, "western")}


def stripe_questions(inv: dict, final, cmp: dict) -> list[dict]:
    """Question specs using only fields Stripe prints. Each has must_appear strings."""
    s = cmp["stripe"]
    lines = inv["items"]
    qs = [
        {"template_id": "q_invoice_no", "tier": "extract", "question": "What is the invoice number?",
         "answer": {"type": "text", "value": _g(final, "number")}, "required_fields": ["stripe.number"],
         "must_appear": [(_g(final, "number"), False)]},
        {"template_id": "q_buyer_name", "tier": "extract",
         "question": "What is the name of the customer (bill to) on this invoice?",
         "answer": {"type": "text", "value": inv["buyer"]["name"]}, "required_fields": ["buyer.name"],
         "must_appear": [(inv["buyer"]["name"], False)]},
        {"template_id": "q_subtotal", "tier": "extract",
         "question": "What is the subtotal (before tax) on this invoice? Answer with the number only.",
         "answer": _money(s["subtotal"]), "required_fields": ["stripe.subtotal"],
         "must_appear": [(gst.format_paise(s["subtotal"], "western"), True)]},
        {"template_id": "q_amount_due", "tier": "extract",
         "question": "What is the amount due on this invoice? Answer with the number only.",
         "answer": _money(s["amount_due"]), "required_fields": ["stripe.amount_due"],
         "must_appear": [(gst.format_paise(s["amount_due"], "western"), True)]},
        {"template_id": "q_total_tax", "tier": "compute",
         "question": "What is the total tax charged on this invoice (sum of all tax lines)? Answer with the number only.",
         "answer": _money(s["tax"]), "required_fields": ["stripe.total_taxes"],
         "must_appear": [(gst.format_paise(a, "western"), True) for a in tax_components(final)]},
        {"template_id": "q_n_items", "tier": "compute", "question": "How many line items are on this invoice?",
         "answer": {"type": "number", "value": float(len(lines)), "display": str(len(lines))},
         "required_fields": ["items"],
         "must_appear": [(f"{it['description']} (HSN {it['hsn']})", False) for it in lines]},
    ]
    undiscounted = [it for it in lines if not it["discount_pct"]]
    descs = Counter(it["description"] for it in lines)
    if undiscounted:
        it = max(undiscounted, key=lambda x: (x["taxable"], x["sl"]))
        if descs[it["description"]] == 1:
            qs.append({"template_id": "q_line_qty", "tier": "lookup",
                       "question": f"What is the quantity of \"{it['description']}\"?",
                       "answer": {"type": "number", "value": float(it["qty"]), "display": str(it["qty"])},
                       "required_fields": [f"items.{it['sl'] - 1}.qty"],
                       "must_appear": [(f"{it['description']} (HSN {it['hsn']})", False)]})
    it = lines[(inv["seed"] % len(lines))]
    if descs[it["description"]] == 1:
        qs.append({"template_id": "q_line_amount", "tier": "lookup",
                   "question": f"What is the amount (before tax) for \"{it['description']}\"? Answer with the number only.",
                   "answer": _money(it["taxable"]), "required_fields": [f"items.{it['sl'] - 1}.taxable"],
                   "must_appear": [(gst.format_paise(it["taxable"], "western"), True)]})
    return qs


# ------------------------------------------------------------------ dataset

def _counts(items, key):
    c: dict[str, int] = {}
    for it in items:
        k = it["tier"] if key == "tier" else it["variant"][key]
        c[k] = c.get(k, 0) + 1
    return c


def build_stripe_dataset(seed: int, n_invoices: int, data_dir: str, client=None, pdf_fetcher=None,
                         regime: str = "gst2") -> dict:
    client = client or make_client()
    pdf_fetcher = pdf_fetcher or fetch_pdf
    rates = TaxRateCache(client)
    ds_id = f"ds_stripe_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}_s{seed}"
    ddir = store.datasets_root(data_dir) / ds_id
    (ddir / "images").mkdir(parents=True, exist_ok=True)
    (ddir / "pdfs").mkdir(exist_ok=True)
    config = {"source": "stripe", "seed": seed, "n_invoices": n_invoices, "layouts": ["stripe"],
              "langs": ["en"], "numfmts": ["western"], "damages": ["clean"], "regime": regime,
              "anomaly_rate": 0.0, "variants_per_invoice": 1, "include_abstain": False, "sweep": None}
    variant = {"layout": "stripe", "lang": "en", "numfmt": "western", "damage": "clean", "regime": regime}
    items, rejected, invoices, per_invoice = [], [], [], []
    gate = {"stripe_agree": [0, 0], "visible": [0, 0], "dual_calc": [0, 0]}
    for i in range(n_invoices):
        inv = generator.generate_invoice(seed * 1000 + i, regime=regime, anomaly=None)
        try:
            final = create_stripe_invoice(client, inv, rates)
        except StripeSourceError:
            raise
        except Exception as e:
            raise StripeSourceError(f"Stripe API error on {inv['invoice_id']}: {type(e).__name__}: {str(e)[:200]}")
        cmp = compare(inv, final)
        dual = dual_calc_ok(inv)
        pdf = pdf_fetcher(_g(final, "invoice_pdf"))
        img, text = rasterise(pdf)
        stem = f"{inv['invoice_id']}-stripe-en-western-clean"
        (ddir / "pdfs" / f"{stem}.pdf").write_bytes(pdf)
        img.save(ddir / "images" / f"{stem}.png", optimize=False)
        inv_rec = {**inv, "stripe": {"invoice": _g(final, "id"), "number": _g(final, "number"),
                                     "hosted_invoice_url": _g(final, "hosted_invoice_url"),
                                     "pdf": f"pdfs/{stem}.pdf", **cmp}}
        invoices.append(inv_rec)
        per_invoice.append({"invoice_id": inv["invoice_id"], "stripe_invoice": _g(final, "id"), **cmp,
                            "dual_calc": dual})
        for q in stripe_questions(inv, final, cmp):
            visible = all(n and text_has(text, n, numeric) for n, numeric in q.pop("must_appear"))
            checks = {"dual_calc": dual, "stripe_agree": cmp["stripe_agree"], "visible": visible,
                      "unique": True, "gstin": gst.gstin_is_valid(inv["buyer"]["gstin"])}
            item = {
                "item_id": f"{inv['invoice_id']}-{q['template_id']}-stripe-en-western-clean",
                "dataset_id": ds_id, "invoice_id": inv["invoice_id"],
                "group_id": f"{inv['invoice_id']}:{q['template_id']}",
                "template_id": q["template_id"], "tier": q["tier"], "question": q["question"],
                "answer": q["answer"], "variant": dict(variant), "image": f"images/{stem}.png",
                "required_fields": q["required_fields"], "anomaly": None,
                "difficulty": {"n_items": len(inv["items"]), "damage": "clean"},
                "validation": {"passed": all(checks.values()), "checks": checks},
                "source": "stripe",
            }
            for k in gate:
                gate[k][1] += 1
                gate[k][0] += bool(checks[k])
            if item["validation"]["passed"]:
                items.append(item)
            else:
                failed = [k for k, v in checks.items() if not v]
                rejected.append({**item, "reason": "failed gates: " + ",".join(failed)})

    with open(ddir / "items.jsonl", "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    with open(ddir / "rejected.jsonl", "w", encoding="utf-8") as f:
        for it in rejected:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    with open(ddir / "invoices.jsonl", "w", encoding="utf-8") as f:
        for inv in invoices:
            f.write(json.dumps(inv, ensure_ascii=False) + "\n")
    store.write_json(ddir / "config.json", config)
    validation = {
        "source": "stripe", "n_items": len(items), "n_rejected": len(rejected),
        "gates": {k: {"passed": v[0], "checked": v[1], "rate": round(v[0] / v[1], 4) if v[1] else None}
                  for k, v in gate.items()},
        "stripe": per_invoice,
        "notes": ("stripe_agree: subtotal exact; tax within 1 paisa per (line, tax rate) pair. "
                  "Discounted lines are sent as their taxable amount with qty x rate in the description."),
    }
    store.write_json(ddir / "validation.json", validation)
    h = hashlib.sha256((ddir / "items.jsonl").read_bytes()).hexdigest()
    manifest = {
        "dataset_id": ds_id, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": config, "source": "stripe", "n_items": len(items), "n_invoices": len(invoices),
        "n_rejected": len(rejected),
        "counts": {"by_tier": _counts(items, "tier"), "by_layout": _counts(items, "layout"),
                   "by_lang": _counts(items, "lang"), "by_numfmt": _counts(items, "numfmt"),
                   "by_damage": _counts(items, "damage")},
        "content_hash": h,
    }
    store.write_json(ddir / "manifest.json", manifest)
    return manifest
