# InvoiceLens — a Visual Task Factory for Indian GST invoices

**Innodata AI Hackathon 2026 · Challenge 02: Visual Task Factory**

> Can a vision model be trusted with an Indian GST invoice?

Accounts-payable teams across India claim GST input-tax credit off scanned and photographed invoices,
and are increasingly automating that with vision-language models. A model that misreads a total,
can't tell CGST+SGST from IGST, or fails to notice a forged GSTIN is a financial liability.

**InvoiceLens** is a reusable factory that *generates* realistic synthetic GST invoices from a seed,
asks vision models tiered questions about them, and scores the answers against ground truth that is
**computed from the source data, never read from pixels** — then re-verified by independent gates
before any item is allowed into a dataset.

![overview](docs/overview.jpg)

## What makes it different

| | What we do | Why it matters |
|---|---|---|
| **Real-world domain** | GST tax invoices: GSTINs with the official mod-36 checksum, HSN codes, CGST/SGST vs IGST by place of supply, paise-exact rounding, GST 2.0 and legacy slab regimes | Document AI is where VLMs are being deployed for money decisions today |
| **Tamper detection tier** | Invoices with a doctored grand total, an invalid GSTIN checksum, or the wrong tax type for the place of supply | Tests *judgement*, not just reading — the question an auditor actually asks |
| **Abstention tier** | Fields occluded by ink blots / torn corners, asked with the *same wording* as answerable questions | Measures hallucination: does the model invent a value it can't see? |
| **Metamorphic consistency** | Every question is rendered under several styling variants (layout, language, number grouping, scan damage) with an identical correct answer | Accuracy alone hides brittleness; we report whether the model gives the *same* answer when only the styling changes |
| **Independent ground truth** | Two separately written calculators must agree; optional **Stripe test-mode** renders the same invoice through a production invoicing engine and its totals are cross-checked | Answers are verified, not assumed |

## Pipeline

```
seed ──► generator ──► invoice (paise-exact source data, optional planted anomaly)
           │
           ├─► renderer: classic A4 · modern · thermal receipt  ×  English / English+Hindi  ×  Indian / western grouping
           ├─► damage: clean · light · medium · heavy (rotation, blur, JPEG, noise, stains) · occlusion
           ├─► questions: extract · lookup · compute · verify (tamper) · abstain
           ├─► gates ──► accepted items.jsonl  /  rejected.jsonl (with reason)
           └─► evaluate: any model ──► metrics (accuracy + 95% CI, heatmap, consistency, tamper, hallucination)
```

### The six validation gates
1. **dual_calc** — an independent calculator (Fraction-based, different code path) reproduces every number in the answer.
2. **gstin** — printed GSTIN checksum validity matches the intended anomaly flag.
3. **visible** — every field the answer depends on lies fully inside the final (rotated/damaged) image, is not occluded, and is ≥ 9 px tall.
4. **unique** — argmax/argmin questions need a ≥ 5% winning margin; text answers must be unambiguous on the page.
5. **blind** — a no-image majority baseline per template; any template a text-only model can answer > 60% of the time is flagged as leaky. Verify questions are balanced ~50/50.
6. **determinism** — rebuilding from the same config yields byte-identical item JSON and image SHA-256 hashes.

### Baselines that keep us honest
- **oracle** — answers from ground truth; must score 100%, which validates the scorer end to end.
- **blind** — answers without the image; shows how much is guessable from text alone.
- **mock** — a deterministic *simulated* model, clearly labelled, used only to demo the UI without API keys.

## Quick start (Docker)

```bash
cp .env.example .env          # optional: add MODEL_API_KEY (Meta Muse Spark) and/or other model keys, STRIPE_SECRET_KEY=sk_test_...
docker compose up --build
```
- Dashboard: http://localhost:8080
- API: http://localhost:8000/api/health

On first start the backend builds a demo dataset (seed 42) and runs the oracle, blind and mock baselines so the
dashboard has data immediately.

## Local development

```bash
# backend
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn invoicelens.api:app --port 8000

# CLI
.venv/bin/python -m invoicelens build --seed 42 --n 40
.venv/bin/python -m invoicelens determinism <dataset_id>
.venv/bin/python -m invoicelens samples          # regenerates ./samples

# frontend
cd frontend && npm install && npm run dev       # http://localhost:5173 (proxies /api to :8000)
```

## Models
| id | model | env |
|---|---|---|
| `muse` | **Meta Muse Spark** via Meta Model API (OpenAI-compatible) | `MODEL_API_KEY`, `MUSE_MODEL` (default `muse-spark-1.1`), `MUSE_BASE_URL` |
| `anthropic` | Claude | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` |
| `openai` | OpenAI | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| `gemini` | Gemini | `GEMINI_API_KEY`, `GEMINI_MODEL` |

Prompt contract: reply with the value only, or exactly `CANNOT_DETERMINE` when the information isn't visible.
The scorer normalises ₹ / Rs. / INR, Indian and western digit grouping, `/-` suffixes, yes/no (incl. हाँ/नहीं) and common date formats.

## Stripe (optional, test mode only)
With `STRIPE_SECRET_KEY=sk_test_...`, the Stripe page builds a dataset whose invoices are created in **Stripe test mode**
(customer with `in_gst` tax ID, INR line items, CGST/SGST or IGST tax rates), finalized but **never sent or paid**.
Stripe's computed subtotal/tax/total are cross-checked against our calculator (`stripe_agree` gate), the official
invoice PDF is rasterised as the task image, and its text layer is used to confirm every answer is visible.
Live keys are refused.

## Repository layout
```
backend/   FastAPI service + invoicelens package (generator, renderer, damage, questions, gates, scoring, models, metrics, Stripe)
frontend/  Vite + React + TypeScript dashboard (served by nginx in Docker)
samples/   committed sample dataset: images, items.jsonl, validation.json
docs/      technical note and screenshots
SPEC.md    data contracts and API
```

## Limitations (stated honestly)
- Invoices are synthetic; layouts are realistic but not scans of real documents. Stripe adds one production layout.
- GST rates in the catalogue are illustrative for synthetic data, not tax advice.
- The mock model is a simulator for demoing the UI; only live-model runs are real model results.
