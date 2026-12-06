# ADR-0005: Aurora PostgreSQL as the system of record

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Catalog, versions, ACLs, entitlements, workflow metadata and audit need transactions, referential integrity, flexible queries and tenant isolation.

## Decision

Aurora PostgreSQL, hash-partitioned by `tenant_id`, with row-level security on every tenant table, read replicas, and Global Database for DR. No document text or vectors are stored in it.

## Alternatives considered

- DynamoDB: scales effortlessly, but ACL joins, relational integrity and ad-hoc audits are harder.
- RDS PostgreSQL: cheaper per instance; slower failover and no Global Database.

## Consequences

- Idempotency through unique constraints in the same transaction as effects.
- Write throughput of a single writer is the long-term limit (cells address it).

## Revisit when

- Writer CPU or IOPS above 60% sustained at the 100M stage → move processed_events out, then consider cells.
