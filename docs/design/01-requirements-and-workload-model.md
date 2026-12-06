# 01 — Requirements and Workload Model

> Status: Draft v0.1 · Owner: Deep Mangroliya · Last updated: 2026-12-05

This document turns the product vision into numbers the architecture can be checked against. Every number is labelled as either a **target** (what the product must achieve) or an **assumption** (what we believe the workload looks like until it is measured). Assumptions live in [`tools/capacity_model/assumptions.yaml`](../../tools/capacity_model/assumptions.yaml) and are replaced by measurements at each stage of the scale ladder (see [15 — Roadmap](15-implementation-roadmap.md)).

## 1. Product scope

The platform answers research questions over a large document corpus with **evidence-grounded, cited answers**, and runs long multi-step research and analysis workflows. Two classes of content exist, and the distinction shapes the whole design:

| Content class | Examples | Owner | Visibility | Write pattern |
|---|---|---|---|---|
| **Shared corpus** | Case law, statutes, regulations, filings, licensed commentary | Platform | Every tenant with the matching *entitlement* (subscription) | Large, steady, publisher-driven feeds |
| **Tenant corpus** | Contracts, memos, discovery productions, deal rooms | A tenant | Users of that tenant, filtered by document ACLs | Bursty uploads (a 2M-page discovery dump arrives at once) |

Users ask questions across both ("does this contract clause conflict with the latest regulation?"), so retrieval must federate the two while enforcing different authorization models.

### In scope

- Ingestion of PDF, DOCX, TXT, HTML, CSV, XLSX, email (EML/MSG), and scanned images.
- Hybrid retrieval with citations down to page and span.
- Agentic workflows: research, document analysis, comparison, verification, synthesis.
- Multi-tenancy with RBAC + ABAC, document-level ACLs, audit, retention, and deletion.

### Out of scope (v1)

- Drafting or redlining documents in place.
- Real-time collaborative editing.
- Training or fine-tuning foundation models (only embedding and reranker fine-tuning are considered, later).

## 2. Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | Ingest documents through batch upload, connector sync (S3, SharePoint, iManage-style DMS), and streaming publisher feeds. |
| FR-2 | Extract text, layout, tables, and metadata; OCR scanned pages; classify document type. |
| FR-3 | Detect duplicates and unchanged re-uploads; version documents; reprocess only what changed. |
| FR-4 | Report per-document ingestion status (received → parsed → chunked → embedded → indexed → searchable). |
| FR-5 | Answer questions with citations that resolve to document, version, page, and character span. |
| FR-6 | Run multi-step research workflows that can take minutes, survive restarts, and be cancelled. |
| FR-7 | Compare documents and versions; extract clauses, entities, obligations, dates, and amounts. |
| FR-8 | Pause workflows for human approval when an action is expensive, external, or low-confidence. |
| FR-9 | Never return, rerank, cache, cite, or send to an LLM a chunk the requesting user cannot read. |
| FR-10 | Delete a document (or a whole tenant) from every store within a defined SLA, with proof. |

## 3. Non-functional targets

| Area | Target | Notes |
|---|---|---|
| Corpus | 100M+ documents (≈1.3B chunks) | Design point; validated at 100K → 1M → 10M → 100M |
| Ingestion | 1M events/day base, 3M/day stretch; 3× peak-to-average | Ingestion capacity scales independently of query serving |
| Freshness | p95 ≤ 10 min from upload to searchable (tenant docs, non-OCR); p95 ≤ 60 min for OCR-heavy batches | Bulk discovery loads have a separate, lower-priority lane |
| Concurrency | 5,000 concurrent active sessions at peak | ≈28 user requests/s, ≈200 search QPS after fan-out |
| Quick answer latency | Time-to-first-token p95 ≤ 2.5 s; retrieval stage p95 ≤ 400 ms | Excludes LLM queueing at provider |
| Research workflow | Median ≤ 3 min; streamed progress every ≤ 5 s | Long-running by design |
| Availability | 99.9% for query API (≈43 min/month); 99.5% for ingestion | Ingestion may lag; it must not lose data |
| Durability | Zero acknowledged-document loss | Raw bytes in S3 before acknowledgement |
| RPO / RTO | RPO ≤ 15 min, RTO ≤ 4 h for regional disaster | Within-region AZ failure: no data loss, automatic failover |
| Isolation | Zero cross-tenant reads; noisy tenant cannot push another tenant's p95 over target | Enforced and tested continuously (see doc 10) |
| Cost | Platform (non-LLM) cost ≤ $0.01 per user request; ingestion ≤ $0.001 per document | LLM cost tracked separately per request |

## 4. Workload model (base case assumptions)

| Assumption | Value | Why this value | How it gets measured |
|---|---|---|---|
| Mean pages / document | 12 | Mix of short emails/memos and long contracts/opinions | Histogram from 1M-doc sample |
| Mean tokens / page | 500 | Dense legal prose | Tokenizer over sample |
| Scanned share of pages | 20% | Older filings, productions | OCR router counters |
| Pages with tables | 10% | Financial schedules, exhibits | Layout model output |
| Daily events | 1M (50% new, 50% updates) | Publisher feeds + tenant syncs | Kafka topic rates |
| No-op updates | 30% of updates | DMS re-syncs often touch metadata only | Content-hash hits |
| Changed share of an updated doc | 25% | Amendments touch a few sections | Page/chunk hash diff |
| Child chunk size | 512 tokens, 64 overlap | Starting point; tuned by retrieval eval | Eval sweep (256/384/512/768) |
| Embedding dims | 1024 | Titan Text v2 default; 512 is the first cost lever | Eval: recall@k vs dims |
| Requests per active session | One per 180 s | Reading time between questions | Product analytics |
| Quick vs research | 80% / 20% | Most questions are direct lookups | Router decisions |
| Searches per request | 3 quick, 25 research | Multi-query + iterative retrieval | Trace span counts |

### Derived load (from [`base_case_report.md`](../../tools/capacity_model/base_case_report.md))

| Quantity | Value |
|---|---|
| Embedded chunks at 100M docs | 1.32 B |
| Search disk with one replica | ≈23 TB |
| Documents processed per day (after no-op dedup) | 850K |
| Peak ingestion | ≈30 docs/s (≈11.3M chunks indexed/day) |
| Embedding tokens per day | ≈4.0 B |
| Peak user requests | ≈28/s; ≈11M/month |
| Peak search QPS | ≈206 |

## 5. What the numbers tell us before any code is written

1. **Vector memory, not text search, sets the size of the search tier.** 1.3B fp32 1024-d vectors in an in-memory HNSW graph need ≈11 TB of RAM across replicas (≈219 large nodes). Binary quantization with on-disk full-precision rescoring cuts that to ≈0.7 TB (≈14 nodes). The quantization decision is worth more than every other search tuning combined, so it is benchmarked first (doc 14).
2. **LLM inference is about 95% of run-rate cost.** At ≈$0.08 per blended request, LLM spend is ≈$880K/month against ≈$41K for the whole platform. Model routing, prompt caching, and context compression are first-class architecture, not later optimizations.
3. **Managed per-unit document AI does not fit this volume.** Textract OCR plus tables for ≈63M pages/month is ≈$240K/month, against ≈$5K for self-hosted layout/OCR models on GPUs. Managed services stay as fallbacks for hard pages.
4. **Per-query reranking APIs do not fit either.** ≈81M searches/month at $2 per 1K queries is ≈$160K/month, against ≈$6.5K for a self-hosted cross-encoder.
5. **Ingestion is bursty and must not degrade serving.** Discovery uploads arrive as millions of pages at once. Separate compute pools, separate Kafka consumer groups, write-throttled indexing, and (at scale) separate OpenSearch domains for the shared vs tenant corpus.

## 6. Open questions that change the design

| Question | Design impact |
|---|---|
| Data-residency requirements (EU/UK/CA tenants)? | Regional cells and per-region indexes; shared corpus replicated per region |
| Do tenants require customer-managed keys (BYOK)? | Per-tenant KMS keys for S3 and dedicated OpenSearch domains for those tenants |
| Is the shared corpus licensed per jurisdiction or per product? | Entitlement model granularity in the ACL filter |
| Can tenant data be sent to a hosted LLM API? | Bedrock in-VPC endpoints are assumed; a self-hosted path is designed but not built |
