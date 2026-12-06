# InvoiceLens — technical note

## 1. Problem
Vision-language models are being put to work on accounts-payable automation: reading supplier invoices,
claiming GST input-tax credit, and flagging fraud. Public visual benchmarks mostly use charts, natural images or
fixed document sets. They don't test the things an Indian AP clerk actually has to get right:

- reading paise-exact amounts in Indian digit grouping (1,23,456.78),
- telling intra-state CGST+SGST from inter-state IGST,
- noticing a GSTIN whose checksum is wrong, or a printed total that doesn't reconcile,
- saying "I can't see that" instead of inventing a value.

InvoiceLens is a factory for exactly these tasks, with machine-checkable answers.

## 2. Generation
`generator.generate_invoice(seed, ...)` is a pure function. The same arguments always give the same invoice.
- **Parties.** GSTINs are built from a state code, a PAN-shaped body and the official mod-36 check character.
  An `invalid_gstin` anomaly changes only the check character.
- **Lines.** Up to 7 lines drawn from an HSN catalogue, each with quantity, unit rate, discount and GST rate.
  Two slab regimes are supported: GST 2.0 (5/18/40) and legacy (5/12/18/28).
- **Arithmetic.** All money is integer paise. Tax is rounded half-up per line. CGST and SGST are each half the
  rate, rounded separately. The grand total is rounded to the rupee, with an explicit round-off line.
- **Anomalies.** These change only what is printed (`printed_items`, `printed_totals`); `true_totals` stays
  correct.
  - `total_mismatch`: the printed grand total is off by ₹10 to ₹1,000.
  - `invalid_gstin`: the seller GSTIN fails its checksum.
  - `wrong_tax_split`: IGST is charged on an intra-state supply, or CGST+SGST on an inter-state one.

**Rendering** (`render.py`, Pillow, deterministic). Three layouts:
- classic A4 tax invoice
- modern invoice with a coloured header band
- 80 mm thermal POS receipt

Each layout comes in English or English+Hindi, with Indian or western digit grouping. The renderer returns a
bounding box for every printed field (`items.3.rate`, `printed_totals.grand_total`, …).

**Damage** (`perturb.py`): clean, light, medium or heavy. It applies rotation (boxes are moved with the same
affine maths Pillow uses), blur, JPEG re-encoding, noise, stains, fold shadows and contrast changes. `occlude`
paints an ink blot, sticker or correction tape over one field for abstain questions.

## 3. Questions (25 templates, 5 tiers)
| tier | what it tests | examples |
|---|---|---|
| extract | reading one printed field | invoice no., date, GSTIN, grand total |
| lookup | finding a cell in the table | HSN / rate / qty / GST % of line *n* |
| compute | arithmetic and reasoning over fields | number of lines, most expensive line, tax on line *n*, taxable value excluding a line, is it intra-state |
| verify | judging whether the document is valid (tamper detection) | totals reconcile? GSTIN checksum valid? tax type correct for place of supply? |
| abstain | the answer is not visible | the same wording as an extract question, with the field occluded; fields absent from this invoice (PO no., e-way vehicle no.) |

Each question ends with a format instruction. Every invoice is rendered under several variants, and each
question is attached to all of them. A *group* is one invoice plus one question across variants; its correct
answer never changes.

## 4. Validation: why the answers can be trusted
Answers are **computed from the source data, never read from pixels**. Then each item must pass:

| gate | check |
|---|---|
| dual_calc | `calc_independent.py` recomputes every number. It uses Decimal arithmetic in rupees with its own GSTIN code, structured differently from the generator. Both calculators agreed on 300 seeds × 2 regimes in tests. |
| gstin | printed GSTIN checksum validity matches the intended anomaly. |
| visible | every field the answer depends on lies fully inside the final damaged image, is not under an occlusion, and is ≥ 9 px tall. |
| unique | argmax/argmin answers have a ≥ 5% winning margin; text answers are unambiguous on the page. |
| blind | a text-only majority baseline per template. Templates scoring > 60% without the image are flagged. Verify answers are balanced exactly 50/50 per template. |
| determinism | a full rebuild from `config.json` produces byte-identical JSONL and image SHA-256 hashes (219/219 files for a 40-invoice build). |

Items that fail any of the first four gates go to `rejected.jsonl` with a reason. Unit tests show each gate
rejecting crafted bad items. The generator is built to produce valid items, so the rejection rate on generated
data is 0.

**Blind-leak audit.** An early version let a text-only model answer every abstain question correctly, because
the wording itself revealed that the field was absent. We fixed it:
- 80% of abstain items now reuse the exact wording of answerable extract questions, with the field occluded.
- The absent-field questions are also asked on invoices where the field *does* exist.

Across all items sharing an abstain wording, a refuse-on-wording strategy now scores ~0.41 (the abstain share),
down from 1.0. The GST-rate lookup has a small answer space (only a few slabs), so its blind baseline is high
(~0.55–0.8 depending on sample). It is reported per template so model scores can be read against it.

**Baselines.**
- `oracle` answers from ground truth and scores 100%, which validates parsing and scoring end to end.
- `blind` sees no image and quantifies how much can be guessed from text.
- `mock` is a labelled simulator, used only to demo the UI.

**Stripe as an independent renderer and calculator** (optional, test mode). The same invoice is created in Stripe
test mode:
- a customer with an `in_gst` tax ID
- INR line items with CGST/SGST or IGST tax rates
- finalized, never sent

Stripe's subtotal must match ours exactly; it did on 4/4 invoices. Its tax may differ by at most 1 paisa per
(line, tax rate) pair. We observed −1 paisa on 2 of 4 invoices: Stripe split an odd paisa as CGST ₹49.69 /
SGST ₹49.68, while we round each half separately (₹49.69 / ₹49.69). That is a real rounding-convention
difference, and the gate makes it explicit instead of hiding it. The Stripe PDF is rasterised as the task image,
and its text layer confirms every answer string is printed.

## 5. Scoring and metrics
**Parsing.** The scorer handles:
- currency prefixes (₹ / Rs. / INR), Indian and western grouping, and the `/-` suffix
- yes/no in English and Hindi
- dates as DD-MM-YYYY, ISO, or "12 Jul 2026"
- GSTINs, compared exactly after normalisation

`CANNOT_DETERMINE`, or a phrase such as "not visible", counts as abstaining.

**Metrics.**
- **Accuracy:** overall, with a Wilson 95% CI, broken down by tier, layout, language, number format and damage,
  plus a tier × damage heatmap.
- **Consistency:** the share of groups where every variant gets the same, correct answer.
- **Abstention:** the correct-abstain rate and the hallucination rate on unanswerable items.
- **Tamper:** the detection rate on tampered invoices and the false-alarm rate on clean ones.

Truncated or failed API calls are counted as errors and reported separately. They are never silently scored as
wrong answers; reasoning models such as Muse Spark can spend their whole token budget thinking.

## 6. Engineering
**Backend.** FastAPI on Python 3.12 with the `invoicelens` package; 131 pytest tests. Runs execute in the
background with a thread pool, can resume, and support stratified `limit` sampling that keeps whole groups
together.

**Frontend.** Vite + React + TypeScript dashboard with six views: Overview, Factory, Dataset explorer, Evaluate,
Compare, Stripe. The design direction is "security paper", modelled on Indian cheque and stamp paper.

**Deployment.** `docker compose up --build` starts the backend on :8000 and nginx with the SPA on :8080. On first
boot it builds a demo dataset and baseline runs.

**Determinism caveat.** Images are byte-identical within one environment. macOS and the Debian container use
different system fonts, so hashes differ between them. Item JSON and answers are identical everywhere.

## 7. Limitations and next steps
- Invoices are synthetic. Next steps:
  - handwritten and phone-photo styles
  - e-way bills and credit notes
  - more Indian languages (Tamil, Bengali)
- Pillow without libraqm can't shape complex Devanagari conjuncts, so the labels are chosen to avoid them.
- Adaptive hard-case search: generate new items near each model's failure boundary, for example the line count
  or damage level where accuracy falls below 50%.
