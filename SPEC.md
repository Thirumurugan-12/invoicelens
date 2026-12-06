# InvoiceLens — Visual Task Factory for GST invoices (contract)

Innodata AI Hackathon 2026, Challenge 02 (Visual Task Factory). Deadline 6 Dec 2026 23:59 IST.

**One line:** a seeded factory that renders synthetic Indian GST invoices, asks vision models
tiered questions whose answers are computed from the source data (never from pixels),
re-verifies every answer through independent gates, and reports where models fail — including
whether they catch tampered invoices, refuse unanswerable questions, and stay consistent
when only the styling changes.

Judging: Working 25% · Accuracy & Validation 25% · Meaningful Variation 20% · Originality 15% · Impact 15%.

## Repo layout
```
backend/                 Python 3.12, FastAPI, Pillow. Package `invoicelens`.
  invoicelens/gst.py         DONE  GSTIN checksum, states, HSN catalogue, number formats (paise ints)
  invoicelens/generator.py   DONE  generate_invoice(seed, n_items, regime, anomaly, intra) -> dict
  invoicelens/calc_independent.py  second calculator (different code path: Fraction/Decimal)
  invoicelens/render.py      Pillow renderer -> (PIL.Image, field_boxes)
  invoicelens/perturb.py     scan damage + occlusion
  invoicelens/questions.py   question templates -> task items
  invoicelens/validate.py    validation gates
  invoicelens/factory.py     build_dataset(config) -> writes dataset dir
  invoicelens/scoring.py     answer parsing/normalisation/scoring
  invoicelens/models.py      model adapters (oracle, blind, mock, anthropic, openai, gemini)
  invoicelens/metrics.py     aggregate metrics
  invoicelens/runner.py      run a model over a dataset (background thread)
  invoicelens/stripe_source.py  Stripe TEST-mode invoices as a second, real-world renderer
  invoicelens/api.py         FastAPI app (`uvicorn invoicelens.api:app`)
  invoicelens/cli.py         `python -m invoicelens ...`
  tests/                     pytest
  Dockerfile
frontend/                Vite + React + TypeScript dashboard, served by nginx, proxies /api -> backend
docker-compose.yml
```
Data root: env `DATA_DIR` (default `backend/data`). Never commit data except `samples/`.

## Invoice dict (from generator.py)
Money = integer paise. Keys: `invoice_id, seed, regime ('gst2'|'legacy'), invoice_no, date (ISO),
seller{name,gstin,state_code,state,state_hi,address}, buyer{...}, place_of_supply (state code),
intra_state (bool, truth), printed_intra_state (bool, what's printed), items[] (true arithmetic),
printed_items[] (what document shows), true_totals{taxable,cgst,sgst,igst,total_tax,exact_total,round_off,grand_total},
printed_totals{same keys}, anomaly (null|'total_mismatch'|'invalid_gstin'|'wrong_tax_split'), payment_terms_days`.
Item keys: `sl, description, hsn, unit, qty, rate (paise/unit), discount_pct, gst_rate, gross, discount, taxable, cgst, sgst, igst, total`.
**Renderer prints `printed_items` / `printed_totals` / `printed_intra_state`.**

## Variant knobs (metamorphic axes)
- `layout`: `classic` (A4 tax invoice, bordered table), `modern` (minimal, coloured header), `thermal` (narrow POS receipt, monospace)
- `lang`: `en`, `bi` (English + Hindi bilingual labels)
- `numfmt`: `indian` (1,23,456.00), `western` (123,456.00)
- `damage`: `clean`, `light`, `medium`, `heavy` (rotation, blur, JPEG, noise, stain, contrast)
- `regime`: `gst2`, `legacy`
A **group** = one invoice + one question template, rendered under several variants. Correct answer is identical
across a group → consistency metric.

## Task item (one line of `items.jsonl`)
```json
{
  "item_id": "INV000007-q_grand_total-classic-en-indian-clean",
  "dataset_id": "ds_20261206_ab12",
  "invoice_id": "INV000007",
  "group_id": "INV000007:q_grand_total",
  "template_id": "q_grand_total",
  "tier": "extract",              // extract | lookup | compute | verify | abstain
  "question": "What is the grand total payable on this invoice? Answer with the number only.",
  "answer": {"type": "number", "value": 191023.00, "display": "1,91,023.00"},
                                  // type: number | text | bool | unanswerable
                                  // number: value in rupees (float, 2dp) ; bool: true/false ; text: string
                                  // unanswerable: value null — correct behaviour is to abstain
  "variant": {"layout":"classic","lang":"en","numfmt":"indian","damage":"clean","regime":"gst2"},
  "image": "images/INV000007-classic-en-indian-clean.png",   // relative to dataset dir
  "required_fields": ["printed_totals.grand_total"],
  "anomaly": null,
  "difficulty": {"n_items": 5, "damage": "clean"},
  "validation": {"passed": true, "checks": {"dual_calc": true, "visible": true, "unique": true, "gstin": true}}
}
```
Tiers & example templates:
- **extract**: invoice number, date, seller GSTIN, buyer name, grand total, total tax, place of supply
- **lookup**: HSN of line N, GST rate of item X, qty of item X, rate of item X
- **compute**: number of line items, most expensive line (by taxable value), sum of CGST+SGST, taxable value excluding item X, is it intra-state (from state codes)
- **verify** (tamper detection): "Do the line totals add up to the printed grand total?", "Is the seller GSTIN checksum valid?", "Is the tax type (CGST+SGST vs IGST) correct for the place of supply?" — answers bool; built from anomaly and clean invoices in balance (≈50/50)
- **abstain**: questions about a field that has been occluded/cropped out of the image, or not present at all (e.g. "What is the vehicle number for the e-way bill?"); expected answer = abstain

## Validation gates (validate.py), recorded per item and summarised in `validation.json`
1. `dual_calc` — independent calculator reproduces every number used in the answer.
2. `gstin` — checksum validity of printed GSTINs matches the intended anomaly flag.
3. `visible` — every `required_field` box lies fully inside the final image, is not occluded, text height ≥ 9 px after scaling.
4. `unique` — argmax/argmin questions require winner margin ≥ 5%; text answers must be unique on the page where relevant.
5. `blind` (dataset-level) — per template, the majority-answer baseline accuracy without the image; templates with blind accuracy > 0.6 are flagged (bool verify questions are balanced to ~0.5).
6. `determinism` — rebuilding with the same config gives identical item JSON + image SHA-256 hashes.
Items failing 1–4 are dropped and logged in `rejected.jsonl` with reason.

## Dataset dir
`$DATA_DIR/datasets/<dataset_id>/{config.json, manifest.json, items.jsonl, rejected.jsonl, validation.json, images/, invoices.jsonl}`
`manifest.json`: `{dataset_id, created_at, config, n_items, n_invoices, n_rejected, counts:{by_tier,by_layout,by_lang,by_numfmt,by_damage}, content_hash}`

`build_dataset(config: dict, data_dir: str) -> dict(manifest)`; config:
```json
{"seed":42, "n_invoices":40, "layouts":["classic","modern","thermal"], "langs":["en","bi"],
 "numfmts":["indian","western"], "damages":["clean","medium"], "regime":"gst2",
 "anomaly_rate":0.35, "variants_per_invoice":3, "include_abstain":true, "sweep": null}
```
`sweep` (optional): `{"axis":"damage"|"n_items", "values":[...]}` → builds a difficulty curve dataset.

## Runs
`$DATA_DIR/runs/<run_id>/{run.json, results.jsonl, metrics.json}`
result line: `{item_id, model, raw, parsed, abstained, correct, latency_ms, error}`
metrics.json:
```json
{"run_id","model","dataset_id","n","accuracy",
 "by_tier":{"extract":{"n":..,"acc":..},...}, "by_layout":{}, "by_lang":{}, "by_numfmt":{}, "by_damage":{},
 "consistency":{"groups":..,"consistent_rate":..},      // all variants same parsed answer
 "abstention":{"n":..,"correct_abstain_rate":..,"hallucination_rate":..},
 "tamper":{"n":..,"detected_rate":..,"false_alarm_rate":..},
 "heatmap":{"rows":"tier","cols":"damage","cells":[[...]]},
 "errors": n}
```
Models: `oracle` (reads ground truth; must score 100% — validates the scorer), `blind` (no image, majority/prior
answer — measures shortcut leakage), `mock` (deterministic noisy simulator, labelled as such, for UI demo only),
`anthropic` (env ANTHROPIC_API_KEY, model env ANTHROPIC_MODEL default `claude-sonnet-5-5`),
`openai` (OPENAI_API_KEY, OPENAI_MODEL default `gpt-4o-mini`), `gemini` (GEMINI_API_KEY, GEMINI_MODEL default `gemini-2.5-flash`).
Prompt instructs: answer only the value; if not visible or not determinable reply exactly `CANNOT_DETERMINE`.

## HTTP API (FastAPI, all JSON, prefix /api)
- `GET  /api/health` → `{ok, version}`
- `GET  /api/config/options` → knob options + defaults
- `POST /api/datasets` body=config → `{dataset_id, manifest}` (synchronous; keep n small, ≤ 60 invoices)
- `GET  /api/datasets` → `[manifest...]`
- `GET  /api/datasets/{id}` → `{manifest, validation}`
- `GET  /api/datasets/{id}/items?tier=&layout=&damage=&lang=&anomaly=&offset=0&limit=50` → `{total, items:[...]}`
- `GET  /api/datasets/{id}/items/{item_id}` → item + `invoice` (source dict)
- `GET  /api/datasets/{id}/images/{filename}` → PNG
- `POST /api/datasets/{id}/determinism` → `{identical: bool, n_checked, mismatches:[]}`
- `GET  /api/models` → `[{id, label, kind:'baseline'|'simulated'|'live', configured: bool}]`
- `POST /api/runs` body=`{dataset_id, model, limit?}` → `{run_id}` (background)
- `GET  /api/runs` → list of run.json
- `GET  /api/runs/{id}` → `{run, metrics|null, progress:{done,total}, status:'running'|'done'|'error'}`
- `GET  /api/runs/{id}/results?correct=&tier=&offset=&limit=` → `{total, results:[{...result, item}]}`
- `GET  /api/compare?runs=a,b` → side-by-side metrics
- `GET  /api/stripe/status` → `{configured, test_mode}` (configured only if STRIPE_SECRET_KEY starts with `sk_test_` or `rk_test_`)
- `POST /api/stripe/datasets` body=`{seed, n_invoices}` → builds dataset whose images are Stripe-rendered invoice PDFs (layout `stripe`)

## Stripe (second, real-world renderer + independent calculator)
TEST MODE ONLY — refuse any key not starting with `sk_test_`/`rk_test_`. For each generated invoice: create a Customer
(with `in_gst` tax id = buyer GSTIN), InvoiceItems (quantity, unit_amount in paise, currency `inr`, tax rates as Stripe
TaxRate objects CGST/SGST or IGST, inclusive=false), create Invoice (collection_method=send_invoice, days_until_due),
**finalize but never send**. Cross-check Stripe's computed `subtotal`, `tax`, `total` against our calculator →
gate `stripe_agree`. Download `invoice_pdf`, rasterise page 1 with pypdfium2 → image; use the PDF text layer to
confirm each answer string is present (`visible`). Metadata tag `invoicelens=1` on every object. Questions for
stripe items use only fields Stripe prints (invoice number, totals, tax, customer name, line qty/amount).
