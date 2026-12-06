# 08 — API Contracts and Service Boundaries

> Status: Draft v0.1 · Authoritative contract: [`api/openapi.yaml`](../../api/openapi.yaml) (OpenAPI 3.1, validated in CI)

## 1. External API surface

| Area | Endpoints | Style |
|---|---|---|
| Documents | `POST /v1/documents`, `POST /v1/documents/batches`, `GET /v1/documents`, `GET/DELETE /v1/documents/{id}`, `GET /v1/documents/{id}/versions` | REST; bytes go straight to S3 by presigned PUT, never through the API |
| Retrieval | `POST /v1/search` | Synchronous; evidence only, no generation |
| Quick answers | `POST /v1/answers` | JSON or SSE stream (`Accept: text/event-stream`) |
| Research workflows | `POST /v1/research`, `GET /v1/research/{id}`, `GET …/events` (SSE), `POST …/approval`, `POST …/cancel` | Asynchronous: 202 + handle + resumable SSE |
| Citations | `GET /v1/citations/{workflow_id}/{evidence_id}` | Resolves to document, page, and span; ACL re-checked on every read |

### Contract conventions

- **Tenant comes from the token only.** No tenant id appears in any path or body, so a client bug cannot address another tenant.
- **Idempotency.** `Idempotency-Key` is stored for 24 h in Valkey with the response hash, plus a PostgreSQL record for workflow starts. A retried `POST /v1/research` returns the same `workflow_id`. The Temporal workflow id is derived from the key as well (UUIDv5), so a race between two retries cannot start two workflows.
- **Errors.** RFC 9457 problem+json with stable `type` URIs (`/problems/rate-limited`, `/problems/budget-exceeded`, `/problems/document-too-large`, …) and `retry_after_s` where relevant.
- **Versioning.** URI major version (`/v1`). Additive changes only within v1. Breaking changes are caught in CI by an OpenAPI diff.
- **Rate limits.** Per tenant and per user token buckets in Valkey, reported in `RateLimit-*` headers. Separate limits for answers, research starts, and uploads.

### SSE event model

```
event: progress          data: {"phase":"research","task_id":"t2","message":"Searching appellate decisions (2/6)"}
event: plan              data: {"tasks":[…]}
event: awaiting_approval data: {"estimated_cost_usd":4.10,"estimated_documents":412}
event: evidence          data: {"evidence_id":"E7","title":"…","page_start":14}
event: answer.delta      data: {"text":"Under section 7.2, either party …"}
event: completed         data: {"result_url":"/v1/research/…"}
id: 42                   # every event has a monotonically increasing id (workflow_events.seq)
```

Events are written to `workflow_events` by a workflow activity, so reconnecting with `Last-Event-ID: 42` replays from PostgreSQL. Live events are fanned out through Valkey pub/sub to whichever API pod holds the connection.

## 2. Internal service boundaries

```mermaid
flowchart LR
  subgraph Public
    API[gateway-api]
  end
  subgraph Internal
    RET[retrieval module]
    WF[agent-workers]
    CP[control-plane]
    ING[ingest-workers]
    GPU[gpu-inference]
  end
  API -- in-process call --> RET
  API -- Temporal client --> WF
  WF -- in-process call --> RET
  RET -- HTTP/gRPC --> GPU
  ING -- HTTP/gRPC --> GPU
  ING -- Kafka --> ING
  CP -- Kafka acl.changed / tenant.* --> ING
  API -- read-only SQL --> PG[(PostgreSQL)]
  CP -- read/write SQL --> PG
  ING -- read/write SQL --> PG
```

| Boundary | Contract | Ownership rule |
|---|---|---|
| gateway-api → retrieval | `RetrievalService` Python protocol (doc 05 §1) | Retrieval owns query construction. Callers never write raw OpenSearch queries |
| gateway-api → workflows | Typed Temporal workflow inputs and outputs (`akp_workflows.contracts`), with signals, queries, and updates | Workflows own `workflow_runs` writes. The API only reads them |
| control-plane → everyone | `tenant.*` and `acl.changed` Kafka events | Control plane is the only writer of tenants, principals, entitlements, and ACLs |
| ingest-workers ↔ ingest-workers | Pipeline event schemas | Each stage owns its output artefact. Only the status projector writes `ingestion_status` |
| * → gpu-inference | gRPC (protobuf) `DocAI.Analyze(pages[])`, TEI `/rerank` | Model servers are stateless and have no data access beyond the request |
| * → Bedrock | `LLMPort` with model routing and usage accounting | One adapter. No direct SDK calls elsewhere (enforced by import-linter) |

**Data ownership principle.** Each table has exactly one writing component. Readers use read replicas through repository interfaces. This keeps the database shared without turning it into an integration point: if a component is later extracted with its own database, the write boundary is already clean.

## 3. Tool contracts for agents

Tools are Python functions with Pydantic input and output models. Their JSON Schemas are exported to the LLM. Three examples:

```python
class SearchInput(BaseModel):
    query: str = Field(max_length=1000)
    filters: StructuredFilters | None = None
    as_of: date | None = None
    top_k: int = Field(default=10, le=30)
    corpora: set[Literal["shared", "tenant"]] | None = None
    # no tenant_id / user_id / acl fields: the principal is injected from the activity context

class GetSectionInput(BaseModel):
    document_id: UUID
    section_path: str | None = None
    page_range: tuple[int, int] | None = None
    max_tokens: int = Field(default=2000, le=6000)

class CompareVersionsInput(BaseModel):
    document_id: UUID
    from_version: int
    to_version: int
    sections: list[str] | None = None
```

Every tool result carries `evidence_ids` registered in the workflow's evidence ledger. That is how the synthesis agent can cite something it never retrieved itself.
