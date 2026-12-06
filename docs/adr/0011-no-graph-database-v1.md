# ADR-0011: No graph database in v1; relations in PostgreSQL

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Citation graphs and entity relations help legal research (cases citing cases, amendments), but traversal needs are shallow (≤ 2 hops) in the planned features.

## Decision

Store `document_relations`, `entities` and `entity_mentions` in PostgreSQL; traverse with indexed recursive CTEs; denormalize entity and citation ids onto chunks for filtering.

## Alternatives considered

- Amazon Neptune: native traversals, plus another distributed system to secure, replicate and pay for.

## Consequences

- One fewer system. Deep or analytical graph queries are out of scope.

## Revisit when

- p95 of the 2-hop traversal above 100 ms at 100M, or product features need deeper or weighted path queries.
