# 13 — Evaluation and Observability

> Status: Draft v0.1

Quality, reliability, and cost are measured with the same discipline as latency. A change to a prompt, model, chunker, analyzer, or index setting ships only if the eval suite says it is at least as good, and production telemetry keeps confirming it.

## 1. Evaluation datasets

| Dataset | Source | Size target | Used for |
|---|---|---|---|
| **Public legal starting sets** | LegalBench-RAG (retrieval over legal documents); CUAD (contract clause annotations) | As published | Phase 1–2 baselines before in-domain data exists |
| **Golden QA set** | Domain experts write questions over a fixed snapshot of the corpus and mark the supporting spans (document, page, span) plus a reference answer | 500 → 2,000 | Retrieval and answer metrics, release gates |
| **Synthetic QA set** | An LLM generates question/span pairs from sampled chunks; a cheap filter checks answerability; humans spot-check 10% | 20K | Retrieval tuning (chunk size, RRF k, dims, quantization) at volume |
| **Hard-case suites** | Exact citations, defined terms, negation, temporal ("as of 2019"), multi-hop, conflicting sources, "no answer exists" | 50–200 each | Regression tests for known failure classes |
| **Agent task suite** | End-to-end research and analysis tasks with rubric-graded outputs | 100 → 300 | Agent completion, verification, cost per task |
| **Security suites** | Cross-tenant canaries, ACL-revocation cases, prompt-injection documents | 300+ | Must be 100% pass; any failure blocks release |

Datasets are versioned (DVC or S3 + a manifest) and pinned to a corpus snapshot, so scores are comparable across releases.

## 2. Metrics

### Retrieval

| Metric | Definition | Gate (Phase 2 target, re-baselined per stage) |
|---|---|---|
| Recall@k (k = 20, 100) | Share of gold spans whose chunk appears in the top-k | R@20 ≥ 0.85 |
| nDCG@10 | Graded relevance with position discount | ≥ 0.65 |
| MRR | Reciprocal rank of the first relevant chunk | Tracked |
| Context relevance | Share of context tokens judged relevant (LLM judge, calibrated) | ≥ 0.6 |
| Evidence coverage | Share of the gold answer's required facts present in the final context | ≥ 0.9 |
| Quantization recall loss | R@100(binary + rescore) − R@100(fp32) | ≥ −0.03 (ADR-0002 trigger) |

### Generation and verification

| Metric | Definition | Gate |
|---|---|---|
| Answer correctness | Rubric-graded against the reference: LLM judge calibrated to experts (Cohen's κ ≥ 0.7 on a 200-item overlap set) | No regression > 1 pt |
| Faithfulness | Share of answer claims entailed by the cited evidence | ≥ 0.95 |
| Citation precision | Share of citations that support the claim they are attached to | ≥ 0.95 |
| Citation recall | Share of claims that need a citation and have a supporting one | ≥ 0.9 |
| Hallucination rate | Share of answers with ≥ 1 unsupported or contradicted claim *after* verification | ≤ 2% |
| Abstention quality | On "no answer" items: share that correctly say the answer was not found | ≥ 0.9 |

### Agents and workflows

| Metric | Definition |
|---|---|
| Task completion rate | Workflows that complete with a rubric score ≥ threshold |
| Workflow success / failure rate | By failure class: provider, timeout, budget, validation, bug |
| Steps, tool calls, and replans per task | Detects loops and over-searching |
| Verification revision rate | Share of drafts revised after verification. High values point to synthesis prompt issues |
| Cost per workflow | p50 / p95 USD by kind and specialist |

### System

| Metric | SLO |
|---|---|
| Quick answer TTFT | p95 ≤ 2.5 s |
| Retrieval latency | p50 / p95 / p99 tracked; p95 ≤ 400 ms (no QU) |
| API availability | 99.9% (non-5xx and within the timeout) |
| Ingestion freshness (upload → searchable) | p95 ≤ 10 min interactive, non-OCR |
| ACL revocation latency | p95 ≤ 60 s |
| Throughput | Documents per hour per stage; chunks indexed per second |
| Queue lag | Per topic and consumer group, in messages and seconds |
| Processing failures | DLQ rate by error class |
| Cost | Per document processed, per query, per research workflow, per tenant |
| Capacity | Concurrent sessions served at SLO (from load tests, doc 14) |

## 3. Continuous evaluation pipeline

```mermaid
flowchart LR
  PR[Pull request:<br/>prompt / model / chunker / analyzer / code] --> U[Unit + contract tests]
  U --> S[Smoke eval<br/>200 items · ≈5 min]
  S -->|merge| N[Nightly full eval<br/>golden + hard cases + agent suite]
  N --> R[Eval report<br/>diff vs main · per-slice]
  R --> G{Release gate}
  G -->|pass| C[Canary 5% tenants<br/>online metrics]
  C --> F[Full rollout]
  G -->|fail| B[Blocked; report links failing items]
  P[Production feedback:<br/>thumbs, edits, citation clicks,<br/>support escalations] --> D[Triage → new eval items]
  D --> N
```

- **Per-slice reporting.** Metrics are reported by corpus, doc type, query class (citation lookup, conceptual, temporal, multi-hop), and tenant cohort, so a regression in a slice cannot hide behind a stable average.
- **Judge drift control.** The LLM judge prompt and model are pinned and versioned. A human-graded overlap set is re-scored whenever the judge changes.
- **Online evaluation.** A 1% sample of production answers (from tenants that opt in) is scored asynchronously for faithfulness and citation precision with the same judges. Explicit feedback (thumbs, corrections) and implicit signals (citation click-through, copy, follow-up rephrasing) are tracked per release.
- **Feedback loop.** Downvoted or escalated answers are triaged weekly into labelled eval items, reranker training pairs, or bug tickets.

## 4. Observability stack

| Signal | Tooling | Notes |
|---|---|---|
| Traces | OpenTelemetry SDK → OTel Collector (tail sampling: keep all errors and slow traces, plus 5% of the rest) → Grafana Tempo (S3 backend) | Trace context crosses HTTP, Kafka headers, and Temporal headers, so one trace covers upload → searchable and request → answer |
| Metrics | OTel metrics + Prometheus exporters → Amazon Managed Service for Prometheus → Amazon Managed Grafana | RED metrics per service; USE metrics per resource; business metrics (cost, tokens) |
| Logs | Structured JSON (structlog) → Fluent Bit → Grafana Loki (S3) | **Not** the product OpenSearch domains. Ids and hashes only, no document text |
| LLM telemetry | OTel GenAI semantic conventions on every model call: model, tokens in/out/cached, latency, finish reason, cost, prompt version, `tenant_id`, `workflow_id` | Enough for cost attribution and debugging without storing prompts. No separate LLM-observability product unless a need appears that these spans cannot meet |
| Workflow visibility | Temporal UI + custom search attributes (`tenant_id`, `kind`, `status`, `cost_usd`) | |
| Product analytics | Event stream to S3 → Athena | Feedback, usage, cohorts |

### Dashboards

1. **Serving**: request rate, error rate, TTFT and latency percentiles by stage (QU, search per domain, rerank, LLM), cache hit rates, `coverage: partial` rate.
2. **Ingestion**: documents in each state, lag per topic and lane, throughput per stage, DLQ by class, freshness percentiles, GPU utilization, Bedrock throttles.
3. **Search tier**: query and indexing latency, k-NN memory pressure, circuit breakers, JVM, rejected requests, shard sizes.
4. **Agents**: workflows by status, step counts, tool-call distribution, verification outcomes, cost per workflow, budget exhaustion rate.
5. **Cost**: daily spend by line item (doc 11 table) and by tenant; LLM spend by model and route; forecast against budget.
6. **Security**: authz denials, revocation-probe latency, honeytoken probe status, admin and break-glass actions.

### Alerting

Multi-window, multi-burn-rate SLO alerts (fast burn pages on-call, slow burn opens a ticket) for availability, TTFT, freshness, and revocation latency. Any honeytoken hit pages immediately as SEV-1. Cost anomaly alerts fire when daily LLM spend for a tenant exceeds 3× its trailing 7-day average.
