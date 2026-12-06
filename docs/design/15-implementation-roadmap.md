# 15 — Implementation Roadmap

> Status: Draft v0.1

## 1. Strategy

Design for 100M documents, build for 100K, and prove each order of magnitude before claiming it. Each phase ends with a measurable exit gate and a written **predicted versus measured** record (doc 14 §4). The phases follow the vision document, mapped onto the scale ladder:

```mermaid
gantt
  dateFormat  YYYY-MM-DD
  title Phases and scale stages (indicative; one engineer, evenings and weekends ≈ ×2)
  section Build
  P1 Foundation            :p1, 2026-12-14, 4w
  P2 Advanced retrieval    :p2, after p1, 4w
  P3 Agentic intelligence  :p3, after p2, 5w
  P4 Enterprise readiness  :p4, after p3, 4w
  P5 Distributed scale     :p5, after p4, 4w
  P6 Performance and reliability :p6, after p5, 3w
  section Scale ladder
  100K docs                :milestone, after p1, 0d
  1M docs                  :milestone, after p2, 0d
  10M docs                 :milestone, after p5, 0d
  100M docs (time-boxed run) :milestone, after p6, 0d
```

## 2. Phases

### Phase 1 — Foundation (100K documents, local + dev)

**Build:** monorepo skeleton (uv workspace, ruff, mypy strict, import-linter contracts); `docker compose` environment; PostgreSQL schema + migrations; S3 (MinIO) artefact layout; Kafka (Redpanda) pipeline with the shared stage runner; normalize → parse (born-digital PDF, DOCX, HTML) → structure-aware chunker → Titan embeddings → OpenSearch indexing; ingestion status API; basic `/v1/search` (BM25 + k-NN as separate legs).

**Exit gate:**
- 100K public documents ingested through the pipeline; status visible per document.
- Idempotency suite passes: duplicate deliveries and replays produce zero duplicates (B-10 small).
- Chunker golden-document snapshot tests are in place.
- First predicted-vs-measured record: docs/s per stage, chunks per document, index size.

### Phase 2 — Advanced retrieval (1M documents)

**Build:** hybrid query + RRF pipeline; legal analyzers and synonyms; reranker (TEI, CPU locally, GPU in dev); query understanding + multi-query; parent expansion and extractive compression; version collapse; document-level index (`find_documents`); entity extraction + entity filters; citation graph (PostgreSQL); temporal filters; evidence and citation model with span resolution; quick-answer endpoint with SSE and citations. **Eval harness** (doc 13) with LegalBench-RAG / CUAD baselines and the first 200 golden items.

**Exit gate:** B-1, B-2, B-12, B-13 run and decided; R@20 and nDCG@10 baselines published; quick answer p95 TTFT measured at 1M documents.

### Phase 3 — Agentic intelligence

**Build:** Temporal workflows (`ResearchWorkflow`, `DocumentAnalysisWorkflow`, `CompareWorkflow`); thin agent library (tool registry, schema validation and repair, model routing, usage accounting); Planner, Research, Document Analysis, Synthesis, and Verification agents; evidence ledger; approvals; cancellation; budgets; the `contract_review.v1` specialist as the first plug-in; progress events over SSE.

**Exit gate:** agent task suite completion ≥ 85%; faithfulness ≥ 0.95; citation precision ≥ 0.95; hallucination ≤ 2%; chaos test (kill workers mid-run) shows 100% completion without duplicated side effects; cost per research workflow measured against the $0.29 model.

### Phase 4 — Enterprise readiness

**Build:** OIDC federation; RBAC roles + Cedar action policies; ACL model with the authz compiler (property-based equivalence tests); RLS; per-tenant KMS keys and buckets; revocation fast path + overlay; audit log with hash chain; deletion workflow and certificates; retention and legal hold; PII tagging; OTel tracing across HTTP, Kafka, and Temporal; dashboards and SLO alerts; honeytoken tenants.

**Exit gate:** cross-tenant suite 100% pass; revocation p95 ≤ 60 s; deletion SLA met; threat model reviewed; SLO dashboards live.

### Phase 5 — Distributed scale (10M documents on AWS staging)

**Build:** Terraform for the AWS topology (doc 09); EKS with Karpenter and KEDA; MSK; OpenSearch with two domains; tenant routing and dedicated-index promotion; bulk lane; GPU node pools; caches; per-tenant concurrency and quota controls; Argo CD + Rollouts.

**Exit gate:** B-3, B-4, B-5, B-6, B-7, B-8, B-9, B-11 at 10M documents; noisy-neighbour scenario passes; capacity model re-baselined with measured values.

### Phase 6 — Performance and reliability (100M, time-boxed)

**Build/run:** synthetic expansion to 100M; full benchmark suite; 24 h soak; chaos programme; DR drill (snapshot restore + replay, Aurora Global failover, Temporal namespace failover); cost optimization pass (Savings Plans modelling, routing changes, dims and quantization tuning).

**Exit gate:** published `stage-100M.md` with predicted vs measured memory, latency, throughput, recall, and cost per query and per document; DR RTO and RPO measured; the design changes made because of the measurements recorded as ADRs.

**Budget note:** the 100M run is the only expensive phase. At about $41K/month of platform cost (doc 11, LLMs stubbed), a 10-day time-boxed run costs ≈$13–15K of infrastructure plus about $15K one-time embedding and doc-AI spend. Options to reduce it: run 100M with 512-dimension vectors, run only the search tier at 100M (ingest via the bulk lane from pre-computed embeddings), or stop at a 30M run and extrapolate with the model.

## 3. First two weeks (concrete backlog)

1. Repository skeleton, CI (lint, type check, unit tests, import-linter, OpenAPI and JSON Schema validation), pre-commit.
2. `docker compose` with Redpanda, OpenSearch 2.19, PostgreSQL 16, MinIO, Valkey, and the Temporal dev server; `make up` / `make seed`.
3. Apply `001_core.sql` through migrations. Repository base class that sets `akp.tenant_id` per transaction, plus an RLS test.
4. Stage runner with the idempotency ledger. Contract tests for `pipeline-events.schema.json`.
5. Normalize stage (hash, version decision) + parse stage for born-digital PDF and DOCX → `parsed.json`.
6. Chunker v1 + golden snapshots for 20 hand-picked documents (a contract, an opinion, a statute, a 10-K excerpt, an email thread).
7. Embed stage (Titan v2, batching, embedding reuse by hash) + index stage with external versioning.
8. Load 100K CourtListener and EDGAR documents. Write `docs/benchmarks/stage-100K.md`.

## 4. What this project demonstrates

| Claim | Evidence produced |
|---|---|
| "Designed for 100M documents" | Capacity model + four predicted-vs-measured stage reports |
| "Hybrid retrieval beats vectors on legal text" | B-2 per-slice results |
| "Answers are grounded and cited" | Faithfulness, citation precision and recall, hallucination rate, per release |
| "Multi-tenant and secure" | Property-based authz equivalence, cross-tenant suite, honeytoken probes, revocation latency |
| "Fault-tolerant" | Chaos results: zero duplicates, 100% workflow completion under worker loss, measured DR RTO and RPO |
| "Cost-aware" | Cost per query, per workflow, and per document, plus the build-vs-buy decisions backed by numbers (doc 11 §5) |
