# ADR-0007: Embedding model selection and blue/green migration

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Embedding choice affects recall and cost (Titan Text v2 at $0.02/M tokens vs Cohere Embed v4 at $0.12/M), and models will change over the platform's life.

## Decision

Start with Titan Text Embeddings v2 at 1024 dims, pending benchmark B-13. Every chunk records `embedding_model`. Migration builds a new index generation through the bulk lane from stored chunks (no re-parsing), runs the eval gate, then flips the alias. Query embedding uses the model of the index being queried.

## Alternatives considered

- Cohere Embed v4: likely stronger on some slices, 6× the price.
- Self-hosted open models: lowest marginal cost and full control; GPU operations cost.

## Consequences

- Model changes are routine and reversible.
- During migration, the search tier temporarily needs about 2× disk for the new generation.

## Revisit when

- B-13 shows another model more than 1 point better on nDCG@10 overall or more than 3 points better on a key slice.
