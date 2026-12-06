"""Stripe source tests - fully mocked, no network."""
import io
import json

import pytest

from invoicelens import generator, gst, scoring, store, stripe_source as ss


# ----------------------------------------------------------------- fakes

class _NS:
    def __init__(self, **fns):
        self.__dict__.update(fns)


class FakeStripe:
    """Mimics client.v1.* for the calls stripe_source makes; computes tax like Stripe
    (per line per rate, rounded half-up to the paisa)."""

    def __init__(self, tax_bias=0):
        self.calls = []
        self.tax_rates, self.customers, self.invoices, self.items = {}, {}, {}, []
        self.tax_bias = tax_bias
        self.v1 = _NS(
            tax_rates=_NS(list=self._tr_list, create=self._tr_create),
            customers=_NS(create=self._cust_create),
            invoices=_NS(create=self._inv_create, finalize_invoice=self._finalize, retrieve=self._retrieve,
                         send_invoice=self._forbidden, pay=self._forbidden),
            invoice_items=_NS(create=self._ii_create),
        )

    def _forbidden(self, *a, **k):
        raise AssertionError("must never send or pay")

    def _tr_list(self, params=None):
        self.calls.append(("tax_rates.list", params))
        return {"data": list(self.tax_rates.values())}

    def _tr_create(self, params=None):
        self.calls.append(("tax_rates.create", params))
        assert params["inclusive"] is False and params["jurisdiction"] == "IN"
        assert params["metadata"]["invoicelens"] == "1"
        tid = f"txr_{len(self.tax_rates)}"
        self.tax_rates[tid] = {"id": tid, **params}
        return self.tax_rates[tid]

    def _cust_create(self, params=None):
        self.calls.append(("customers.create", params))
        assert params["tax_id_data"][0]["type"] == "in_gst"
        cid = f"cus_{len(self.customers)}"
        self.customers[cid] = {"id": cid, **params}
        return self.customers[cid]

    def _inv_create(self, params=None):
        self.calls.append(("invoices.create", params))
        assert params["collection_method"] == "send_invoice" and params["auto_advance"] is False
        assert params["currency"] == "inr" and params["metadata"]["invoicelens"] == "1"
        iid = f"in_{len(self.invoices)}"
        self.invoices[iid] = {"id": iid, "status": "draft", **params}
        return self.invoices[iid]

    def _ii_create(self, params=None):
        self.calls.append(("invoice_items.create", params))
        assert params["currency"] == "inr"
        assert ("amount" in params) != ("unit_amount_decimal" in params)
        self.items.append(params)
        return {"id": f"ii_{len(self.items)}", **params}

    def _finalize(self, iid, params=None):
        self.calls.append(("finalize", iid))
        inv = self.invoices[iid]
        lines = [p for p in self.items if p["invoice"] == iid]
        sub, taxes = 0, []
        for p in lines:
            amt = p["amount"] if "amount" in p else p["quantity"] * int(p["unit_amount_decimal"])
            sub += amt
            for tid in p["tax_rates"]:
                pct = self.tax_rates[tid]["percentage"]
                taxes.append({"amount": gst.round_half_up_div(int(round(amt * pct * 100)), 10000),
                              "tax_rate_details": {"tax_rate": tid}})
        if self.tax_bias and taxes:
            taxes[0]["amount"] += self.tax_bias
        tax = sum(t["amount"] for t in taxes)
        n = len(self.invoices)
        inv.update(status="open", subtotal=sub, total=sub + tax, total_excluding_tax=sub, amount_due=sub + tax,
                   total_taxes=taxes, number=f"ABCD{n:04d}-0001", invoice_pdf=f"https://pay.stripe.test/{iid}.pdf",
                   hosted_invoice_url=f"https://invoice.stripe.test/{iid}")
        return inv

    def _retrieve(self, iid):
        return self.invoices[iid]


def make_pdf_fetcher(fake: FakeStripe):
    """Render a text-layer PDF (matplotlib, Type42 fonts) resembling Stripe's layout."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    def fetch(url):
        iid = url.rsplit("/", 1)[1][:-4]
        inv = fake.invoices[iid]
        cust = fake.customers[inv["customer"]]
        rows = [f"Invoice number {inv['number']}", f"Bill to {cust['name']}"]
        for p in fake.items:
            if p["invoice"] != iid:
                continue
            amt = p["amount"] if "amount" in p else p["quantity"] * int(p["unit_amount_decimal"])
            qty = p.get("quantity", 1)
            rows.append(f"{p['description']}  {qty}  Rs {gst.format_paise(amt, 'western')}")
        rows.append(f"Subtotal Rs {gst.format_paise(inv['subtotal'], 'western')}")
        agg = {}
        for t in inv["total_taxes"]:
            agg[t["tax_rate_details"]["tax_rate"]] = agg.get(t["tax_rate_details"]["tax_rate"], 0) + t["amount"]
        for tid, a in agg.items():
            rows.append(f"{fake.tax_rates[tid]['display_name']} Rs {gst.format_paise(a, 'western')}")
        rows.append(f"Total Rs {gst.format_paise(inv['total'], 'western')}")
        rows.append(f"Amount due Rs {gst.format_paise(inv['amount_due'], 'western')}")
        with matplotlib.rc_context({"pdf.fonttype": 42}):
            fig = plt.figure(figsize=(8.27, 11.69))
            for k, r in enumerate(rows):
                fig.text(0.05, 0.95 - k * 0.035, r, fontsize=8)
            buf = io.BytesIO()
            fig.savefig(buf, format="pdf")
            plt.close(fig)
        return buf.getvalue()
    return fetch


# ----------------------------------------------------------------- tests

@pytest.mark.parametrize("key,ok", [(None, False), ("sk_live_abc", False), ("pk_test_abc", False),
                                    ("sk_test_abc", True), ("rk_test_abc", True)])
def test_status_test_mode_only(monkeypatch, key, ok):
    if key is None:
        monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    else:
        monkeypatch.setenv("STRIPE_SECRET_KEY", key)
    st = ss.status()
    assert st["configured"] is ok and st["test_mode"] is ok
    assert "abc" not in json.dumps(st)  # never echo the key
    if not ok:
        with pytest.raises(ss.StripeNotConfigured) as ei:
            ss.make_client()
        assert "abc" not in str(ei.value)


def test_make_client_test_key(monkeypatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_123")
    c = ss.make_client()
    assert hasattr(c, "v1") and hasattr(c.v1, "invoices")


def test_line_params_discount_handling():
    inv = generator.generate_invoice(3, n_items=6)
    for it in inv["items"]:
        p = ss.line_params(it, "cus", "in", ["t"])
        if it["discount_pct"]:
            assert p["amount"] == it["taxable"] and "quantity" not in p
            assert f"less {it['discount_pct']}% discount" in p["description"]
        else:
            assert p["quantity"] == it["qty"] and p["unit_amount_decimal"] == str(it["rate"])
            assert p["quantity"] * int(p["unit_amount_decimal"]) == it["taxable"]


def test_tax_specs():
    item = {"gst_rate": 18}
    assert ss.line_tax_specs(item, True) == [("CGST", 9), ("SGST", 9)]
    assert ss.line_tax_specs(item, False) == [("IGST", 18)]
    assert ss.line_tax_specs({"gst_rate": 5}, True) == [("CGST", 2.5), ("SGST", 2.5)]


def test_compare_tolerance():
    inv = generator.generate_invoice(11, n_items=3, intra=True)
    tt = inv["true_totals"]
    base = {"subtotal": tt["taxable"], "total": tt["exact_total"], "amount_due": tt["exact_total"],
            "total_taxes": [{"amount": tt["total_tax"]}]}
    assert ss.compare(inv, base)["stripe_agree"]
    near = dict(base, total_taxes=[{"amount": tt["total_tax"] + 6}])  # 3 lines x 2 rates
    assert ss.compare(inv, near)["stripe_agree"]
    far = dict(base, total_taxes=[{"amount": tt["total_tax"] + 7}])
    c = ss.compare(inv, far)
    assert not c["stripe_agree"] and c["diff_paise"]["tax"] == 7
    off_sub = dict(base, subtotal=tt["taxable"] + 1)
    assert not ss.compare(inv, off_sub)["stripe_agree"]


def test_build_dataset_mocked(tmp_path):
    fake = FakeStripe()
    m = ss.build_stripe_dataset(5, 3, str(tmp_path), client=fake, pdf_fetcher=make_pdf_fetcher(fake))
    ds = m["dataset_id"]
    assert m["source"] == "stripe" and m["n_invoices"] == 3
    assert m["n_items"] > 0 and m["counts"]["by_layout"] == {"stripe": m["n_items"]}
    items = store.load_items(ds, tmp_path)
    assert len(items) == m["n_items"]
    val = store.load_validation(ds, tmp_path)
    assert val["gates"]["stripe_agree"]["rate"] == 1.0
    assert val["gates"]["visible"]["rate"] == 1.0, store.read_jsonl(store.dataset_dir(ds, tmp_path) / "rejected.jsonl")
    for it in items:
        assert it["variant"]["layout"] == "stripe"
        assert (store.dataset_dir(ds, tmp_path) / it["image"]).exists()
        assert it["validation"]["passed"]
        # ground truth is scoreable by our own scorer (oracle-style)
        from invoicelens.models import format_answer
        assert scoring.score(it, format_answer(it))["correct"], it
    tiers = {it["tier"] for it in items}
    assert {"extract", "lookup", "compute"} <= tiers
    # tax rates were reused across invoices, never sent/paid
    names = [c for c in fake.calls if c[0] == "tax_rates.create"]
    assert len(names) == len({(p["display_name"], p["percentage"]) for _, p in names})
    assert not any(c[0] in ("send", "pay") for c in fake.calls)
    assert all(inv["status"] == "open" for inv in fake.invoices.values())
    from PIL import Image
    im = Image.open(store.dataset_dir(ds, tmp_path) / items[0]["image"])
    assert im.width > 1000  # ~150 dpi A4


def test_build_dataset_rejects_on_disagreement(tmp_path):
    fake = FakeStripe(tax_bias=500)  # Stripe tax off by Rs 5 -> gate fails
    m = ss.build_stripe_dataset(5, 1, str(tmp_path), client=fake, pdf_fetcher=make_pdf_fetcher(fake))
    assert m["n_items"] == 0 and m["n_rejected"] > 0
    rej = store.read_jsonl(store.dataset_dir(m["dataset_id"], tmp_path) / "rejected.jsonl")
    assert all("stripe_agree" in r["reason"] for r in rej)


def test_api_stripe_endpoints(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from invoicelens import api
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_nope")
    c = TestClient(api.app)
    assert c.get("/api/stripe/status").json()["configured"] is False
    r = c.post("/api/stripe/datasets", json={"seed": 1, "n_invoices": 1})
    assert r.status_code == 400 and "nope" not in r.text
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_ok")
    fake = FakeStripe()
    monkeypatch.setattr(ss, "make_client", lambda: fake)
    monkeypatch.setattr(ss, "fetch_pdf", make_pdf_fetcher(fake))
    r = c.post("/api/stripe/datasets", json={"seed": 2, "n_invoices": 1})
    assert r.status_code == 200, r.text
    ds = r.json()["dataset_id"]
    assert c.get(f"/api/datasets/{ds}/items").json()["total"] > 0
