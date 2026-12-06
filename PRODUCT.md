# Product

<!-- impeccable:product-schema 1 -->

> Inferred from the hackathon brief and SPEC.md (no interview: written by a subagent working from the brief, user unavailable). Every fact below is sourced from SPEC.md or the task brief.

## Platform

web

## Stack

delegated: Vite + React + TypeScript dashboard served by nginx, proxying /api to a FastAPI backend (named in the brief).

## Users

- Hackathon judges from Innodata (an AI training/evaluation-data company) skimming the product in 2 to 3 minutes; they need to see what it does, that the data is validated, and where models fail.
- Engineers evaluating vision models who want to build datasets, run models, and drill into failures.

## Product Purpose

InvoiceLens is a Visual Task Factory: it generates seeded synthetic Indian GST invoices (classic A4, modern, thermal receipt; English or English+Hindi; Indian vs western digit grouping; scan damage), asks vision models tiered questions (extract, lookup, compute, verify = tamper detection, abstain = unanswerable), verifies every answer through independent gates, and reports where models fail.

## Positioning

Answers are computed from the source data, never read from pixels, and re-verified by six independent gates (dual calculator, GSTIN checksum, visibility, uniqueness, blind baseline, determinism). Stripe test mode acts as an independent real-world renderer and calculator. It measures tamper detection, hallucination on unanswerable questions, and consistency across styling-only variants.

## Operating Context

Real-world framing: accounts-payable automation and GST input-tax-credit fraud checks in India. A model that cannot tell a tampered invoice is a liability.

## Capabilities and Constraints

Endpoints and schemas are defined in SPEC.md. Models: oracle and blind (baselines), mock (simulated, must be labelled simulated), anthropic/openai/gemini (live). Backend may be down; UI must say so.

## Evidence on Hand

No real benchmark results exist until runs are made; mock fixtures are labelled as such. Never present simulated numbers as real model results.

## Product Principles

1. Every number traceable to a verified source.
2. Simulated is always labelled simulated.
3. Show failure, not just accuracy.

## Accessibility & Inclusion

WCAG AA contrast, keyboard focus, responsive.
