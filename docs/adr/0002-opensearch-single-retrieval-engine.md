# ADR-0002: OpenSearch as the single lexical + vector retrieval engine

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Legal retrieval needs strong BM25 (citations, defined terms, names) and dense retrieval, both under per-document ACL filters. A separate vector database would split the ACL surface across two systems and need app-side fusion.

## Decision

Amazon OpenSearch Service with Faiss HNSW `knn_vector` fields (on-disk mode, 32x binary quantization, full-precision rescoring) next to BM25 fields in the same chunk document. One hybrid query per domain with RRF in a search pipeline. ACL filters apply inside both legs.

## Alternatives considered

- OpenSearch + Milvus/Qdrant/Weaviate: better pure-vector ergonomics, but two systems, two ACL implementations, app-side fusion.
- Vespa: excellent hybrid and ranking, but self-managed on AWS and less team familiarity. Kept as the first alternative.
- Elasticsearch: equivalent capability; vendor and licensing choice, not a technical one.
- pgvector: fine for the Phase-1 prototype; not at 1.3B vectors.

## Consequences

- One system to secure, back up, monitor and scale. One round trip per domain.
- Search-tier size depends on quantization quality (benchmark B-1).

## Revisit when

- At 100M documents, filtered hybrid p95 > 250 ms at target QPS on the planned nodes, or binary-rescore recall@100 more than 3 points below fp32 → benchmark Vespa on the same harness.
