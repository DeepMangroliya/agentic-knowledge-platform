# 02 — High-Level Architecture

> Status: Draft v0.1

## 1. Architectural stance

Four principles drive most decisions in this package:

1. **Planes scale independently.** Ingestion, query serving, and agent execution have different load shapes (bursty and throughput-bound; latency-bound; long-running and stateful). They get separate compute pools, separate queues, and, at scale, separate search domains. An ingestion spike must never move query p95.
2. **Few distributed systems, each justified by a number.** The platform runs on exactly five stateful systems: S3, Aurora PostgreSQL, OpenSearch, Kafka (MSK), and Temporal. Valkey is a cache whose loss is a performance event, not a correctness event. A sixth system needs an ADR showing a measured limit of the existing five (ADR-0001).
3. **Authorization happens before relevance.** Every candidate set is ACL-filtered *inside* the search engine query. Nothing an LLM, reranker, cache, or citation sees has skipped that filter (doc 10).
4. **Agents get judgement; code gets everything else.** Agents decide what to look for and how to reason about it. Deterministic services handle parsing, chunking, permissions, citation resolution, retries, and state. An LLM is never asked to do what a function can do reliably (doc 06 §2).

## 2. System context

```mermaid
flowchart LR
  user([Enterprise users<br/>web app, Word add-in, API]) -->|OIDC/SAML SSO| platform
  admin([Tenant admins]) --> platform
  idp[[Tenant identity providers<br/>Okta / Entra ID]] -. federation .-> platform
  dms[[Tenant content sources<br/>DMS, SharePoint, S3, email]] -->|connectors / upload| platform
  pub[[Licensed content publishers<br/>case law, statutes, filings]] -->|bulk + streaming feeds| platform
  platform[["Agentic Knowledge Platform"]] -->|in-VPC inference| bedrock[[Amazon Bedrock<br/>Claude Haiku / Sonnet, Titan Embed]]
  platform -->|audit export| siem[[Tenant SIEM]]
```

## 3. Container view

```mermaid
flowchart TB
  waf[AWS WAF + ALB] --> api

  subgraph Serving["Query & Agent plane · latency-bound"]
    direction LR
    api["gateway-api<br/>FastAPI · authn/z · REST + SSE"]
    aw["agent-workers<br/>Temporal workers · agents + tools"]
    ret["retrieval module<br/>hybrid search · fusion · context"]
    rerank["reranker<br/>cross-encoder · L4 GPUs"]
    api -->|start / signal / query| temporal[("Temporal Cloud")]
    temporal <--> aw
    api --> ret
    aw -->|tool calls| ret
    ret --> rerank
  end

  subgraph Ingest["Ingestion plane · throughput-bound · stages linked by Kafka topics"]
    direction LR
    up["intake"] --> norm["normalize"] --> parse["parse"] --> chunk["chunk + enrich"] --> embed["embed"] --> idx["index"]
    parse <--> docai["doc-AI<br/>L4 GPUs"]
  end

  subgraph Data["Data plane"]
    direction LR
    s3[("S3<br/>source of truth")]
    pg[("Aurora PostgreSQL<br/>catalog · ACLs · status")]
    kafka[("MSK Kafka")]
    os[("OpenSearch<br/>shared + tenant domains")]
    cache[("Valkey<br/>ACL-scoped caches")]
  end

  llm[[Amazon Bedrock<br/>Claude · Titan Embed]]

  ret --> os
  ret --> cache
  api --> pg
  aw --> llm
  api -->|quick answers| llm
  Ingest -->|artefacts| s3
  Ingest -->|events| kafka
  Ingest -->|versions · status| pg
  idx --> os
  embed --> llm
```

### Deployables

The code lives in **one Python monorepo with shared domain packages**. It ships as **five deployables**, split by scaling profile, not by business noun:

| Deployable | Scaling signal | Why it is separate |
|---|---|---|
| `gateway-api` | Request rate, p95 latency | Stateless, latency-critical, holds SSE connections |
| `agent-workers` | Temporal task-queue backlog | Long-running, memory-heavy, needs different timeouts and isolation per tenant tier |
| `ingest-workers` (one image, roles set by env var) | Kafka consumer lag per topic | Throughput-bound and bursty; each role scales on its own topic lag |
| `gpu-inference` (doc-AI models, reranker) | GPU utilization, queue depth | GPU node pools, separate cost profile |
| `control-plane` (tenants, entitlements, connectors, ACL sync) | Low traffic | Admin blast radius kept apart from serving |

`retrieval` starts as an in-process module of `gateway-api` and `agent-workers`. It becomes its own service only when profiling shows its CPU (fusion, filtering, cache) needs to scale apart from the API (ADR-0001).

## 4. Request paths at a glance

| Path | Hops | Latency budget (p95) |
|---|---|---|
| Quick answer | API → authz → query understanding (Haiku) → hybrid retrieve (both domains in parallel) → rerank → context build → Sonnet stream | First token ≤ 2.5 s |
| Research workflow | API → Temporal `ResearchWorkflow` → plan → parallel research activities → analysis → synthesis → verification → result | Minutes; progress events ≤ 5 s apart |
| Document ingest | Upload → S3 (ack) → Kafka → normalize → parse/doc-AI → chunk → embed → index → searchable | ≤ 10 min (non-OCR) |

Doc 04 covers ingestion, doc 05 covers retrieval, and doc 06 covers agents, each with sequence diagrams.

## 5. Why this shape: alternatives considered

| Decision | Chosen | Alternatives | Reason |
|---|---|---|---|
| Service granularity | Modular monorepo with 5 deployables | Microservice per agent or stage; one monolith | Split only where the scaling profile differs (ADR-0001) |
| Retrieval engine | OpenSearch only (BM25 + k-NN + filters in one query) | OpenSearch + Milvus/Qdrant; Vespa | One system does hybrid search with ACL filtering in a single round trip. A second engine would double the ACL surface (ADR-0002) |
| Pipeline transport | Kafka (MSK) | SQS + SNS; Kinesis; Temporal per document | Ordering per document key, replay, and many consumer groups at low cost (ADR-0003) |
| Durable execution | Temporal for agent workflows and admin operations only | LangGraph checkpointer; Step Functions; Temporal for ingestion too | Code-first durable state for long, branching, human-in-the-loop workflows. Kept off the per-document hot path for cost (ADR-0004) |
| System of record | Aurora PostgreSQL | DynamoDB | Relational integrity for catalog, versions, and ACLs; row-level security as defence in depth (ADR-0005) |
| Shared vs tenant corpus | Two OpenSearch domains | One domain | Write-heavy tenant ingestion is kept apart from the read-heavy shared corpus. Different scaling and upgrade cadence (ADR-0006) |

## 6. What is deliberately *not* in the architecture

- **No separate vector database.** OpenSearch handles it until a benchmark shows it cannot (ADR-0002 gives the measurable trigger).
- **No graph database in v1.** Entities and relationships live in PostgreSQL tables and OpenSearch fields. Graph traversal needs are measured before adding Neptune (ADR-0011).
- **No LangGraph checkpointing inside Temporal.** Two durable-state systems for one workflow would disagree on failure (ADR-0004).
- **No cross-user answer cache.** Two users who ask the same question can be entitled to different evidence (doc 10).
- **No per-document Temporal workflows.** About 30M workflow actions a day would cost more and add more operational work than Kafka consumers with idempotent writes.
