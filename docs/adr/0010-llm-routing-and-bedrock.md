# ADR-0010: LLM access through Bedrock with difficulty-based model routing

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

LLM inference is about 95% of run-rate cost; enterprise tenants require in-region, private inference.

## Decision

All model calls go through one `LLMPort` to Bedrock via PrivateLink. Haiku-class models handle rewrite, classification, extraction, entailment screening and map steps. Sonnet-class models handle synthesis and adjudication. Opus is opt-in per tenant. Prompt caching on stable prefixes. Batch inference for offline jobs.

## Alternatives considered

- A single model for everything: simpler, and 3–10× more expensive.
- Direct vendor APIs: faster access to new features, weaker data-locality story.

## Consequences

- Cost tracked per call, per workflow and per tenant; routing changes are configuration plus an eval gate.

## Revisit when

- The eval shows a smaller model within 1 point on a task class → route that task down.
