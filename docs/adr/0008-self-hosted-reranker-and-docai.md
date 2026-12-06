# ADR-0008: Self-hosted reranker and document-AI models on GPUs

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

At the base-case volume, managed per-unit services cost Textract OCR + tables ≈$243K/month and Cohere Rerank ≈$163K/month (doc 11).

## Decision

Serve a cross-encoder reranker (TEI) and a layout/OCR/table pipeline on g6 (L4) node pools. Textract stays as a budgeted fallback for low-confidence pages.

## Alternatives considered

- Managed services everywhere: simplest operations, 25–46× the cost at this volume.

## Consequences

- ≈$12K/month for both at base case; requires GPU operations and model evaluation.
- Enables fine-tuning the reranker on in-domain judgements.

## Revisit when

- Volumes far below plan (managed becomes cheaper than idle GPUs); or B-7/B-8 throughput far below assumptions.
