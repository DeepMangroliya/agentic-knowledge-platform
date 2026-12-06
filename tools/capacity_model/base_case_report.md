## Corpus: 100,000,000 documents

| Quantity | Value |
|---|---|
| Tokens per document (mean) | 6,000 |
| Child chunks per document | 13.2 |
| Total embedded chunks | 1.32 B |
| Text + inverted index + metadata, per copy | 5.92 TB |
| fp32 vectors on disk, per copy | 5.43 TB |
| Total search disk (with replica) | 22.70 TB |

### Vector memory by quantization mode (primary + replica)

| Mode | k-NN RAM | r7g.4xlarge data nodes |
|---|---|---|
| fp32 in-memory HNSW | 11.19 TB | 219 |
| int8 scalar quantized (4x) in-memory | 3.05 TB | 60 |
| binary quantized + on-disk rescoring | 0.68 TB | 14 |

### Ingestion load (base case)

| Quantity | Value |
|---|---|
| Documents processed / day (after no-op dedup) | 850,000 |
| Peak documents / second | 29.5 |
| Embedding tokens / day | 3.99 B |
| Chunks written to index / day | 11.3 M |
| OCR pages / month | 42.3 M |
| Table pages / month | 21.1 M |

### Query load

| Quantity | Value |
|---|---|
| Peak user requests / s | 27.8 |
| User requests / month | 11.00 M |
| Peak search QPS (after multi-query fan-out) | 206 |
| Searches / month | 81.4 M |

### Monthly run-rate (base case, on-demand list prices)

| Line item | USD / month |
|---|---:|
| OpenSearch data nodes (14 x r7g.4xlarge) | 13,695 |
| OpenSearch dedicated masters (3) | 307 |
| OpenSearch gp3 storage | 2,422 |
| MSK (3 brokers + storage) | 747 |
| Aurora PostgreSQL (writer + 2 readers) | 2,621 |
| S3 (raw ~50 TB + derived artefacts) | 2,088 |
| EKS + general compute (API, ingestion CPU, agent workers) | 4,850 |
| Self-hosted doc AI: OCR/layout/tables (9 x L4) | 5,288 |
| Self-hosted reranker (11 x L4) | 6,463 |
| Embeddings (Titan Text v2, incremental) | 2,391 |
| **Platform subtotal** | **40,869** |
| LLM inference (11.0 M requests) | 877,952 |
| **Total** | **918,821** |

### Rejected alternatives at this scale (monthly)

| Option | USD / month | Chosen instead | USD / month |
|---|---:|---|---:|
| Textract OCR + tables | 242,780 | Self-hosted doc AI | 5,288 |
| Cohere Rerank 3.5 on Bedrock | 162,800 | Self-hosted cross-encoder | 6,463 |
| Cohere Embed v4 | 14,348 | Titan Text v2 (pending eval) | 2,391 |

### Unit economics

| Unit | USD |
|---|---:|
| LLM cost per quick answer | 0.0281 |
| LLM cost per research workflow | 0.2868 |
| Blended LLM cost per request | 0.0798 |
| Platform cost per request (infra / requests) | 0.0037 |
| Incremental ingestion cost per processed document | 0.00039 |

### One-time backfill

| Item | Value |
|---|---|
| Embedding tokens | 678 B |
| Embedding cost (Titan v2, batch where available) | $13,568 |
| OCR pages | 240 M |
| Textract DetectText equivalent | $144,900 |
| Wall-clock at 300 docs/s sustained | 3.9 days |

## Scale ladder (search tier only)

| Stage | Chunks | Search disk (TB) | k-NN RAM (TB) | Data nodes |
|---|---:|---:|---:|---:|
| 100,000 | 1.3 M | 0.02 | 0.001 | 3 |
| 1,000,000 | 13.2 M | 0.23 | 0.007 | 3 |
| 10,000,000 | 132.5 M | 2.27 | 0.068 | 3 |
| 100,000,000 | 1,325.0 M | 22.70 | 0.678 | 14 |
