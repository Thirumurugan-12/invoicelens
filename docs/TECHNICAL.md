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
| blind | a text-only majority baseline per template. Templates scoring > 60% without the image are flagged. Invoice verify answers are balanced exactly 50/50 per template; chart verify items are balanced across the dataset (±1 group in small sets). |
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

**Independent verification.** The generator and `calc_independent.py` were written separately and share no
arithmetic code: the generator works in integer paise, the checker in Decimal rupees with its own GSTIN checksum
and its own CGST/SGST-vs-IGST logic. An item survives only if both produce the same answer to the paisa, so a bug
in one calculator surfaces as a `dual_calc` rejection instead of a wrong label. The remaining gates close the
other ways a "correct" answer could still be unfair: `visible` checks the evidence is actually on the damaged
page, `unique` rules out ties, `blind` catches questions answerable from wording alone, and `determinism` proves
the whole dataset is reproducible from its config.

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
**Backend.** FastAPI on Python 3.12 with the `invoicelens` package; 180 pytest tests (log: `docs/validation/pytest.log`). Runs execute in the
background with a thread pool, can resume, and support stratified `limit` sampling that keeps whole groups
together.

**Frontend.** Vite + React + TypeScript dashboard with five views: Overview, Factory, Dataset explorer, Evaluate,
and Compare. The design direction is "security paper", modelled on Indian cheque and stamp paper.

**Deployment.** `docker compose up --build` starts the backend on :8000 and nginx with the SPA on :8080. On first
boot it builds a demo dataset and baseline runs.

**Determinism caveat.** Images are byte-identical within one environment. macOS and the Debian container use
different system fonts, so hashes differ between them. Item JSON and answers are identical everywhere.

## 7. Results (live models)
The full table is in the README.

| run | accuracy | made up a value on a hidden field | invalid-GSTIN caught | consistency |
|---|---|---|---|---|
| Muse Spark, stress set (466) | 98.1% | 0% | 90% | 96.8% |
| Gemini 3 Flash (Vertex AI), stress set (466) | 96.4% | 8.3% | 70% | 94.1% |
| Muse Spark, demo set (381) | 99.5% | 0% | 67% (2 checksum items ran out of reasoning budget) | 99.2% |
| Muse Spark, chart set (410) | 96.6% | 6.3% | — (chart tamper caught 100%) | 90.7% |
| Gemini 3 Flash, chart set (410) | 97.8% | 3.8% | — (chart tamper caught 90%) | 93.7% |
| blind baseline, stress set | 37.6% | | | |
| oracle, stress set | 100% | 0% | 100% | 100% |

**Findings:**
- Gemini makes up values for hidden fields.
- Both models confuse GSTIN characters under damage: S/5, B/8, O/0.
- Validating a checksum is the hardest tamper type for both.
- Gemini is less accurate on Indian lakh grouping than on western grouping.

Per-item results for every run are in `docs/results/*.results.jsonl`, and run metrics are in `docs/results/*.json`.

## 8. Limitations and next steps
- Invoices are synthetic. Next steps:
  - handwritten and phone-photo styles
  - e-way bills and credit notes
  - more Indian languages (Tamil, Bengali)
- Pillow without libraqm can't shape complex Devanagari conjuncts, so the labels are chosen to avoid them.
- Adaptive hard-case search: generate new items near each model's failure boundary, for example the line count
  or damage level where accuracy falls below 50%.

## 9. Tools, models and reused components

**Validation evidence** lives in [`docs/validation/`](validation/):
- [`mutation_report.md`](validation/mutation_report.md) / [`.json`](validation/mutation_report.json): gate and
  scorer mutation testing (`python -m invoicelens mutate samples/datasets/<id> --n 200`). 25 corruption
  operators over 200 accepted items; 2147/2147 non-equivalent gate mutants killed; 11/11 broken scorers exposed
  by the oracle / blind / abstain-all / minimal-wrong / within-tolerance baselines. Two trust-boundary probes
  (undeclared template dependency, source edited after rendering) are reported separately: the gates do not
  see them by design. `tests/test_mutation.py` asserts a kill rate of at least 95 % on a 60-item sample.
- [`validation_summary.md`](validation/validation_summary.md): gate pass/reject counts and run metrics
  (oracle, blind, Muse Spark, Gemini).
- [`pytest.log`](validation/pytest.log): the full suite, and [`determinism.log`](validation/determinism.log):
  a full rebuild of the committed samples, byte-identical (94/94 files).
- [`manual_fixes.md`](validation/manual_fixes.md): documented fixes, including one gate gap found by mutation
  testing. Text answers' `display`/`aliases` were accepted by the scorer but never checked. `dual_calc` now
  rejects a label that names another answer option (`validate.check_labels`).

**AI coding agent.** InvoiceLens was built with **Claude Code** (Anthropic) as the AI coding agent, using
subagents for parallel work (backend pipeline, frontend, evaluation, validation evidence). The team directed
the design and made the product decisions, such as removing Stripe.

**Models evaluated** (the subjects of the benchmark; neither model is used to generate or label data):
| model | id | access |
|---|---|---|
| Meta Muse Spark | `muse-spark-1.1` | Meta Model API (OpenAI-compatible chat completions), `max_tokens` 4096, temperature 0 |
| Google Gemini 3 Flash | `gemini-3-flash-preview` | Vertex AI `generateContent` (gcloud / Application Default Credentials), temperature 0 |

The baselines `oracle`, `blind` and `mock` are deterministic code, not models. `mock` is labelled as simulated
and used only to demo the UI.

**Libraries.**
- Backend: Python 3.12, FastAPI, uvicorn, pydantic, Pillow (invoice rendering and damage), matplotlib (chart
  rendering), numpy, requests, httpx (test client), google-auth (Vertex AI tokens), pytest.
- Frontend: React, Vite, TypeScript.
- Deployment: Docker / docker compose, nginx.

**Fonts.**
- Invoices: system fonts with fallbacks, DejaVu Sans and Noto Sans / Noto Sans Mono / Noto Sans Devanagari in the
  container; Arial, Helvetica and Menlo on macOS.
- Charts: DejaVu Sans, bundled with matplotlib.
- Dashboard: Spectral and IBM Plex Sans / Mono, self-hosted woff2, SIL Open Font License.

**Data.** No third-party datasets. Every invoice, chart, image and label is generated by our code from a seed.
The HSN catalogue, party names and addresses are small hand-written tables in `gst.py`.

**Reused components.**
- Published algorithms: the GSTIN mod-36 check character and the standard Indian GST rules (CGST+SGST for
  intra-state, IGST for inter-state, rupee round-off).
- Library primitives: Pillow's affine rotation, used so that boxes move with the pixels, and matplotlib's
  renderer extents, used for chart bounding boxes.
- No code was copied from other benchmark projects.

**Core assumptions.**
- **Synthetic data.** Invoices and charts are synthetic, with realistic layout, arithmetic and damage. They do
  not reproduce any real supplier or document.
- **Illustrative GST rates.** Slab assignments per HSN code (GST 2.0: 5/18/40; legacy: 5/12/18/28) are
  plausible, not a legal reference. Answers depend only on the printed rate, so a mis-assigned slab cannot make a
  label wrong.
- **Determinism scope.** Item JSON and answers are identical on every machine. Image bytes are identical within
  one environment (OS + font set + library versions). macOS and the Debian container produce different but
  internally reproducible hashes.
- **Ground truth comes from source data, not pixels.** The gates check the answer against an independent
  recomputation from the source, and check that its evidence boxes are visible. They do not OCR the image. The
  renderer is the single writer of printed fields, which ties the image to the source (see the trust-boundary
  probes in the mutation report).
