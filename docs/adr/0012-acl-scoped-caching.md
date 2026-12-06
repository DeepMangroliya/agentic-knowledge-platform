# ADR-0012: ACL-scoped caching; no cross-user answer cache

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Caching cuts latency and cost, but two users asking the same question can be entitled to different evidence.

## Decision

Cache principal contexts, query embeddings, query-understanding output and retrieval results (ids only) under keys that include `tenant_id`, `acl_fingerprint` and `index_generation`. Never cache generated answers across users.

## Alternatives considered

- Semantic answer cache across a tenant: high hit rates, and leaks across ethical walls.

## Consequences

- Lower cache hit rate; correctness by construction.

## Revisit when

- Tenants with uniform access (no document ACLs) could opt in to a tenant-wide answer cache; this needs a new ADR.
