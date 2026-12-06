# 03 — Component Architecture

> Status: Draft v0.1

## 1. Code organization

One repository, one Python package per bounded context. A small number of entrypoints build into the five deployables. Dependencies point inward (ports and adapters): domain code never imports `boto3`, `opensearchpy`, or `temporalio`.

```
akp/
├── pyproject.toml                # uv workspace; Python 3.12; strict mypy; ruff
├── packages/
│   ├── akp_core/                 # shared kernel: ids, tenancy context, errors, settings, telemetry
│   ├── akp_authz/                # principals, entitlements, ACL model, filter compiler (pure)
│   ├── akp_catalog/              # documents, versions, ingestion status (domain + PG repository)
│   ├── akp_ingest/               # pipeline stages as pure functions + Kafka stage runner
│   │   ├── stages/{normalize,parse,docai_client,chunk,enrich,embed,index}.py
│   │   └── runner.py             # idempotent consume → process → produce loop
│   ├── akp_retrieval/            # query understanding, hybrid search, fusion, rerank, context builder
│   ├── akp_agents/               # agent definitions, tool registry, prompts, output schemas
│   ├── akp_workflows/            # Temporal workflows + activities (thin wrappers around agents/tools)
│   ├── akp_citations/            # span resolution, quote verification, citation rendering
│   ├── akp_eval/                 # offline eval harness, datasets, metrics
│   └── akp_adapters/             # OpenSearch, S3, Kafka, Bedrock, Valkey, PG implementations of ports
├── services/
│   ├── gateway_api/              # FastAPI app (REST + SSE)
│   ├── control_plane/            # tenants, entitlements, connectors, ACL sync
│   ├── ingest_worker/            # entrypoint: ROLE=normalize|parse|chunk|embed|index|status
│   ├── agent_worker/             # Temporal worker entrypoint
│   └── gpu_inference/            # doc-AI model server (reranker uses TEI image directly)
├── schemas/                      # Postgres migrations, OpenSearch templates, event JSON Schemas
├── api/openapi.yaml
├── deploy/                       # Terraform (AWS) + Helm charts + Argo CD apps
└── tests/{unit,contract,integration,e2e,load,chaos}
```

**Rules enforced in CI** (import-linter contracts):

- `akp_authz` imports nothing except `akp_core`. It is pure and exhaustively unit-tested.
- Only `akp_adapters` may import cloud SDKs.
- `akp_workflows` may import `akp_agents` but not adapters. Activities receive ports by dependency injection, so workflow code stays deterministic.

## 2. Components

Each component below lists what it does, its interfaces, how it scales, how it fails, and how it recovers.

### 2.1 gateway-api

| Aspect | Design |
|---|---|
| Responsibilities | Authenticate (JWT from the tenant IdP via OIDC), build `PrincipalContext`, rate-limit per tenant/user, serve REST, stream answers and workflow progress over SSE, start/signal/cancel Temporal workflows, generate presigned upload URLs |
| Interfaces | `api/openapi.yaml`; outbound to retrieval module, Bedrock, Temporal, PostgreSQL (read replicas for reads), Valkey |
| Scaling | HPA on in-flight requests and CPU. Stateless; SSE connections are resumable via `Last-Event-ID` backed by workflow event logs, so pods can drain |
| Bottlenecks | SSE connection count per pod (≈5K with uvicorn + uvloop; measure); Bedrock throttling |
| Failure | Pod loss drops SSE streams. Clients reconnect and replay from the last event id. Bedrock throttling triggers fallback (Sonnet → secondary region via cross-region inference profile → graceful "degraded" answer) |
| Recovery | No local state. Readiness probes gate traffic. PodDisruptionBudget keeps ≥ 66% available |

### 2.2 Retrieval module

| Aspect | Design |
|---|---|
| Responsibilities | Query understanding (rewrite, expansion, filters extraction), ACL filter compilation, parallel hybrid search across shared + tenant domains, fusion (RRF), reranking, parent expansion, contextual compression, citation candidate assembly |
| Interfaces | `RetrievalService.retrieve(RetrievalRequest, PrincipalContext) -> EvidenceSet` (doc 05). Used in-process by the API and by agent tools |
| Scaling | Scales with its host. Extracted into `retrieval-svc` when its CPU share exceeds ≈40% of API pods or agent workers need a separate SLO |
| Bottlenecks | OpenSearch k-NN p99 under filters; reranker GPU queue |
| Failure | One domain timing out returns partial results flagged `coverage: partial`, never silently. Reranker down: fall back to fused order with a lower confidence score |
| Recovery | Per-domain circuit breakers; hedged requests on the k-NN leg after the p90 latency |

### 2.3 Ingestion stages

All stages share one **stage runner**: consume a batch → for each event, check the idempotency key → run the pure stage function → write artefacts to S3 → produce output events → commit offsets. Doc 04 covers the transactional details.

| Stage | Work | Compute | Scales on |
|---|---|---|---|
| normalize | Fetch bytes, SHA-256, MIME sniff, malware scan hook, dedup and version decision, catalog row | CPU, I/O | `doc.received` lag |
| parse | Native extraction (PDF text layer, DOCX, HTML, XLSX, EML); per-page classification of text vs scanned vs complex layout | CPU | `doc.normalized` lag |
| doc-AI (GPU service) | Layout detection, OCR, table structure, reading order; synchronous batched RPC from parse | L4 GPU | GPU utilization |
| chunk + enrich | Structure-aware hierarchical chunking, entity extraction (NER + rules: citations, parties, dates, amounts), doc classification, page-span mapping | CPU (+ small Haiku calls for doc-level summary, batched) | `doc.parsed` lag |
| embed | Batch chunks (up to the provider max), call Bedrock, retry and throttle-aware; skip chunks whose `content_hash` already has an embedding for the active model | I/O | `doc.chunked` lag |
| index | Bulk upsert to OpenSearch with `version` external versioning; delete chunks from superseded version | I/O | `doc.embedded` lag; OpenSearch write rejections |
| status | Project pipeline events into `ingestion_status`; emit webhooks and notifications | CPU-light | all topics |

### 2.4 gpu-inference

- **Doc-AI server.** A layout + OCR + table-structure model pipeline, packaged behind a batching HTTP/gRPC server. The model choice is benchmark-driven among open models such as a Docling-class layout and table pipeline with PaddleOCR or docTR-class OCR, and stays behind the `DocAIPort` so models can change. Low-confidence pages escalate to Textract `AnalyzeDocument` (capped by a budget per tenant per day).
- **Reranker.** A cross-encoder (bge-reranker-v2-m3 class to start) served with Hugging Face Text Embeddings Inference. It is fine-tuned on in-domain judgements after Phase 2.
- **Scaling.** Karpenter GPU node pool (g6.xlarge). Doc-AI runs on Spot with on-demand fallback, because its work is retryable. Reranker runs on-demand, because it is latency-critical.

### 2.5 agent-workers (Temporal)

| Aspect | Design |
|---|---|
| Responsibilities | Execute `ResearchWorkflow`, `DocumentAnalysisWorkflow`, `CompareWorkflow`, `BulkReviewWorkflow`; run agent activities; enforce tool permissions; record cost |
| Isolation | Separate task queues per tenant tier (`agents-standard`, `agents-premium`, `agents-bulk`). Per-tenant concurrency caps through a token bucket checked at workflow start and before each LLM activity |
| Scaling | KEDA on task-queue backlog (Temporal metrics) |
| Failure | Worker crash: Temporal retries the in-flight activity on another worker. Activities are idempotent by `(workflow_id, activity_id, attempt-insensitive key)`. Non-retryable errors (authz denied, schema violation after N repairs) fail fast |
| Recovery | Workflow state is in Temporal. Workers are stateless. Code changes use Temporal worker versioning so in-flight workflows finish on the old code |

### 2.6 control-plane

Tenant lifecycle (provision → active → suspended → offboarding → purged), entitlement management for the shared corpus, connector configuration, ACL synchronisation from source systems (group memberships and document ACLs), and per-tenant settings (models allowed, data residency, retention). Low traffic, high blast radius. It is deployed separately, and admin endpoints require step-up auth.

## 3. Cross-cutting libraries

| Library | Purpose |
|---|---|
| `akp_core.tenancy` | `TenantContext` propagated through contextvars, Kafka headers, Temporal headers, and OTel baggage. A missing tenant context raises before I/O |
| `akp_core.idempotency` | `IdempotencyStore` over PostgreSQL (`processed_events` table) with `INSERT … ON CONFLICT DO NOTHING` semantics |
| `akp_core.telemetry` | OTel tracer/meter setup; GenAI semantic-convention attributes; cost attribution (`tenant_id`, `workflow_id`, `model`, tokens in/out/cached) |
| `akp_core.resilience` | Timeouts, retries with jitter, circuit breakers, bulkheads (bounded semaphores per downstream) |
| `akp_core.settings` | Pydantic settings. Config only from env and AWS Secrets Manager; no secrets in images |

## 4. Interfaces between components (summary)

| From → To | Style | Contract |
|---|---|---|
| Client → gateway-api | REST + SSE | `api/openapi.yaml` (doc 08) |
| Ingestion stage → stage | Kafka events (claim-check) | `schemas/events/pipeline-events.schema.json` |
| API ↔ agent workflows | Temporal start / signal / query / update | Typed dataclasses in `akp_workflows.contracts` |
| Agents → tools | In-process typed tool registry | Pydantic input/output models; JSON Schema exported for the LLM |
| Services → search | OpenSearch REST through the adapter | `schemas/opensearch/chunks-v1.template.json` |
| Services → catalog | SQL through repositories | `schemas/postgres/001_core.sql` |

Contract tests run in CI for every boundary: event schemas are checked for backward compatibility, OpenAPI diff is checked for breaking changes, and the index template is validated against a local OpenSearch.
