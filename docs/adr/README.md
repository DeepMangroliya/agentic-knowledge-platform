# Architecture Decision Records

Each ADR records one decision, the alternatives considered, its consequences, and the measurable trigger for revisiting it. A superseded ADR is kept and marked `Superseded by ADR-NNNN`.

| ADR | Decision | Status |
|---|---|---|
| [ADR-0001](0001-modular-monorepo-five-deployables.md) | Modular monorepo with five deployables, split by scaling profile | Accepted |
| [ADR-0002](0002-opensearch-single-retrieval-engine.md) | OpenSearch as the single lexical + vector retrieval engine | Accepted |
| [ADR-0003](0003-kafka-for-ingestion-pipeline.md) | Kafka (MSK) as the ingestion event backbone | Accepted |
| [ADR-0004](0004-temporal-for-agent-workflows.md) | Temporal for durable agent workflows; no LangGraph checkpointing | Accepted |
| [ADR-0005](0005-aurora-postgresql-system-of-record.md) | Aurora PostgreSQL as the system of record | Accepted |
| [ADR-0006](0006-tenant-isolation-tiers.md) | Tiered tenant isolation: pooled → dedicated index → dedicated domain | Accepted |
| [ADR-0007](0007-embedding-model-and-migration.md) | Embedding model selection and blue/green migration | Accepted |
| [ADR-0008](0008-self-hosted-reranker-and-docai.md) | Self-hosted reranker and document-AI models on GPUs | Accepted |
| [ADR-0009](0009-structure-aware-hierarchical-chunking.md) | Structure-aware hierarchical chunking with parent expansion | Accepted |
| [ADR-0010](0010-llm-routing-and-bedrock.md) | LLM access through Bedrock with difficulty-based model routing | Accepted |
| [ADR-0011](0011-no-graph-database-v1.md) | No graph database in v1; relations in PostgreSQL | Accepted |
| [ADR-0012](0012-acl-scoped-caching.md) | ACL-scoped caching; no cross-user answer cache | Accepted |
