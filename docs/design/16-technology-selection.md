# 16 — Technology Selection: What to Combine and What Not To

> Status: Draft v0.1 · Details and revisit triggers are in the [ADRs](../adr/README.md)

## 1. The stack

| Layer | Chosen | Evaluated | Deciding factor |
|---|---|---|---|
| Language / API | Python 3.12, FastAPI, Pydantic v2, uvicorn + uvloop | Go for the gateway | The ML and agent ecosystem is Python. The I/O-bound API is fine on async Python; if profiling shows the gateway CPU-bound, Go is the escape hatch |
| Streaming | Kafka (MSK; Redpanda locally) | SQS/SNS, Kinesis, Redpanda Cloud | Replay, per-key ordering, many consumer groups (ADR-0003) |
| Durable workflows | Temporal Cloud | Step Functions, LangGraph checkpointing, self-hosted Temporal | Code-first durable execution with approvals and versioning (ADR-0004) |
| Lexical + vector search | Amazon OpenSearch Service | Elasticsearch, Vespa, Milvus, Qdrant, Weaviate, pgvector | Hybrid search with in-engine ACL filters in one system (ADR-0002) |
| System of record | Aurora PostgreSQL | DynamoDB, RDS | Integrity, RLS, transactional idempotency (ADR-0005) |
| Object storage | S3 | — | Source of truth for bytes and artefacts |
| Cache | ElastiCache for Valkey | Redis OSS, MemoryDB | API-compatible and cheaper; durability is not needed |
| Agents | Thin internal library on Temporal activities | LangGraph, CrewAI, AutoGen | Bounded loops, typed tools, no second state store (ADR-0004) |
| LLM / embeddings | Bedrock (Claude Haiku / Sonnet; Titan Text v2) | Direct vendor APIs; self-hosted LLMs | In-VPC, IAM, regional controls; routing by difficulty (ADR-0010) |
| Rerank / doc-AI | Self-hosted on L4 GPUs | Cohere Rerank on Bedrock; Textract | 25–46× cheaper at volume (ADR-0008) |
| Platform | EKS + Karpenter + KEDA, Terraform, Helm, Argo CD | ECS, Fargate, CDK | GPU pools, lag-based autoscaling, GitOps |
| Observability | OpenTelemetry → AMP / Grafana, Tempo, Loki | Datadog, CloudWatch-only, Langfuse | Open standard; GenAI spans cover LLM telemetry |

## 2. Combinations to use

| Combination | Why it works |
|---|---|
| **Kafka for the document pipeline + Temporal for agent and admin workflows** | Each does what it is built for: Kafka moves millions of small, independent, replayable events cheaply. Temporal coordinates a few thousand long, branching, stateful workflows. Bulk administrative operations (reindex, tenant deletion) use Temporal to *drive* Kafka, so there is one owner per concern |
| **OpenSearch BM25 + k-NN in one index + RRF pipeline** | One query, one ACL filter, one round trip, one system to scale |
| **S3 + PostgreSQL as truth, OpenSearch as derived** | Makes the search tier disposable: reindex, migrate models, recover in DR without reprocessing documents |
| **Valkey for ephemeral coordination** (rate limits, semaphores, overlays, SSE fan-out) | Fast and cheap. Every use has a defined fallback when Valkey is down |
| **Bedrock for LLMs and embeddings + self-hosted GPUs for per-query and per-page models** | Managed where cost is per token and volume is modest; self-hosted where per-unit managed pricing explodes at volume |

## 3. Combinations to avoid

| Don't combine | Why |
|---|---|
| **OpenSearch + a second vector database** (Milvus, Qdrant, Weaviate) | Two systems holding the same chunks means two ACL implementations, app-side fusion, double ingestion writes, and consistency drift. Only revisit with B-1/B-3/B-5 evidence (ADR-0002) |
| **Temporal + LangGraph checkpointing** (or any second agent-state store) | On failure, two durable histories disagree about what happened. Pick one source of truth |
| **Kafka + SQS for the same pipeline** | Two retry, DLQ, and backpressure models for one flow. Kafka covers it, and the outbox covers Kafka outages |
| **Temporal workflows per document in the ingestion hot path** | About 30M workflow actions per day, without benefits Kafka consumers with idempotent writes don't already give |
| **Elasticsearch *and* OpenSearch** | Identical capability, two vendors, two upgrade tracks |
| **Neptune (graph DB) before graph queries need it** | Relations in PostgreSQL meet the ≤ 2-hop needs (ADR-0011) |
| **The product OpenSearch domains as the log store** | Log ingestion spikes would compete with query serving. Logs go to Loki on S3 |
| **A semantic answer cache across users** | Violates ACL isolation (ADR-0012) |
| **An LLM-observability SaaS on top of OTel from day one** | It would duplicate tracing and add a vendor that receives prompts. Add one only for a capability OTel spans cannot provide (for example, prompt management UX) |
| **Microservices per agent** | Agents are code modules executed as activities. Separate services would add network failure modes without independent scaling needs |

## 4. Rule for adding a technology

A new stateful system or major dependency needs an ADR that shows:

1. A **measured** limit of the existing stack (from a benchmark gate or production telemetry).
2. Why configuration or scaling of the existing component cannot fix it.
3. The new system's failure modes, backup and DR story, security model (ACLs!), and on-call cost.
4. An exit plan.
