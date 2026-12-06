# ADR-0001: Modular monorepo with five deployables, split by scaling profile

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

The platform has ingestion, query, agent, GPU-inference and admin workloads with different load shapes. A microservice per business noun (one per agent, one per pipeline stage) multiplies deployment, versioning and network-failure surface. A single monolith cannot scale ingestion apart from serving.

## Decision

One Python monorepo with bounded-context packages and enforced import rules (ports and adapters). Five deployables: `gateway-api`, `agent-workers`, `ingest-workers` (one image, role by env var), `gpu-inference`, `control-plane`. Retrieval is an in-process module until profiling justifies `retrieval-svc`.

## Alternatives considered

- Microservices per agent / per stage: more network hops and contracts, with no independent scaling need behind them.
- Single deployable: ingestion bursts would compete with serving for CPU and memory.

## Consequences

- Clear scaling knobs per plane; shared domain code; one CI pipeline.
- Requires discipline: import-linter contracts in CI keep the boundaries real.

## Revisit when

- A module's CPU share exceeds ≈40% of its host, or it needs its own SLO or release cadence → extract it.
