# Agentic Knowledge Platform

An enterprise-scale agentic RAG platform for document research and analysis. It is inspired by legal research assistants such as Thomson Reuters CoCounsel and designed for **100M+ documents, millions of ingestion events per day, and thousands of concurrent users across isolated tenants**.

> **Status: design phase.** This repository currently holds the system design package: 16 design documents, 12 ADRs, schemas, the API contract, and a reproducible capacity and cost model. Implementation follows the roadmap in [doc 15](docs/design/15-implementation-roadmap.md) and is validated at 100K → 1M → 10M → 100M documents.

## The design in one page

**Shape.** There are three independently scaled planes on AWS:

- **Ingestion**: Kafka-driven, idempotent stages on CPU and GPU pools.
- **Query serving**: FastAPI with hybrid retrieval on OpenSearch and a self-hosted cross-encoder reranker.
- **Agent execution**: Temporal workflows running Planner, Research, Analysis, Synthesis, and Verification agents.

S3 and Aurora PostgreSQL are the source of truth. OpenSearch is derived state that can always be rebuilt.

**Five findings that shaped the design** (from [`tools/capacity_model`](tools/capacity_model/)):

1. **Vector memory decides the search tier.** 1.3B chunk vectors need ≈11 TB of RAM as fp32 HNSW (≈219 nodes), but ≈0.7 TB with binary quantization and on-disk rescoring (≈14 nodes). That makes benchmark B-1 the first gate.
2. **LLM inference is ≈95% of the run-rate.** That is ≈$0.08 per blended request against ≈$0.004 of platform cost. Model routing, prompt caching, and context compression are core architecture.
3. **Managed per-unit services don't survive this volume.** Textract (≈$243K/month) and Cohere Rerank (≈$163K/month) give way to self-hosted models on L4 GPUs (≈$12K/month for both).
4. **BM25 is non-negotiable for legal text.** Citations, section numbers, defined terms, and party names are where dense retrieval fails. Hybrid search with RRF runs in a single engine.
5. **Authorization has to come before relevance.** ACL filters run inside both search legs. Everything downstream (reranker, cache, LLM, citations) sees only authorized evidence, and this is proven by property-based tests and honeytoken tenants in production.

**Platform run-rate at 100M documents (base case):** ≈$41K/month infrastructure + ≈$878K/month LLM inference for 11M requests/month. See [doc 11](docs/design/11-capacity-and-cost.md) for the line items, sensitivity, and build-vs-buy analysis.

## Reading order

| # | Document | What it answers |
|---|---|---|
| 01 | [Requirements and workload model](docs/design/01-requirements-and-workload-model.md) | What "100M documents, thousands of users" means in numbers |
| 02 | [High-level architecture](docs/design/02-high-level-architecture.md) | Planes, containers, deployables, and what is deliberately left out |
| 03 | [Component architecture](docs/design/03-component-architecture.md) | Code layout, each component's scaling, failure, and recovery |
| 04 | [Ingestion and indexing](docs/design/04-ingestion-and-indexing.md) | Pipeline, exactly-once effects, versioning, chunking, backpressure, deletion |
| 05 | [Retrieval and query execution](docs/design/05-retrieval-and-query-execution.md) | Hybrid search, fusion, reranking, advanced modes, index design, engine evaluation |
| 06 | [Agents and orchestration](docs/design/06-agents-and-orchestration.md) | Agent boundaries, Temporal execution, verification, isolation, why not LangGraph |
| 07 | [Data models](docs/design/07-data-models.md) | Stores, schema decisions, artefact formats, evolution rules |
| 08 | [API contracts and service boundaries](docs/design/08-api-contracts-and-service-boundaries.md) | Public API, SSE model, internal contracts, tool schemas |
| 09 | [Deployment architecture](docs/design/09-deployment-architecture.md) | AWS topology, environments, workload isolation, cells, release safety |
| 10 | [Security and tenant isolation](docs/design/10-security-and-tenant-isolation.md) | Threat model, authz compiler, enforcement points, revocation, audit, PII |
| 11 | [Capacity and cost](docs/design/11-capacity-and-cost.md) | Sizing math, run-rate, unit economics, sensitivity |
| 12 | [Failure modes and DR](docs/design/12-failure-modes-and-disaster-recovery.md) | Failure-mode analysis, degradation modes, RPO/RTO, backups, chaos |
| 13 | [Evaluation and observability](docs/design/13-evaluation-and-observability.md) | Datasets, metrics, release gates, telemetry, SLOs |
| 14 | [Benchmarking and load testing](docs/design/14-benchmarking-and-load-testing.md) | Benchmark gates B-1…B-13, load scenarios, scale-ladder protocol |
| 15 | [Implementation roadmap](docs/design/15-implementation-roadmap.md) | Six phases, exit gates, first-two-weeks backlog |
| 16 | [Technology selection](docs/design/16-technology-selection.md) | What to combine, what not to, and the bar for adding anything |
| — | [ADRs](docs/adr/README.md) | 12 decisions with alternatives and revisit triggers |
| — | [Implementation guides](docs/guides/phase-1/00-phase-1-overview.md) | Step-by-step guides per phase and pipeline (Phase 1 in progress) |

## Artefacts

| Path | Contents | Checked |
|---|---|---|
| [`api/openapi.yaml`](api/openapi.yaml) | Public API (OpenAPI 3.1) | Validated with `openapi-spec-validator` |
| [`schemas/postgres/001_core.sql`](schemas/postgres/001_core.sql) | System-of-record schema with partitioning and RLS | Applied cleanly to PostgreSQL 16; RLS isolation tested |
| [`schemas/opensearch/`](schemas/opensearch/) | Chunk index template (hybrid, on-disk binary vectors, legal analyzers) and the RRF search pipeline | JSON validated; to be applied to OpenSearch 2.19 in Phase 1 |
| [`schemas/events/pipeline-events.schema.json`](schemas/events/pipeline-events.schema.json) | Kafka event contracts (JSON Schema 2020-12) | Meta-schema valid; sample event validated |
| [`tools/capacity_model/`](tools/capacity_model/) | Capacity and cost model + base-case report | Runs; every number in doc 11 comes from it |

## Technology at a glance

Python · FastAPI · Kafka (MSK / Redpanda) · Temporal · OpenSearch (BM25 + Faiss HNSW) · Aurora PostgreSQL · S3 · Valkey · Amazon Bedrock (Claude, Titan Embeddings) · self-hosted cross-encoder and doc-AI on L4 GPUs · EKS + Karpenter + KEDA · Terraform · Argo CD · OpenTelemetry + Grafana.
