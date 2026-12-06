# 11 — Capacity Planning and Cost Estimates

> Status: Draft v0.1 · Every figure in this document is computed by [`tools/capacity_model/model.py`](../../tools/capacity_model/model.py) from [`assumptions.yaml`](../../tools/capacity_model/assumptions.yaml). Prices are AWS us-east-1 and Anthropic list prices as researched on 2026-12-05. Two OpenSearch instance prices are estimates and are marked as such in the YAML. Re-run the model after you change an assumption. Do not edit these tables by hand.

## 1. Method

1. **Workload model** (doc 01): documents, pages, tokens, update rates, sessions, and request mix.
2. **Resource model**: each resource is derived from the workload with an explicit formula, such as chunk count, vector bytes, k-NN RAM, disk, peak docs/s, search QPS, and GPU count.
3. **Price model**: resources multiplied by list price, at on-demand rates. Savings Plans and Reserved Instances come later, as a separate lever.
4. **Validation**: at each scale-ladder stage, measured values replace assumptions and the delta is recorded in `docs/benchmarks/` (doc 14).

## 2. Search tier sizing (the dominant infrastructure decision)

```
chunks              = docs × (tokens_per_doc − overlap) / (chunk_tokens − overlap)
                    = 100M × (6000 − 64) / 448 ≈ 1.32 B
fp32 vector bytes   = chunks × dims × 4 = 1.32B × 1024 × 4 ≈ 5.4 TB per copy
HNSW graph bytes    ≈ chunks × M × 2 × 4 (layer-0 neighbour ids) = 128 B/vector at M=16
k-NN RAM per mode   = chunks × (quantized_vector_bytes + graph_bytes) × copies
```

| Mode | Bytes in RAM per vector | k-NN RAM (2 copies) | r7g.4xlarge data nodes |
|---|---:|---:|---:|
| fp32 in-memory HNSW | 4,224 | 11.2 TB | 219 |
| int8 scalar quantized (4×) | 1,152 | 3.05 TB | 60 |
| **Binary quantized (32×) + on-disk fp32 rescoring** | **256** | **0.68 TB** | **14** |

Data nodes are sized as max(k-NN RAM ÷ 51 GB usable per node, disk ÷ 3 TB usable per node, 6). Binary quantization makes the cluster **disk- and RAM-balanced** at ≈14 nodes. The recall cost of binary quantization is recovered by oversampling and rescoring against full-precision vectors read from disk. Whether that recovery is good enough on *this* corpus is the first benchmark gate (doc 14, B-1). If it fails, the fallback is int8 quantization at 512 dimensions (Matryoshka truncation), at roughly 30 nodes.

> **Throughput check still required.** This sizing is for memory and disk only. Measured search QPS per node at the chosen recall target decides whether 14 nodes also serve ≈206 peak QPS with p95 ≤ 150 ms. At this point it is the main unknown in the plan.

### Scale ladder

| Stage | Chunks | Search disk (TB, 2 copies) | k-NN RAM (TB) | Data nodes |
|---|---:|---:|---:|---:|
| 100K docs | 1.3 M | 0.02 | 0.001 | 3 (smallest nodes) |
| 1M docs | 13.2 M | 0.23 | 0.007 | 3 |
| 10M docs | 132.5 M | 2.27 | 0.068 | 3 |
| 100M docs | 1,325 M | 22.7 | 0.68 | 14 |

At 100K to 10M documents, the bottleneck is query throughput, not memory. Those stages use r7g.large or xlarge nodes, not 4xlarge.

## 3. Ingestion sizing

| Quantity | Formula | Value |
|---|---|---|
| Documents processed / day | new + updates × (1 − no-op share) | 850K |
| Peak docs / s | processed ÷ 86,400 × 3 | 29.5 |
| CPU for parse/chunk/enrich at peak | 29.5 × 2 vCPU-s/doc | ≈59 vCPU (autoscaled) |
| Embedding tokens / day | effective docs × 13.2 chunks × 512 tokens | 4.0 B |
| Chunks indexed / day | processed docs × 13.2 (a new version rewrites all its chunks; only changed ones are re-embedded) | 11.3 M (≈130/s average, ≈390/s peak) |
| OCR pages / month | effective pages × 20% | 42 M |
| Table pages / month | effective pages × 10% | 21 M |

"Effective docs" counts updated documents at 25% weight, because page-level and chunk-level content hashing reprocesses only the pages that changed (doc 04 §5).

**Kafka** carries pointers, not payloads (the claim-check pattern; payloads live in S3). At ≈1.5 KB per event and ≈10 events per document lifecycle, peak traffic is under 1 MB/s. Three `kafka.m7g.large` brokers are sized for availability, not for throughput.

## 4. Monthly run-rate at 100M documents (base case)

| Line item | USD / month |
|---|---:|
| OpenSearch data nodes (14 × r7g.4xlarge) | 13,695 |
| OpenSearch dedicated masters (3) | 307 |
| OpenSearch gp3 storage | 2,422 |
| MSK (3 brokers + storage) | 747 |
| Aurora PostgreSQL (writer + 2 readers) | 2,621 |
| S3 (≈50 TB raw + derived artefacts) | 2,088 |
| EKS + general compute (API, ingestion CPU, agent workers) | 4,850 |
| Self-hosted doc AI: OCR / layout / tables (9 × L4) | 5,288 |
| Self-hosted reranker (11 × L4) | 6,463 |
| Embeddings (Titan Text v2, incremental) | 2,391 |
| **Platform subtotal** | **≈40,900** |
| LLM inference (11.0 M requests) | ≈878,000 |
| **Total** | **≈918,800** |

Not yet included: observability storage (estimate 5–10% of platform), NAT and data transfer, Temporal Cloud actions, WAF/Shield, support plan, and DR standby (doc 12, estimated at 25–35% of the search and database tiers for a warm standby).

## 5. Build-vs-buy decisions the model forced

| Capability | Managed option | USD / month | Chosen | USD / month | Ratio |
|---|---|---:|---|---:|---:|
| OCR + tables | Textract (DetectText + AnalyzeDocument Tables) | 242,780 | Self-hosted layout/OCR models on L4 GPUs; Textract kept as a fallback for pages that fail the confidence check | 5,288 | 46× |
| Reranking | Cohere Rerank 3.5 on Bedrock ($2 / 1K queries) | 162,800 | Self-hosted cross-encoder on L4 | 6,463 | 25× |
| Embeddings | Cohere Embed v4 ($0.12 / M tokens) | 14,348 | Titan Text Embeddings v2 ($0.02 / M tokens), *pending the retrieval-quality eval* | 2,391 | 6× |

The embedding choice is the only one of the three where quality may outweigh cost. A 6× price difference on a ≈$14K line is small next to a few points of recall@10, so the eval decides it (ADR-0007).

## 6. Unit economics

| Unit | USD |
|---|---:|
| LLM cost per quick answer (Haiku 5.5 rewrite + Sonnet 5.5 synthesis, 30% cached input) | 0.028 |
| LLM cost per research workflow | 0.287 |
| Blended LLM cost per request | 0.080 |
| Platform cost per request | 0.0037 |
| Incremental ingestion cost per processed document | 0.0004 |

### LLM cost levers, in order of expected impact

1. **Route by difficulty.** Haiku-class models ($0.10 / $0.50 per M tokens for prompts up to 100K) handle query rewriting, classification, claim extraction, and per-document map steps. Sonnet-class models ($2 / $10) handle only synthesis and hard reasoning. That is a 20× price gap per token.
2. **Prompt caching.** Stable prefixes (system prompt, tool schemas, the research plan) are cached. Sonnet 5.5 cache reads cost $0.10 per M tokens, against $2 for fresh input.
3. **Context compression.** Send the reranked top-k with parent-section expansion only when needed. Target ≤ 12K input tokens for quick answers.
4. **Batch inference** for offline work such as document-level summaries, entity extraction, and eval runs, at a 50% discount.
5. **Answer reuse is not a lever across users.** Answers are never cached across users, because ACLs differ (doc 10). Retrieval results are cached per (tenant, ACL fingerprint, query).

### Sensitivity (each changed alone from the base case)

| Change | Effect on monthly total |
|---|---|
| Research share 20% → 35% | +≈$427K (LLM) |
| Cached input share +20 points (quick and research) | −≈$182K |
| Route 50% of quick-answer synthesis to Haiku 5.5 | −≈$114K |
| Embedding dims 1024 → 512 (binary mode) | 14 → 10 data nodes (−≈$3.9K) |
| Daily ingest events 1M → 3M | Platform +≈$15.6K (GPU, embeddings, CPU, disk). The ×3 search write load needs a new benchmark |

The table is a reminder of where to spend effort. One routing change is worth about three times the whole search tier.

## 7. One-time backfill (100M documents)

| Item | Value |
|---|---|
| Embedding tokens | 678 B |
| Embedding cost (Titan v2) | ≈$13.6K |
| OCR pages | 240 M |
| Textract DetectText equivalent (for comparison) | ≈$145K |
| Wall-clock at 300 docs/s sustained | ≈3.9 days |

Backfill runs in a dedicated "bulk" lane: separate Kafka topics with the same schema, a separate consumer group, Spot GPU/CPU node pools, and the OpenSearch refresh interval relaxed to 60 s on the target index. Live traffic is never affected. The bulk lane also re-embeds the corpus during an embedding-model migration (ADR-0007, blue/green indexes).
