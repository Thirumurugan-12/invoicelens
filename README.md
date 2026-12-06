# InvoiceLens — a Visual Task Factory for Indian GST invoices

**Innodata AI Hackathon 2026 · Challenge 02: Visual Task Factory**

**Demo video:** https://youtu.be/B_yJa_ms6qs · **Live demo:** https://invoicelens-938768536921.asia-south1.run.app (Google Cloud Run; every dataset and saved Muse Spark / Gemini run is browsable, live model calls are disabled on the public copy)

> Can a vision model be trusted with an Indian GST invoice?

Accounts-payable teams across India claim GST input-tax credit off scanned and photographed invoices,
and are increasingly automating that with vision-language models. A model that misreads a total,
can't tell CGST+SGST from IGST, or fails to notice a forged GSTIN is a financial liability.

**InvoiceLens** is a reusable factory that *generates* realistic synthetic GST invoices **and GST analytics charts** from a seed,
asks vision models tiered questions about them, and scores the answers against ground truth that is
**computed from the source data, never read from pixels** — then re-verified by independent gates
before any item is allowed into a dataset.

![overview](docs/overview.jpg)

## Results: Meta Muse Spark vs Google Gemini

**Stress set:** `ds_2026_e4aa8a`, built from 30 invoices with seed 2026.
- 466 accepted items with light and heavy scan damage, in all 3 layouts, in English and English+Hindi, and in Indian and western digit grouping.
- 50% of the invoices are tampered.
- 26 candidate items were rejected by the gates: 24 because text was too small after damage, 2 because the argmax margin was below 5%.

| Metric | **Meta Muse Spark** (`muse-spark-1.1`) | **Gemini 3 Flash** (`gemini-3-flash-preview`, Vertex AI) | blind baseline | oracle |
|---|---|---|---|---|
| Accuracy (Wilson 95% CI) | **98.1%** (96.4–99.0) | 96.4% (94.2–97.7) | 37.6% | 100% |
| Hallucinated a value for an occluded/absent field | **0%** | 8.3% | — | 0% |
| Invalid-GSTIN invoices caught | **90%** | 70% | — | 100% |
| Doctored total / wrong tax type caught | 100% / 100% | 100% / 100% | — | 100% |
| False alarms on clean invoices | 6.7% | **0%** | — | 0% |
| Same correct answer across all style variants | **96.8%** | 94.1% | — | 100% |
| Accuracy, Indian vs western digit grouping | 97.8% vs 98.3% | **94.7% vs 97.9%** | | |
| Accuracy, heavy vs light damage | 97.3% vs 98.8% | 94.6% vs 98.0% | | |
| Harness errors (timeout or reasoning budget exhausted; counted as wrong) | 3 | 3 | | |

**What the factory found:**
1. **Hallucination under occlusion.** Gemini invented a value for 5 of the 60 fields hidden by an ink blot or sticker.
   For example, it answered `GPD/2026/001` for an invoice number it could not see. Muse abstained on all 60.
2. **GSTIN character confusions under scan damage.** Both models misread GSTINs. Muse read `S`→`5` and `B`→`8`,
   and dropped one character. Gemini read the letter `O` as the digit `0`, consistently across layouts. That is
   exactly the error that breaks input-tax-credit matching.
3. **Checksum validation is the hardest judgement.** Checking a GSTIN's mod-36 check digit was each model's weakest
   tamper type. On the demo set, the only two Muse items it got wrong ran out of a 4,096-token reasoning budget
   while working out the checksum.
4. **Indian number formatting costs accuracy.** Gemini drops about 3 points when amounts use lakh grouping (1,23,456.78)
   instead of western grouping. Muse is barely affected.
5. **Thermal receipts are the hardest layout for Gemini.** It scored 95.1%, and on thermal receipts it sometimes
   refused to compute per-line tax that the receipt does support (over-abstention).

### GST analytics charts (chart family)
**Chart set:** `ds_778_83d352`, built from 40 charts with seed 778.
- 410 accepted items with light and heavy damage.
- The charts are bar, horizontal bar, line, pie and grouped bar, rendered in 3 palettes with labels on or off, in lakh and western grouping.
- 10 candidate items were rejected by the gates.

| Metric | **Meta Muse Spark** | **Gemini 3 Flash** | blind | oracle |
|---|---|---|---|---|
| Accuracy (Wilson 95% CI) | 96.6% (94.4–98.0) | **97.8%** (95.9–98.8) | 37.6% | 100% |
| Hallucinated a value (legend occluded / category absent) | 6.3% | **3.8%** | — | 0% |
| Tampered "stated total" caught / false alarms | **100%** / 10% | 90% / 10% | — | 100% / 0% |
| Accuracy, heavy vs light damage | 94.2% vs 99.0% | 96.1% vs 99.5% | | |
| Accuracy, Indian vs western digit grouping | 96.1% vs 97.2% | 96.9% vs 98.9% | | |
| Same correct answer across all style variants | 90.7% | **93.7%** | | 100% |

**The two families rank the models differently.** Muse Spark leads on documents and Gemini on charts. The chart
confidence intervals overlap, so treat that ranking as a lean, not a verdict. Neither model is robust everywhere,
which is why a factory that tests several families and styles matters.

On charts, both models guess which series is which when the legend is occluded, rather than abstaining. Heavy damage
costs both models more on charts than on invoices. Trend questions on bar charts are a shared weak spot.

*Validity fix during evaluation:* an early chart set asked for the share of a slab missing from a **pie** chart and
expected "unanswerable". On a composition chart, though, a missing slice is a legitimate 0%, and Muse correctly
answered `0.0`. The template no longer targets composition charts, a regression test guards it, and the chart numbers
above come from the regenerated set (see `docs/validation/manual_fixes.md`).

On the easier demo set (`ds_42_6fc7bc`, clean and medium damage, 381 items), Muse Spark scored 99.5%, and a repeat run
scored 99.7%. **Raw metrics and per-item results for every run are in [`docs/results/`](docs/results/).**

## What makes it different

| | What we do | Why it matters |
|---|---|---|
| **Real-world domain** | GST tax invoices: GSTINs with the official mod-36 checksum, HSN codes, CGST/SGST vs IGST by place of supply, paise-exact rounding, GST 2.0 and legacy slab regimes | Document AI is where VLMs are being deployed for money decisions today |
| **Tamper detection tier** | Invoices with a doctored grand total, an invalid GSTIN checksum, or the wrong tax type for the place of supply | Tests *judgement*, not just reading — the question an auditor actually asks |
| **Abstention tier** | Fields occluded by ink blots / torn corners, asked with the *same wording* as answerable questions | Measures hallucination: does the model invent a value it can't see? |
| **Metamorphic consistency** | Every question is rendered under several styling variants (layout, language, number grouping, scan damage) with an identical correct answer | Accuracy alone hides brittleness; we report whether the model gives the *same* answer when only the styling changes |
| **Two image families** | Tax invoices (classic A4, modern, thermal receipt) **and** GST analytics charts derived from the same invoices (bar, horizontal bar, line, pie, grouped bar; tolerance-scored value reading) | The two families rank models differently, so testing only one would mislead |
| **Mutation-tested gates** | 2,147 deliberately corrupted items (off-by-a-paisa answers, hidden fields, near-ties, tampered arithmetic) were all rejected; 11/11 broken scorers were exposed by the baselines ([report](docs/validation/mutation_report.md)) | Evidence that the validation actually validates |
| **GSTIN checker** | `/gstin` page and `POST /api/gstin/check`: decodes the state, PAN holder type and check digit; registry lookup is pluggable through a GSP API, and the captcha'd portal is never scraped | Uses the same checksum logic as the tamper tier, as a standalone tool |
| **Independent ground truth** | Two separately written calculators must agree to the paisa, and every item also passes GSTIN, visibility, uniqueness and blind-baseline gates; rebuilds are byte-identical | Answers are verified, not assumed |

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
cp .env.example .env          # optional: add MODEL_API_KEY (Meta Muse Spark) and/or other model keys
docker compose up --build
```
- Dashboard: http://localhost:8080
- API: http://localhost:8000/api/health

On first start the backend builds a demo dataset (seed 42) and runs the oracle, blind and mock baselines so the
dashboard has data immediately.

### Deploy to Google Cloud Run

`deploy/cloudrun/deploy.sh` builds both images with Cloud Build and deploys two services: the API (with the local Docker volume's datasets and runs baked in) and the dashboard (nginx proxying `/api/` to the API). No API keys are baked into either image.

```bash
PROJECT=<gcp-project> REGION=asia-south1 deploy/cloudrun/deploy.sh
```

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

**Gemini with gcloud:** run `gcloud auth application-default login` once and set `GOOGLE_CLOUD_PROJECT` in `.env`. Locally the backend also falls back to `gcloud auth print-access-token`; in Docker your `~/.config/gcloud` folder is mounted read-only so google-auth can refresh tokens.

| id | model | env |
|---|---|---|
| `muse` | **Meta Muse Spark** via Meta Model API (OpenAI-compatible) | `MODEL_API_KEY`, `MUSE_MODEL` (default `muse-spark-1.1`), `MUSE_BASE_URL` |
| `anthropic` | Claude | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` |
| `openai` | OpenAI | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| `gemini` | **Google Gemini** via **Vertex AI** with your gcloud login (default `gemini-3-flash-preview`; `gemini-3.1-pro-preview` also works), or the Gemini API with a key | `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` (default `global`), `GEMINI_MODEL` — or `GEMINI_API_KEY` |

Prompt contract: reply with the value only, or exactly `CANNOT_DETERMINE` when the information isn't visible.
The scorer normalises ₹ / Rs. / INR, Indian and western digit grouping, `/-` suffixes, yes/no (incl. हाँ/नहीं) and common date formats.

## Validation evidence
- [`docs/validation/mutation_report.md`](docs/validation/mutation_report.md): gate and scorer mutation testing (2147/2147 killed, 11/11 exposed)
- [`docs/validation/pytest.log`](docs/validation/pytest.log): 180 tests
- [`docs/validation/determinism.log`](docs/validation/determinism.log): a byte-identical rebuild of `samples/`
- [`docs/validation/validation_summary.md`](docs/validation/validation_summary.md): gate counts, blind baselines and all runs
- [`docs/validation/manual_fixes.md`](docs/validation/manual_fixes.md): every issue found and how it was fixed
- [`docs/results/`](docs/results/): metrics and per-item model answers for every run
- [`docs/TECHNICAL.md`](docs/TECHNICAL.md): design, assumptions, tools and models used

## Repository layout
```
backend/   FastAPI service + invoicelens package (generator, renderer, damage, questions, gates, scoring, models, metrics)
frontend/  Vite + React + TypeScript dashboard (served by nginx in Docker)
samples/   committed sample dataset: images, items.jsonl, validation.json
docs/      technical note and screenshots
SPEC.md    data contracts and API
```

## Limitations (stated honestly)
- Invoices are synthetic; layouts are realistic but not scans of real documents.
- GST rates in the catalogue are illustrative for synthetic data, not tax advice.
- The mock model is a simulator for demoing the UI; only live-model runs are real model results.
