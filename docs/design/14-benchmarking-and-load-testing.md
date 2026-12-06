# 14 — Benchmarking and Load-Testing Strategy

> Status: Draft v0.1

The capacity plan (doc 11) is a set of hypotheses. This document defines how each one is tested, what result passes, and which design decision it changes. Results are recorded in `docs/benchmarks/` with the hardware, versions, dataset, and raw output, so they can be reproduced.

## 1. Benchmark corpora

| Stage | Corpus | Why |
|---|---|---|
| 100K | Public legal and regulatory text: court opinions (CourtListener bulk data / Caselaw Access Project), US Code and eCFR, SEC EDGAR filings, CUAD contracts | Real structure, citations, and tables. Freely redistributable for testing |
| 1M | The same sources at larger volume + EDGAR exhibits (contracts) | Realistic length and format mix, including scanned exhibits |
| 10M | All public sources combined (court opinions alone run to millions of documents; EDGAR filings and exhibits add more). Count confirmed when the corpus is assembled; any shortfall is filled with synthetic expansion and labelled as such | The last stage where *quality* is measured on mostly real data |
| 100M | 10M real + 90M **synthetic expansions**: document-level transformations (party and date substitution, clause reordering, section recombination) that keep the token, length, and vocabulary distributions | Infrastructure behaviour (memory, latency, filter selectivity, shard balance) at full scale. Quality is still measured on the real subset embedded in the large index, which is the realistic condition: finding real documents among 100M distractors |

Tenancy is simulated with **5,000 synthetic tenants** following a power law (a few large tenants with 5–20M chunks, a long tail with fewer than 10K) and **realistic ACL selectivity** (typical users can read 2–30% of their tenant's documents). Filter selectivity is what breaks filtered vector search, so it has to be realistic.

## 2. Benchmark gates

Each gate is a hypothesis with a pass criterion and a design consequence. Gates run on staging at the stage noted.

| ID | Hypothesis | Method | Pass | If it fails |
|---|---|---|---|---|
| **B-1** | Binary quantization + on-disk rescoring keeps recall within 3 points of fp32 | Golden + synthetic sets; R@20 and R@100 for fp32, int8, binary × oversample {2, 3, 5} × dims {1024, 512} | ΔR@100 ≥ −0.03 at p95 ≤ 150 ms | int8 at 512 dims (≈30 nodes); re-run doc 11 |
| **B-2** | Hybrid (BM25 + k-NN, RRF) beats either leg alone on legal queries | Per-slice nDCG@10 and R@20 | Hybrid ≥ best single leg on every slice; +5 pts overall | Tune RRF k and leg weights; consider a learned fusion |
| **B-3** | Filtered k-NN stays fast at low selectivity | Vary ACL selectivity 0.1%–50%; measure p95 and recall | p95 ≤ 200 ms and R@100 within 2 pts of unfiltered at all selectivities | Change the filtering strategy (exact search below a threshold), routing changes, dedicated indexes for large tenants |
| **B-4** | Large principal sets do not blow up query cost | Users with 10 / 100 / 1K / 5K principals | p95 increase ≤ 30 ms at 1K | Terms lookup; pre-computed principal groups; ACL bitsets per matter |
| **B-5** | Search tier serves peak QPS with headroom | Open-model load at 1×, 1.5×, 2× the 206 QPS peak on the planned node count | p95 ≤ 180 ms at 1.5× with CPU < 70% | Add replicas (read scale) before adding shards |
| **B-6** | Indexing at peak does not hurt search | Ingest at 3× average (≈390 chunks/s on the tenant domain) during B-5 | Search p95 increase ≤ 10% | Raise refresh interval on bulk targets; split domains further; schedule merges |
| **B-7** | Reranker throughput meets the plan | 100 pairs × 512 tokens per query on 1 L4; batch-size sweep; fp16 vs int8 | ≥ 25 queries/s/GPU at p95 ≤ 120 ms | Smaller model or distillation, reduced depth, more GPUs |
| **B-8** | Doc-AI throughput meets the plan | Pages per second per L4 on a scanned and table-heavy page mix | ≥ 3 pages/s/GPU at quality ≥ Textract on a 500-page labelled set | Revisit the model; raise the Textract escalation budget |
| **B-9** | Ingestion pipeline reaches ≥ 30 docs/s sustained end to end, ≥ 300 docs/s in the bulk lane | Replay 1M documents; measure per-stage throughput and lag | Targets met; no stage CPU-bound above 70% | Scale the bottleneck stage; profile the parser |
| **B-10** | Exactly-once effects under chaos | Duplicate deliveries, consumer crashes, offset resets during B-9 | Zero duplicate versions, chunks, or embedding charges | Fix idempotency gaps (bug class, blocks release) |
| **B-11** | Agent workers sustain the target workflow concurrency | 1,000 concurrent research workflows, LLM stubbed with recorded latency distributions | Completion ≥ 99.5%; scheduling overhead ≤ 5% of wall time | Worker tuning; task queue partitioning |
| **B-12** | Contextual chunk headers (LLM-generated) are worth their cost | A/B on R@20 using the golden set | ≥ +3 pts R@20 | Keep deterministic headers only |
| **B-13** | Embedding model choice | Titan v2 (1024 / 512) vs Cohere Embed v4 vs an open model (self-hosted) on R@20 and nDCG@10 by slice | Pick the cheapest within 1 pt of the best | — (decision recorded in ADR-0007) |

## 3. Load-testing approach

### Tools

- **k6** for API load (HTTP + SSE), open-model arrival rates (constant-arrival-rate executors), with scenarios in the repo.
- **Custom ingestion driver** (Python) that produces upload and connector events at controlled rates and lane mixes.
- **OpenSearch Benchmark** for search-tier micro-benchmarks (B-1 to B-6), with custom workloads built from captured production-shaped queries.
- **LLM stub server.** It replays recorded latency and token-count distributions per model. Infrastructure tests do not depend on (or pay for) real provider capacity. A separate, smaller **provider quota test** uses real Bedrock to confirm throughput limits and the cross-region failover.

### Workload model

| Scenario | Shape | Duration | Purpose |
|---|---|---|---|
| Baseline | 1× peak mix (80% quick / 20% research), 5,000 simulated sessions | 1 h | SLO verification |
| Stress | Ramp to 2× peak | 1 h | Find the knee; confirm graceful degradation instead of collapse |
| Spike | 0.3× → 1.5× in 60 s | 30 min | Autoscaling reaction (Karpenter, KEDA, HPA) |
| Soak | 0.7× peak + continuous ingestion | 24 h | Leaks, GC, compaction, connection churn, cost per hour |
| **Noisy neighbour** | One tenant uploads 2M pages while 500 other tenants run baseline queries | 2 h | Isolation: other tenants' p95 change ≤ 10%; freshness for others ≤ SLO |
| **Ingestion burst + serving** | Bulk lane at 300 docs/s + interactive ingestion + baseline queries | 2 h | Plane isolation (B-6, B-9 together) |
| Failure under load | Baseline + chaos experiments (doc 12 §5) | Per experiment | Resilience at realistic load |

### Measurement rules

- Latency is measured client-side **and** per stage via traces. Percentiles are computed from raw samples, not averaged across runs.
- Every run records: git SHA, image digests, instance types, index generation, dataset version, and the assumptions YAML used.
- Cost per run is captured from tagged resources (`akp:benchmark-run=<id>`) to validate doc 11 against the bill.

## 4. Scale ladder protocol

At each stage (100K → 1M → 10M → 100M):

1. Load the corpus through the **real pipeline** (no side-loading), which also exercises ingestion throughput.
2. Run the gates for that stage (B-1/2/12/13 from 100K; B-3/4/7/8/9/10 from 1M; B-5/6/11 from 10M; all at 100M).
3. Replace assumptions in `assumptions.yaml` with measured values and regenerate the capacity report.
4. Write `docs/benchmarks/stage-<n>.md`: what was predicted, what was measured, the error, and what changed in the design.
5. Proceed only when the gates pass, or when an ADR records the change in plan.

The output of each stage is a short **predicted versus measured** table. That table is the evidence that the architecture works at the claimed scale.
