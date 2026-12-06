# Validation summary

Generated from `samples/datasets/*/validation.json` (gate results written by the factory) and `docs/results/*.json` (run metrics). Companion evidence in this folder: `pytest.log` (full test suite), `determinism.log` (full rebuild + SHA-256 compare), `mutation_report.md` (gate and scorer mutation testing), `manual_fixes.md` (documented fixes).

## 1. Gate pass / reject counts (committed samples dataset)

### `ds_2026_8b3bce`

- candidates: **405**, accepted: **396**, rejected: **9** (2.2 %)
- whole-invoice independent recomputation (`calc_independent.verify_invoice`): 10/10 invoices agree to the paisa

| gate | passed | failed | note |
|---|---|---|---|
| dual_calc | 405 | 0 | invoice + chart; includes label check since mutation testing |
| gstin | 246 | 0 | invoice items only (charts have no GSTIN) |
| visible | 405 | 0 | boxes inside image, not occluded, >= 9 px |
| unique | 396 | 9 | argmax/argmin margin, visual gap, absent category |

Rejection reasons:

- `unique:not_unique:visual_gap_ltpct_axis`: 3
- `unique:not_unique:argmin_margin<0.05`: 3
- `unique:not_unique:argmax_margin<0.05`: 3

Verify-answer balance: 21 yes / 18 no (yes rate 0.5385). Per template: q_verify_total 6/6, q_verify_gstin 6/6, q_verify_tax_split 3/3, c_verify_total 6/3. Invoice verify templates are balanced exactly; the chart verify template depends on how many charts carry a subtitle total, so it is only approximately balanced on a 10-chart sample.

Blind (text-only) baselines: per-template majority mean by tier {'abstain': 1.0, 'compute': 0.5611, 'lookup': 0.3667, 'extract': 0.4965, 'verify': 0.5417}; flagged templates (> 0.6 with >= 10 groups): none. Question-text shortcut model by tier: {'abstain': 0.9, 'compute': 0.7297, 'extract': 0.25, 'lookup': 0.8667, 'verify': 0.5385}. Over all items that share an abstain wording, refusing on wording is right on 0.5882 of them.

Determinism: full_rebuild identical=True over 94 files (checked 2026-12-06T09:47:13+00:00).

## 2. Run metrics (`docs/results/*.json`)

| run | model | dataset | n | accuracy (95 % CI) | harness errors | consistency | correct abstain | hallucination | tamper detected | false alarm |
|---|---|---|---|---|---|---|---|---|---|---|
| `run_20261206_074409_blind_7667` | blind | `ds_42_6fc7bc` | 381 | 43.3% (38.4%-48.3%) | 0 | 43.3% | 100.0% | 0.0% | 100.0% | 100.0% |
| `run_20261206_074409_mock_dad9` | mock (simulated, UI demo only) | `ds_42_6fc7bc` | 381 | 63.2% (58.3%-67.9%) | 0 | 26.0% | 37.5% | 62.5% | 61.1% | 33.3% |
| `run_20261206_074409_oracle_d92b` | oracle | `ds_42_6fc7bc` | 381 | 100.0% (99.0%-100.0%) | 0 | 100.0% | 100.0% | 0.0% | 100.0% | 0.0% |
| `run_20261206_074600_muse_f4b0` | muse-spark-1.1 | `ds_42_6fc7bc` | 381 | 99.5% (98.1%-99.9%) | 2 | 99.2% | 100.0% | 0.0% | 88.9% | 0.0% |
| `run_20261206_075134_muse_d974` | muse-spark-1.1 | `ds_42_6fc7bc` | 381 | 99.7% (98.5%-100.0%) | 1 | 98.4% | 100.0% | 0.0% | 94.4% | 0.0% |
| `run_20261206_080045_blind_3735` | blind | `ds_2026_e4aa8a` | 466 | 37.5% (33.3%-42.0%) | 0 | 38.5% | 100.0% | 0.0% | 100.0% | 100.0% |
| `run_20261206_080045_muse_ad74` | muse-spark-1.1 | `ds_2026_e4aa8a` | 466 | 98.1% (96.4%-99.0%) | 3 | 96.8% | 100.0% | 0.0% | 96.7% | 6.7% |
| `run_20261206_080045_oracle_a619` | oracle | `ds_2026_e4aa8a` | 466 | 100.0% (99.2%-100.0%) | 0 | 100.0% | 100.0% | 0.0% | 100.0% | 0.0% |
| `run_20261206_080349_gemini_74e7` | gemini-3-flash-preview | `ds_2026_e4aa8a` | 466 | 96.4% (94.2%-97.7%) | 3 | 94.1% | 91.7% | 8.3% | 90.0% | 0.0% |

Reading the table:

- **oracle = 100 %** on every dataset: parsing, scoring and labels agree end to end (the scorer mutation test shows a broken scorer cannot keep this fingerprint together with the blind and minimal-wrong baselines).
- **blind** answers without the image (majority answer per template); its accuracy is the floor a model must beat.
- **harness errors** are failed or truncated API calls (e.g. a reasoning model spending its whole token budget). They are counted separately and never scored as wrong answers; see `manual_fixes.md` (Muse Spark max_tokens).
- `ds_42_6fc7bc` is the demo set (clean + medium damage); `074600` is the Muse run quoted in the README (99.5 %) and `075134` its repeat (99.7 %). `ds_2026_e4aa8a` is the stress set (all damage levels) used for the Muse vs Gemini comparison.
- The blind baseline's 100 % correct-abstain and 100 % tamper-detected / 100 % false-alarm are artefacts of majority answering (always `CANNOT_DETERMINE` on abstain templates, always `No` on verify templates); its overall accuracy is the meaningful number. Abstain wording is shared with answerable items, so refusing on wording costs the blind model those items (see section 1).
