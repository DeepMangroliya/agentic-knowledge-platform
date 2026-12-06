# ADR-0006: Tiered tenant isolation: pooled → dedicated index → dedicated domain

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Thousands of tenants vary by orders of magnitude in size and in contractual requirements (BYOK, residency).

## Decision

Small and medium tenants share a pooled index with routing by `tenant_id` and in-engine ACL filters. Large tenants (more than ≈20M chunks) get dedicated indexes. BYOK or regulated tenants get dedicated domains. Resolution is configuration in the catalog (`tenants.isolation`, `search_domain`, `search_index`). Shared and tenant corpora live in separate domains.

## Alternatives considered

- Index per tenant for everyone: thousands of small indexes overload cluster state and waste shards.
- Single pooled index for everyone: noisy neighbours, and no path for BYOK.

## Consequences

- Promotion between tiers is a reindex + alias change, invisible to the API.
- Isolation correctness rests on the authz compiler, tested by property-based tests and honeytoken probes.

## Revisit when

- Pooled shard hotspotting from one tenant → promote that tenant; per-tenant p95 regression in the noisy-neighbour test.
