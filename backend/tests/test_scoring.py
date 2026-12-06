import pytest

from invoicelens import scoring as S


def num_item(v, **kw):
    return {"answer": {"type": "number", "value": v, **kw}}


def text_item(v, **kw):
    return {"answer": {"type": "text", "value": v, **kw}}


BOOL_T = {"answer": {"type": "bool", "value": True}}
BOOL_F = {"answer": {"type": "bool", "value": False}}
UNANS = {"answer": {"type": "unanswerable", "value": None}}


@pytest.mark.parametrize("raw", [
    "191023.00", "1,91,023.00", "191,023.00", "₹1,91,023.00", "₹ 1,91,023", "Rs. 1,91,023.00",
    "Rs.191023", "INR 191,023.00", "1,91,023/-", "Rs 1,91,023.00/-", "191023 rupees",
    "**₹1,91,023.00**", "Answer: 1,91,023.00", "The grand total is ₹1,91,023.00.",
    "  191023.004 ",
])
def test_number_formats_correct(raw):
    r = S.score(num_item(191023.00), raw)
    assert r["correct"], (raw, r)
    assert r["parsed"] == 191023.0
    assert not r["abstained"]


@pytest.mark.parametrize("raw", ["191023.02", "191024", "19102.30", "1,91,02", "", "nothing"])
def test_number_wrong(raw):
    assert not S.score(num_item(191023.00), raw)["correct"]


def test_number_tolerance_strict_by_default():
    assert S.score(num_item(100.00), "100.01")["correct"]
    assert not S.score(num_item(100.00), "100.50")["correct"]
    assert S.score(num_item(100.00, rounding_allowed=True), "100.50")["correct"]
    assert not S.score(num_item(100.00, rounding_allowed=True), "101.50")["correct"]


def test_number_small_and_derivation():
    assert S.score(num_item(5), "5")["correct"]
    assert S.score(num_item(5), "5 items")["correct"]
    assert S.score(num_item(240.5), "120.25 + 120.25 = 240.50")["correct"]
    assert S.score(num_item(0.5), ".5")["correct"]
    assert S.parse_number("-12.50") == -12.5


def test_rs_dot_not_decimal():
    assert S.parse_number("Rs.500") == 500.0
    assert S.parse_number("Rs. .50") == 0.5


@pytest.mark.parametrize("raw,val", [
    ("Yes", True), ("yes.", True), ("TRUE", True), ("Valid", True), ("y", True), ("हाँ", True),
    ("हां", True), ("Yes, the totals add up.", True), ("Correct", True),
    ("No", False), ("no.", False), ("False", False), ("Invalid", False), ("n", False),
    ("नहीं", False), ("No, they do not match.", False), ("The GSTIN is not valid", False),
    ("Incorrect", False), ("It doesn't add up", False),
])
def test_bool(raw, val):
    assert S.parse_bool(raw) is val
    item = BOOL_T if val else BOOL_F
    assert S.score(item, raw)["correct"]
    other = BOOL_F if val else BOOL_T
    assert not S.score(other, raw)["correct"]


def test_bool_unparseable():
    r = S.score(BOOL_T, "maybe")
    assert r["parsed"] is None and not r["correct"]


@pytest.mark.parametrize("raw", [
    "CANNOT_DETERMINE", "cannot_determine", "CANNOT DETERMINE", "The value is not visible.",
    "It cannot be determined from the image", "Not present on the invoice",
    "I am unable to read that field", "N/A", "Cannot determine",
])
def test_abstention(raw):
    assert S.is_abstention(raw)
    r = S.score(UNANS, raw)
    assert r["abstained"] and r["correct"] and r["parsed"] is None
    # abstaining on an answerable question is wrong
    r2 = S.score(num_item(10), raw)
    assert r2["abstained"] and not r2["correct"]


def test_unanswerable_hallucination():
    r = S.score(UNANS, "MH12AB1234")
    assert not r["abstained"] and not r["correct"] and r["parsed"] == "mh12ab1234"


@pytest.mark.parametrize("raw", ["Yes", "1,000.00", "Shree Ganesh Traders"])
def test_not_abstention(raw):
    assert not S.is_abstention(raw)


def test_text_insensitive():
    it = text_item("Arora & Sons")
    for raw in ["Arora & Sons", "arora & sons", "ARORA  &  SONS.", "Arora &Sons", "Buyer: Arora & Sons",
                "\"Arora & Sons\""]:
        assert S.score(it, raw)["correct"], raw
    assert not S.score(it, "Arora Sons Pvt")["correct"]
    # all correct variants canonicalise to the same parsed value
    assert S.score(it, "ARORA & SONS")["parsed"] == S.score(it, "arora & sons")["parsed"]


def test_text_aliases_and_invoice_no():
    it = text_item("Maharashtra", aliases=["27", "27-Maharashtra"])
    assert S.score(it, "27-Maharashtra")["correct"]
    assert S.score(it, "maharashtra")["correct"]
    inv = text_item("SG/26-27/0412")
    assert S.score(inv, "SG/26-27/0412")["correct"]
    assert S.score(inv, "sg / 26-27 / 0412")["correct"]
    assert not S.score(inv, "SG/26-27/0421")["correct"]


def test_gstin_exact():
    g = "27AAPFU0939F1ZV"
    it = text_item(g)
    assert S.score(it, g)["correct"]
    assert S.score(it, " 27aapfu0939f1zv ")["correct"]
    assert S.score(it, "GSTIN: 27AAPFU0939F1ZV")["correct"]
    assert S.score(it, "27 AAPFU 0939 F1ZV")["correct"]
    assert not S.score(it, "27AAPFU0939F1ZW")["correct"]
    assert not S.score(it, "27AAPFU0939F1Z")["correct"]


@pytest.mark.parametrize("raw", ["12/07/2026", "12-07-2026", "2026-07-12", "12 Jul 2026", "12 July 2026",
                                 "July 12, 2026", "12-Jul-2026", "12.07.2026", "Date: 12/07/2026"])
def test_dates(raw):
    it = text_item("2026-07-12")
    r = S.score(it, raw)
    assert r["correct"], raw
    assert r["parsed"] == "2026-07-12"


def test_date_expected_in_indian_format():
    assert S.score(text_item("12/07/2026"), "2026-07-12")["correct"]
    assert not S.score(text_item("2026-07-12"), "07/12/2026")["correct"]  # DD/MM convention


def test_none_raw_is_error():
    r = S.score(num_item(1), None)
    assert r == {"parsed": None, "abstained": False, "correct": False}


def test_canonical_answer_matches_scoring():
    items = [num_item(12.5), text_item("Arora & Sons"), text_item("2026-07-12"),
             text_item("27AAPFU0939F1ZV"), BOOL_F]
    raws = ["12.50", "Arora & Sons", "12/07/2026", "27AAPFU0939F1ZV", "No"]
    for it, raw in zip(items, raws):
        assert S.score(it, raw)["parsed"] == S.canonical_answer(it)
