# 05 — Retrieval and Query Execution

> Status: Draft v0.1

## 1. Contract

```python
class RetrievalRequest(BaseModel):
    query: str
    mode: Literal["quick", "research_step", "document_scoped", "find_documents"]
    corpora: set[Literal["shared", "tenant"]] = {"shared", "tenant"}
    filters: StructuredFilters          # doc types, jurisdictions, date ranges, matter ids, document ids
    as_of: date | None = None           # temporal / version-aware retrieval
    top_k: int = 20
    budget_ms: int = 800
    diversify_by: Literal["document", "none"] = "document"

class EvidenceItem(BaseModel):
    evidence_id: str                    # stable within a workflow: "E12"
    chunk_id: str
    document_id: str
    document_version_id: str
    corpus: Literal["shared", "tenant"]
    title: str
    section_path: str
    page_start: int
    page_end: int
    char_span: tuple[int, int]          # offsets into the page text for exact citation
    text: str                           # possibly compressed. `full_text_ref` keeps the original
    scores: dict[str, float]            # bm25_rank, knn_rank, rrf, rerank
    content_sha256: str

class EvidenceSet(BaseModel):
    items: list[EvidenceItem]
    coverage: Literal["complete", "partial"]   # partial if a domain or stage timed out
    acl_fingerprint: str
    index_generation: dict[str, int]
    timings_ms: dict[str, float]
```

`PrincipalContext` (tenant, user, groups, entitlements, clearance attributes) is a **separate, mandatory parameter** that callers cannot construct. Only the authentication middleware and the Temporal activity context can create one (doc 10 §4).

## 2. Query pipeline

```mermaid
flowchart LR
  Q[query + PrincipalContext] --> QU[Query understanding<br/>Haiku · cached]
  QU --> F[Filter extraction<br/>dates · jurisdictions · doc types · citations]
  QU --> MQ[Rewrites ×1–3<br/>+ HyDE-lite for vague queries]
  F & MQ --> ACL[Compile ACL filter<br/>akp_authz]
  ACL --> PS{{Parallel fan-out}}
  PS --> SH[Shared domain<br/>hybrid: BM25 + k-NN]
  PS --> TN[Tenant domain<br/>hybrid: BM25 + k-NN]
  PS --> EN[Entity / citation lookup]
  SH & TN & EN --> FU[Fusion: RRF<br/>+ version collapse + dedup]
  FU --> RR[Cross-encoder rerank<br/>top 100 → top 30]
  RR --> DV[Diversify<br/>max 3 chunks per doc]
  DV --> PX[Parent expansion<br/>+ contextual compression]
  PX --> EV[EvidenceSet<br/>with provenance]
```

### Latency budget (quick answer, p95)

| Stage | Budget | Notes |
|---|---:|---|
| Authn/z + ACL compile | 15 ms | Groups and entitlements cached per session (60 s TTL, revocations push-invalidate) |
| Query understanding (Haiku) | 300 ms | Skipped for short keyword or citation-shaped queries (a rules classifier decides) |
| Query embedding | 60 ms | Cached by (tenant, normalized query, model) |
| Hybrid search (both domains in parallel) | 180 ms | Includes k-NN with filtering and BM25; hedged at p90 |
| Fusion + collapse | 10 ms | In process |
| Rerank 100 candidates | 120 ms | L4 GPU, batch of 100 pairs × ≤512 tokens |
| Parent expansion + compression | 40 ms | S3 reads served from Valkey cache; extractive compression |
| **Retrieval total** | **≤ 400 ms** p95 without QU, **≤ 700 ms** with QU | |
| LLM time to first token | ≤ 1.5 s | Sonnet streaming. A small context keeps prefill short |

## 3. Hybrid search in OpenSearch

One search request per domain carries both legs and the ACL filter. The search pipeline does score normalization and **reciprocal rank fusion**, so there is one network round trip per domain.

```json
POST chunks-tenant-pool/_search?search_pipeline=hybrid-rrf&routing=t_4821
{
  "size": 100,
  "_source": ["document_id","document_version_id","version_seq","section_path","page_start","page_end",
              "char_start","char_end","title","content_sha256","corpus"],
  "query": {
    "hybrid": {
      "queries": [
        { "bool": {
            "must":   [{ "multi_match": { "query": "termination for convenience notice period",
                                          "fields": ["text^1.0","section_path^2.0","title^1.5","defined_terms^2.0"] } }],
            "filter": [ { "$ref": "#/acl_filter" }, { "$ref": "#/structured_filters" } ] } },
        { "knn": { "embedding": {
            "vector": [ /* 1024 floats */ ],
            "k": 100,
            "filter": { "bool": { "filter": [ { "$ref": "#/acl_filter" }, { "$ref": "#/structured_filters" } ] } },
            "rescore": { "oversample_factor": 3.0 } } } }
      ]
    }
  }
}
```

(`$ref` is illustrative. The adapter inlines the compiled filter into both legs, so **both legs are filtered inside the engine**. Neither leg is post-filtered in application code.)

**Why RRF instead of weighted score blending.** BM25 scores and cosine similarities are not on comparable scales, and their distributions shift per query. RRF uses ranks only, needs no per-query normalization, and is robust across the two very different corpora. The RRF constant *k* and per-leg weights are tuned on the eval set (doc 13). Weighted min-max normalization is kept as an eval alternative.

**Why BM25 matters here.** Legal and financial queries are full of exact strings: "§ 2-207", "Rule 12(b)(6)", party names, CUSIPs, defined terms in quotes. Dense retrieval reliably misses these. BM25 with legal-aware analyzers covers them: citation tokens are preserved, "12(b)(6)" is not split, and a synonym graph covers common abbreviations such as "MSA" for master services agreement.

## 4. Fusion, collapse, and diversification

1. **Merge** candidates from both domains and from the entity/citation leg by RRF across sources. Each source keeps its own ranks.
2. **Version collapse.** Group by `(document_id, content_sha256)`, keep the highest `version_seq`, and drop chunks whose document status is not `active`. This covers the swap window in doc 04 §4.
3. **Near-duplicate collapse.** Chunks with `near_duplicate_group` set keep one representative, with "also appears in N documents" attached.
4. **Diversify** to at most 3 chunks per document before reranking. Research-step mode relaxes this to 6.

## 5. Reranking and context building

- **Cross-encoder** over (query, contextual header + chunk text) for the top 100. It is self-hosted (doc 11 §5).
- **Score calibration.** Rerank scores are mapped to a calibrated relevance probability using the eval set (isotonic regression). The calibrated score drives two decisions: whether evidence is *sufficient* (the research agent's stop condition), and whether the answer must say "no supporting evidence found".
- **Parent expansion.** If the top chunks from the same section cover less than 40% of it, fetch the parent section text, capped at 1,500 tokens per parent.
- **Contextual compression is extractive.** Sentences are selected by query-sentence relevance (cross-encoder at sentence level, or token-level attention from the reranker). The kept text must stay verbatim so quotes and spans remain verifiable. Abstractive summaries of evidence are never used as evidence.
- **Context budget.** About 10K tokens for quick answers, assembled in order of calibrated relevance. Each item is rendered with its `evidence_id` so the model can cite `[E4]`.

## 6. Advanced retrieval modes

| Mode | When | How |
|---|---|---|
| **Multi-query** | Every quick answer, up to 3 rewrites | Haiku produces paraphrases plus a keyword-heavy variant; results are fused by RRF. Each rewrite is cheap because legs run in parallel |
| **HyDE-lite** | Vague or conceptual queries (classifier) | Generate a 2–3 sentence hypothetical passage and embed *that*. Used only on the k-NN leg |
| **Hierarchical (find documents)** | "Which agreements…" style queries; research agent breadth phase | A **document-level index** (`docs-*`: one vector per document from title + summary + key sections; 100M vectors, ≈26 GB of k-NN RAM per copy in binary mode) finds candidate documents first, then a chunk-level search is restricted by `document_id` terms filter |
| **Parent-child** | Always at the answer stage | Child chunks retrieved, parent sections expanded (§5) |
| **Entity-based** | Query mentions parties, citations, defined terms | Entities extracted from the query are matched against `entities` (PostgreSQL) and turned into a `terms` filter or boost on `entity_ids` |
| **Citation-graph expansion** | Legal research: "cases applying X" | From top-ranked documents, follow `cites` and `cited_by` edges (≤ 2 hops, ranked by edge count and recency) in `document_relations`, then retrieve chunks from those documents (ADR-0011) |
| **Temporal / version-aware** | `as_of` set, or the query asks "as of 2019" or "the prior version" | Shared corpus: filter on `effective_from ≤ as_of < effective_to` (statute and regulation versions). Tenant corpus: query the `chunks-history` index (superseded versions, BM25 + vectors) with `valid_from/valid_to` |
| **Document-scoped** | Analysis of specific documents | Filter to the given `document_id`s. No diversification; ordered retrieval by section for full-document map-reduce |

## 7. Index design

### Shared corpus domain

- One index per **collection** (`shared-caselaw-v1`, `shared-statutes-v1`, `shared-regulations-v1`, `shared-secondary-v1`, …). Entitlements are checked first by *index selection*, which is coarse and cheap, then by a `terms` filter on `entitlement_keys` for sub-collection licensing.
- Primary shards sized to 30–50 GB. Replicas: 1, spread across 3 AZs with zone awareness.
- Write pattern: steady publisher feeds plus periodic bulk reloads, blue/green by alias.

### Tenant corpus domain

- **Pooled index** `chunks-tenant-pool-v1` for small and medium tenants, using **custom routing by `tenant_id`**. A small tenant's query hits one shard instead of all of them. The routing partition size is raised (`index.routing_partition_size`) for tenants big enough to need spreading.
- **Dedicated index** per large tenant (more than ≈20M chunks, or a contractual requirement): `chunks-t-{tenant_id}-v1`. Large tenants get their own shard layout and can be moved to a dedicated domain (a *silo*) for BYOK or noisy-neighbour reasons without code changes, because the adapter resolves `tenant → (domain, index, routing)` from the catalog.
- `chunks-history-v1` holds superseded versions with a shorter retention.

The full mapping is in [`schemas/opensearch/chunks-v1.template.json`](../../schemas/opensearch/chunks-v1.template.json). Its key choices:

- `embedding`: `knn_vector`, 1024 dims, `mode: on_disk`, `compression_level: 32x`, Faiss HNSW (m=16, ef_construction=128), cosine similarity.
- `text`: legal analyzer (standard tokenizer with a citation-preserving pattern pre-filter, lowercase, English possessive, light stemmer). `text.exact` subfield with no stemming for quoted phrases.
- ACL fields (`tenant_id`, `acl_principals`, `acl_deny_principals`, `entitlement_keys`, `classification`) are `keyword` with doc values. `status` and `corpus` are keywords.
- `_source` excludes `embedding`, which keeps fetch-phase payloads small. Vectors for rescoring live in Faiss on-disk structures, and the source of truth is `embeddings.parquet` in S3.

## 8. Caching (always ACL-scoped)

| Cache | Key | TTL | Invalidation |
|---|---|---|---|
| Principal context (groups, entitlements) | `tenant:user` | 60 s | Pushed on ACL or group change events |
| Query embedding | `tenant:model:sha(normalized query)` | 24 h | Model change |
| Query understanding output | `tenant:sha(query)` | 1 h | Prompt version change |
| Retrieval result (chunk ids + scores, not text) | `tenant:acl_fingerprint:index_generation:sha(request)` | 10 min | `index_generation` bump on tenant writes or ACL changes |
| Parent section text | `chunk_parent_ref` | 1 h | Version change, because the key includes the version id |

`acl_fingerprint` is a hash of the user's *effective* principal set and entitlements. Two users with identical effective access share retrieval cache entries. Users with different access never do. **Generated answers are not cached across users.**

## 9. Search engine evaluation

| Criterion | OpenSearch (AWS managed) | Elasticsearch (Elastic Cloud) | Vespa | Milvus / Qdrant / Weaviate (+ separate BM25) | pgvector |
|---|---|---|---|---|---|
| BM25 quality and analyzers | Excellent | Excellent | Good | Weak or absent; needs a second engine | Basic (tsvector) |
| Dense vectors at 1B+ | Faiss HNSW / IVF, on-disk binary quantization, GPU-accelerated index builds | HNSW, BBQ quantization | Excellent (HNSW, binarization, multi-phase ranking) | Excellent | Not at this scale |
| Hybrid in one query | Yes (hybrid query + RRF / normalization pipeline) | Yes (RRF retriever) | Yes, native | No; app-side fusion across two systems | Possible, slow at scale |
| Filtered k-NN with ACLs | Efficient filtering (pre/post adaptive) | Yes | Excellent | Good, but ACLs duplicated in a second system | Yes |
| Ops on AWS | Managed service, VPC, IAM, KMS, FGAC | Marketplace / Elastic Cloud | Self-managed on EKS or Vespa Cloud | Self-managed or vendor cloud | Aurora |
| Team familiarity / hiring | High | High | Low | Medium | High |
| **Verdict** | **Chosen** | Equivalent capability; vendor and licensing choice | **First alternative** if OpenSearch fails the benchmark gates | Rejected: two systems, double ACL surface | Phase-1 prototype only |

**Revisit triggers (ADR-0002).** At 100M documents, if filtered hybrid p95 exceeds 250 ms at target QPS on the planned node count, or recall@100 after binary rescoring is more than 3 points below fp32, the team benchmarks Vespa on the same harness before scaling OpenSearch further.
