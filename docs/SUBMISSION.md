# Hack2skill submission: team CyberForge

## Challenge
Visual Task Factory

## Prototype brief (paste; ≤ 1024 chars)
InvoiceLens is a Visual Task Factory for Indian GST documents.

It generates seeded synthetic tax invoices and GST analytics charts:
- 3 invoice layouts and 5 chart types
- English or Hindi labels
- lakh or western digit grouping
- scan damage

Each image comes with 5 tiers of questions: read, look up, calculate, spot tampering (forged GSTIN, wrong total, wrong tax type) and abstain (the field is hidden).

Every answer is computed from the source data, never from pixels. Six gates re-verify it: an independent calculator, GSTIN checksum, visibility, a uniqueness margin, a blind-text baseline and byte-level determinism. The gates killed 2147/2147 injected mutants.

Each question is rendered in several styles to measure consistency.

On 466 stress items, Meta Muse Spark scored 98.1% and Gemini 3 Flash 96.4%. Gemini invented values for 8% of hidden fields. Both misread GSTIN characters (S/5, O/0), and lakh grouping cost Gemini 3 points.

Also included: a GSTIN checker, a React dashboard and Docker deployment.

## Technology stack (paste; ≤ 1024 chars)
- **Backend:** Python 3.12 and FastAPI.
- **Rendering:** Pillow for invoices, matplotlib (Agg, deterministic PNG) for charts, with custom scan-damage and occlusion.
- **Calculation:** integer-paise arithmetic, plus an independent Decimal calculator.
- **Testing:** pytest (180 tests) and a custom gate and scorer mutation tester.
- **Frontend:** React, TypeScript and Vite, served by nginx.
- **Deployment:** Docker Compose.
- **Models evaluated:**
  - Meta Muse Spark (muse-spark-1.1) through the Meta Model API, which is OpenAI-compatible
  - Google Gemini 3 Flash (gemini-3-flash-preview) through Vertex AI, authenticated with gcloud ADC
- **Other adapters:** Anthropic, OpenAI and the Gemini API. Oracle, blind and simulated baselines are included.
- **Data:** fully synthetic. No third-party datasets.
- **Built with:** Claude Code (Anthropic) as the AI coding agent, with parallel subagents for the backend, frontend, validation and the deck.

## GitHub public repository link
https://github.com/Thirumurugan-12/invoicelens

## Live demo
https://invoicelens-938768536921.asia-south1.run.app

## Demo video link
https://youtu.be/B_yJa_ms6qs

## Solution deck
`deck/InvoiceLens_CyberForge.pdf` (≤ 5 MB)

---

## 3-minute demo video script
Record the screen at http://localhost:8080 after running `docker compose up --build`.

| time | screen | say |
|---|---|---|
| 0:00–0:20 | Overview hero | "Indian businesses claim GST credit off scanned invoices, and they're starting to let AI read them. InvoiceLens tests whether that AI can be trusted." |
| 0:20–0:45 | Factory: set seed and families, click build | "The factory generates synthetic GST invoices and GST analytics charts from a seed. It uses three invoice layouts and five chart types, Hindi labels, lakh number formats and scan damage. The same seed always gives byte-identical output." |
| 0:45–1:20 | Dataset explorer: open a tampered invoice, an occluded one, then a chart item; show the gates panel and the variant group | "Every question has five tiers. Answers are computed from the source data, never from pixels. Six gates re-check each item; here's the independent calculator and the visibility check. The same question is rendered in several styles, so we can measure consistency." |
| 1:20–1:35 | Terminal: `python -m invoicelens mutate ...` output or `docs/validation/mutation_report.md` | "We deliberately corrupted 2,147 items: wrong answers, hidden fields, near-ties. The gates caught every one." |
| 1:35–2:30 | Evaluate → Compare Muse Spark vs Gemini on the stress set; heatmap; failure gallery | "On 466 stress items Muse Spark scored 98.1% and Gemini 96.4%. The factory shows where they break. Gemini invented values for fields it couldn't see. Both misread GSTIN characters like S and 5, or O and 0. Lakh number formatting costs Gemini three points." |
| 2:30–2:50 | GSTIN check page: valid and invalid examples | "The same checksum logic powers a GSTIN checker. Registry lookup plugs into a licensed GST verification API; we don't scrape the captcha-protected portal." |
| 2:50–3:00 | README | "It's all open source and runs with one docker compose command. Thank you, team CyberForge." |
