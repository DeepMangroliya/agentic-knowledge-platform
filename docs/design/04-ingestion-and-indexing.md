# 04 — Document Ingestion and Indexing

> Status: Draft v0.1

## 1. Goals

- **Durable on acknowledgement.** An upload is acknowledged only after its bytes are in S3 and its `document.received` event is committed.
- **Exactly-once business effects** on top of at-least-once delivery: one catalog version per distinct content, one set of chunks per version, no orphaned or duplicated index entries.
- **Incremental.** Unchanged documents cost almost nothing. Changed documents reprocess only the pages and chunks that changed.
- **Observable per document.** Every document has a status a user can see, and every failure has a class, a retry policy, and a place to go.
- **Isolated from serving.** Ingestion bursts degrade ingestion freshness, never query latency.

## 2. Pipeline topology

```mermaid
flowchart LR
  subgraph intake[Intake]
    U[Upload API<br/>presigned S3 PUT] --> S3raw[(S3 raw/)]
    C[Connectors<br/>DMS · SharePoint · feeds] --> S3raw
  end
  S3raw -->|S3 event → intake svc| R{{doc.received}}
  R --> N[normalize] --> NO{{doc.normalized}}
  NO --> P[parse] --> PA{{doc.parsed}}
  P <-->|batched RPC| G[doc-AI GPU]
  PA --> CH[chunk + enrich] --> CK{{doc.chunked}}
  CK --> E[embed] --> EM{{doc.embedded}}
  EM --> I[index] --> IX{{doc.indexed}}
  R & NO & PA & CK & EM & IX --> ST[status projector] --> PG[(PostgreSQL)]
  N -. no-op .-> IX
  classDef topic fill:#eef,stroke:#88a
  class R,NO,PA,CK,EM,IX topic
```

Each `{{topic}}` exists twice: in the **interactive lane** (`ingest.*`) and the **bulk lane** (`ingest-bulk.*`), with the same schemas and separate consumer groups and node pools. The intake service routes into the bulk lane by source (backfills, discovery productions larger than 10K docs, re-embedding) or when a tenant exceeds its interactive quota.

### Topics

| Topic | Key | Partitions | Retention | Payload (claim-check) |
|---|---|---:|---|---|
| `ingest.doc.received.v1` | `tenant_id:document_id` | 48 | 7 d | S3 URI, source, declared metadata, ACL snapshot ref |
| `ingest.doc.normalized.v1` | same | 48 | 7 d | `document_version_id`, content hash, MIME, decision (`new` / `new_version` / `noop` / `duplicate_of`) |
| `ingest.doc.parsed.v1` | same | 48 | 7 d | S3 URI of `parsed.json` (pages, blocks, tables, reading order, per-page hashes) |
| `ingest.doc.chunked.v1` | same | 48 | 7 d | S3 URI of `chunks.parquet`, chunk count, changed-chunk count |
| `ingest.doc.embedded.v1` | same | 48 | 7 d | S3 URI of `embeddings.parquet`, model id |
| `ingest.doc.indexed.v1` | same | 48 | 30 d | index name, version, chunk ids written and deleted |
| `ingest.doc.deleted.v1` | same | 48 | 30 d | deletion request id, scope |
| `ingest.<stage>.retry.{1m,15m}` | same | 12 | 1 d | original event + attempt metadata |
| `ingest.<stage>.dlq` | same | 12 | 30 d | original event + error class + stack fingerprint |

Keying by document means all events for one document land on one partition, in order. That ordering makes version handling simple: the indexer never sees version 3 before version 2 of the same document.

Event schemas live in [`schemas/events/pipeline-events.schema.json`](../../schemas/events/pipeline-events.schema.json). Each event carries `event_id` (UUIDv7), `tenant_id`, `document_id`, `document_version_id`, `trace_context`, `lane`, and `schema_version`.

## 3. Sequence: new document, happy path

```mermaid
sequenceDiagram
  autonumber
  participant Cl as Client
  participant API as gateway-api
  participant S3
  participant In as intake
  participant K as Kafka
  participant N as normalize
  participant PG as PostgreSQL
  participant P as parse
  participant G as doc-AI (GPU)
  participant Ch as chunk+enrich
  participant E as embed
  participant B as Bedrock
  participant I as index
  participant OS as OpenSearch

  Cl->>API: POST /v1/documents:upload (metadata, ACL)
  API->>PG: insert document (status=pending_upload)
  API-->>Cl: 201 {document_id, presigned PUT}
  Cl->>S3: PUT bytes (SSE-KMS, tenant key)
  S3-->>In: ObjectCreated
  In->>K: doc.received (key=tenant:doc)
  K->>N: consume
  N->>S3: GET bytes, SHA-256
  N->>PG: upsert version by (document_id, content_sha256)
  N->>K: doc.normalized {decision:new_version}
  K->>P: consume
  P->>S3: GET bytes
  P->>G: pages needing OCR/layout (batched)
  G-->>P: blocks, tables, reading order, confidences
  P->>S3: PUT parsed.json
  P->>K: doc.parsed
  K->>Ch: consume
  Ch->>S3: PUT chunks.parquet
  Ch->>K: doc.chunked
  K->>E: consume
  E->>B: embed (batched, changed chunks only)
  E->>S3: PUT embeddings.parquet
  E->>K: doc.embedded
  K->>I: consume
  I->>OS: _bulk index (external version)
  I->>OS: delete superseded version chunks
  I->>K: doc.indexed
  Note over PG: status projector moves the status to searchable
```

## 4. Exactly-once business effects

Kafka gives at-least-once delivery. Each stage makes its **side effects idempotent** instead of relying on Kafka transactions across S3, PostgreSQL, and OpenSearch, which Kafka transactions cannot cover.

| Effect | How it is idempotent |
|---|---|
| S3 artefacts | Deterministic keys: `s3://akp-{env}-{tenant}/derived/{document_version_id}/{stage}/{artefact}`. A rewrite produces identical bytes, because stages are pure functions of their inputs and a pinned `pipeline_version` |
| Catalog versions | `UNIQUE (document_id, content_sha256)` on `document_versions`. Normalize uses `INSERT … ON CONFLICT DO NOTHING RETURNING` and re-reads on conflict |
| Stage completion | `processed_events (consumer_group, event_id)` primary key, written in the **same PostgreSQL transaction** as any catalog change. A duplicate event is acknowledged and skipped |
| Output events | Produced after the artefact write and before the offset commit. A crash in between re-produces the same event. Downstream dedups by `event_id`, which is derived deterministically as UUIDv5 of (input `event_id`, stage) |
| OpenSearch chunks | `_id = {document_id}:{version_seq}:{chunk_ordinal}` with `version_type=external_gte` and `version=version_seq`. Replays overwrite identically, and stale versions are rejected |
| Old-version deletion | `delete_by_query` scoped to `document_id` and `version_seq < current`. Safe to repeat |
| Embedding spend | Embeddings are cached by `(content_hash, model_id)` in the previous version's `embeddings.parquet`, so a replay never re-pays the provider |

**Visibility window during a version swap.** New-version chunks are written before old-version chunks are deleted. For up to one refresh interval both versions can match a query. Retrieval collapses by `(document_id, chunk content_hash)` and prefers the higher `version_seq` (doc 05 §4). That is a deliberate trade of a 1-second inconsistency for never having a moment when the document is unsearchable.

## 5. Deduplication, versioning, and change detection

```mermaid
flowchart TD
  A[doc.received] --> B{SHA-256 of bytes seen<br/>for this document_id?}
  B -- yes --> NOOP[noop: refresh metadata/ACL only<br/>→ partial index update]
  B -- no --> C{SHA-256 seen elsewhere<br/>in this tenant?}
  C -- yes --> D[new version that references<br/>the existing parsed artefacts]
  C -- no --> E[new version: full parse]
  E --> F[page hashes vs previous version]
  F --> G[re-OCR / re-layout only changed pages]
  G --> H[chunk hashes vs previous version]
  H --> I[embed only new chunk hashes]
```

- **Exact duplicates** inside a tenant share parsed artefacts and embeddings. They stay separate catalog entries, because ACLs and metadata can differ.
- **Near duplicates** (MinHash over shingles, computed at chunk stage) are recorded as `near_duplicate_of` relationships. Retrieval uses them to diversify results, not to drop documents.
- **Cross-tenant dedup is never done.** It would leak through timing ("this file was processed instantly, so someone else has it") and complicate deletion.
- **Metadata-only updates** (ACL change, retention tag, title) skip parsing and embedding and issue a partial update in OpenSearch: `_update_by_query` on `document_id` for the ACL fields. ACL changes get a dedicated fast path with a p95 target of 60 s, because a revoked permission is a security event (doc 10 §5).

## 6. Parsing and document AI

| Format | Primary extractor | Escalation |
|---|---|---|
| Born-digital PDF | PDF text layer with layout-aware block grouping | Pages with no text layer, garbled encoding, or tables → doc-AI |
| Scanned PDF / images | doc-AI OCR + layout | OCR confidence < threshold → Textract (budgeted) |
| DOCX | Native structure (headings, lists, tables, tracked changes captured as metadata) | — |
| HTML | Readability-style boilerplate removal + heading structure | — |
| XLSX / CSV | Sheet-aware: each sheet → table blocks; header detection; large sheets summarized + row-group chunks | — |
| EML / MSG | Headers as metadata, body, attachments recursively ingested as child documents | — |

The output is one canonical **`parsed.json`** per version: pages → blocks (type, bbox, text, reading order, confidence) → tables (cells with row/col spans) → a page-level hash. Every later stage reads only this format, so new input formats never touch chunking or retrieval.

## 7. Chunking: structure-aware and hierarchical

```
Document
 └── Section  (from headings / numbering: "Article 7", "7.2 Termination")   ← parent unit, stored, not embedded
      └── Child chunk (≈512 tokens, paragraph-aligned, 64 overlap)           ← embedded + BM25
      └── Table chunk (whole table ≤ 1,024 tokens, else row groups with header repeated)
```

Rules:

1. Never split inside a sentence, list item, or table row. Prefer section boundaries over target size, so chunks run 128–768 tokens.
2. Every child chunk stores `section_path` ("Agreement › Article 7 › 7.2 Termination"), `page_start/end`, and character offsets into the page text. Citations resolve to exact spans through these offsets.
3. **Embedding text = contextual header + chunk text.** The header is deterministic: document title, type, date, and section path. LLM-generated chunk context (a short summary placing the chunk in its document) is an **eval-gated** enrichment. At Haiku 5.5 prices with a cached document prefix, it costs about $0.0001 per chunk: ≈$26K/month incremental and ≈$145K for the 100M backfill. It is switched on per corpus only if the eval shows a recall@20 gain of at least 3 points.
4. Parent sections are stored in S3 (and as a non-indexed `parent_text_ref` on the chunk) for **parent expansion** at answer time.
5. Chunk boundaries are computed by a pure function `chunk(parsed_doc, config) → list[Chunk]`. Its output is snapshot-tested against golden documents, so a change in chunking cannot slip through silently.

### Enrichment (deterministic first)

| Enrichment | Method |
|---|---|
| Legal citations (cases, statutes, regulations) | Grammar-based extractors (eyecite-style) → normalized citation ids |
| Parties, organizations, people | NER model (CPU) + tenant dictionaries |
| Dates, amounts, durations, jurisdictions | Rules + parsers |
| Document type (contract, opinion, memo, email…) | Small classifier. Falls back to Haiku for low confidence |
| Defined terms ("the 'Effective Date' means…") | Pattern extractor; stored per document for analysis agents |
| Document-to-document relations | Citations to other docs in the corpus, amendment-of, attachment-of, same-matter |

Entities and relations are written to PostgreSQL (`entities`, `entity_mentions`, `document_relations`) and denormalized onto chunks as keyword fields for filtering and entity-based retrieval (doc 05 §6).

## 8. Backpressure, retries, and poison messages

| Mechanism | Implementation |
|---|---|
| Bounded in-flight work | Each runner has a semaphore per downstream (GPU, Bedrock, OpenSearch). When it is full, the consumer **pauses partitions** instead of buffering in memory |
| Downstream push-back | OpenSearch `429 es_rejected_execution` and Bedrock `ThrottlingException` cause the client to back off adaptively (AIMD on concurrency) and raise lag. Lag drives KEDA scale-out only up to a ceiling set per downstream |
| Retry tiers | In-process retries for transient errors (3×, jittered) → `retry.1m` topic → `retry.15m` topic → DLQ. The error class decides the path: `TRANSIENT`, `THROTTLED`, `BAD_INPUT` (straight to DLQ), `BUG` (DLQ + alert) |
| Poison detection | The same `event_id` crashing a worker twice (crash-loop counter in Valkey) → DLQ without a third attempt |
| DLQ operations | `akp dlq inspect / redrive --error-class --since` CLI; redrive goes back through the retry topic; user-visible status shows `failed` with a reason |
| Fair share | Interactive lane quota per tenant (docs/min) enforced at intake. Overflow goes to the bulk lane, so one tenant's 2M-page upload cannot starve others |

## 9. Replay and reprocessing

| Need | Mechanism |
|---|---|
| Re-run one stage after a bug fix | Reset the consumer group offset to a timestamp; idempotency keys make reprocessing safe. Bump `pipeline_version` for stages whose output changes |
| Re-chunk or re-embed the corpus (new model, new chunker) | Temporal `ReindexWorkflow` enumerates versions from PostgreSQL in pages, emits into `ingest-bulk.*`, writes into a **new index** (`chunks-v2`), and flips the alias after the eval gate passes (blue/green, ADR-0007) |
| Rebuild OpenSearch from scratch (DR) | Same `ReindexWorkflow` from `embeddings.parquet` in S3. No re-embedding, no re-parsing |

S3 plus PostgreSQL is the source of truth. OpenSearch and Valkey are derived state and can always be rebuilt.

## 10. Deletion

Deletion is a workflow, not a call. `DeletionWorkflow` (Temporal) works through each step until it is done:

1. Mark the catalog row `deleting` (retrieval excludes it immediately through the `status` filter).
2. Delete chunks from OpenSearch (current and history indexes).
3. Delete S3 objects (raw, derived, embeddings) and their versions. The bucket lifecycle expires noncurrent versions.
4. Purge caches by tag and remove references in saved research results. Citations render as "source deleted".
5. Write a deletion certificate to the audit log: what was deleted, where, and when.

Tenant offboarding runs the same workflow at tenant scope and then deletes the tenant's dedicated index (if any) and schedules the KMS key for deletion (crypto-shredding).

## 11. Ingestion status model

`pending_upload → received → normalized → parsing → parsed → chunked → embedded → indexed (searchable)` with terminal states `noop`, `failed(reason)`, and `deleted`. The status projector is the **only** writer of `ingestion_status`. It consumes every topic and applies transitions monotonically (it ignores events for older versions), so retries and reordering across stages never move a status backwards.

## 12. Failure modes specific to ingestion

| Failure | Detection | Effect | Recovery |
|---|---|---|---|
| GPU pool exhausted (Spot reclaim) | GPU queue depth, pending pods | OCR docs slow down; native-text docs unaffected | Karpenter falls back to on-demand; parse routes non-urgent OCR to the bulk lane |
| Bedrock embedding throttling | `ThrottlingException` rate | Embed lag grows | AIMD backoff; cross-region inference profile; a provisioned-throughput option for backfills |
| OpenSearch write rejections | 429 rate, write queue | Index lag grows; search unaffected while rejections stay below threshold | Indexer backs off; bulk lane pauses first; refresh interval raised on the bulk target index |
| Corrupt or malicious file | Parser exception, timeout, scanner verdict | That document fails | `BAD_INPUT` → DLQ; sandboxed parsers (seccomp, no network, memory and CPU limits) |
| Schema-incompatible event | Consumer deserialization error | One partition stalls | Contract tests in CI; consumers support N and N−1 schema versions; DLQ on unknown version |
