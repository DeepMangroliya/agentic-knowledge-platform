# ADR-0009: Structure-aware hierarchical chunking with parent expansion

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Legal documents are deeply structured (articles, sections, schedules) and citations must resolve to exact spans.

## Decision

Child chunks (≈512 tokens, paragraph-aligned, never split inside a sentence, list item or table row) with deterministic contextual headers; parent sections stored for expansion; tables chunked whole or as row groups with headers. LLM-generated chunk context is optional, gated by B-12.

## Alternatives considered

- Fixed-size token windows: simpler, and they break clauses and tables.
- Semantic chunking by embedding similarity: costly at 1.3B chunks and unstable across re-runs.

## Consequences

- Deterministic, snapshot-testable chunker; precise citations.

## Revisit when

- Eval sweeps show a better size or structure on the golden set.
