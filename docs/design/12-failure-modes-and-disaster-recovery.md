# 12 — Failure-Mode Analysis and Disaster Recovery

> Status: Draft v0.1

## 1. Principles

1. **Durable first, derived later.** S3 and PostgreSQL are the source of truth. OpenSearch, Valkey, Kafka offsets, and caches are derived and can be rebuilt. Recovery plans rebuild derived state; they never "repair" it by hand.
2. **Fail closed on authorization, fail open on quality.** If an authorization dependency is unhealthy, deny. If a quality dependency is unhealthy (reranker, query understanding), degrade and say so.
3. **Every degradation is visible.** Responses carry `coverage: partial` or a `degraded` flag, and the UI shows it. Silent degradation is treated as a bug.

## 2. Failure-mode analysis

| Component | Failure | Detection | Blast radius | Mitigation / degradation | Recovery |
|---|---|---|---|---|---|
| gateway-api pod | Crash, OOM | Liveness probe, 5xx rate | In-flight requests on that pod | ≥ 3 replicas across AZs; SSE resumes via `Last-Event-ID` | K8s restart; no state to recover |
| AZ | Loss of one AZ | AWS Health, multi-signal alarms | ⅓ of capacity | All tiers are 3-AZ. OpenSearch Multi-AZ with Standby fails over; Aurora promotes a reader (< 1 min typical); MSK RF=3, `min.insync.replicas=2` | Karpenter replaces nodes in the healthy AZs |
| OpenSearch (one domain) | Red cluster, overload, long GC | Cluster health, p99, rejected requests | Retrieval against that corpus | Per-domain circuit breaker; the other domain's results are returned with `coverage: partial`; hedged k-NN requests; ingestion writes back off first | Managed node replacement; snapshot restore if data is lost; `ReindexWorkflow` from S3 as a last resort |
| OpenSearch | Bad mapping or analyzer deploy | Eval gate, canary queries | New index generation only | Blue/green aliases; the old generation is kept for 7 days | Alias flip back (seconds) |
| Aurora writer | Failover, storage issue | RDS events, connection errors | Writes pause ≈30–60 s | Retries with jitter at the repository layer; Kafka consumers pause (lag grows); API reads continue from readers | Automatic failover; the RDS Proxy connection pool keeps clients stable |
| MSK | Broker loss | Under-replicated partitions | None at RF=3 with 1 broker down | Producers retry; idempotent producer on | Managed broker replacement |
| MSK | Cluster unavailable | Producer errors | Pipeline stalls; serving unaffected | Uploads still land in S3. Intake writes `pending_events` rows to PostgreSQL (transactional outbox) | Outbox relay drains to Kafka on recovery |
| Kafka consumer | Poison message | Crash-loop counter | One partition | DLQ after 2 crashes (doc 04 §8) | Fix → redrive from DLQ |
| Consumer lag | Sustained growth | Lag SLO burn alert | Freshness SLO | KEDA scale-out up to the downstream ceiling; the bulk lane is paused to protect interactive | Drains on its own; capacity review |
| Bedrock (LLM) | Throttling, regional degradation | 429 rate, latency | Answers and agent steps | Cross-region inference profiles; per-tier token buckets; fallback model (Sonnet → Haiku with a "reduced quality" flag); **retrieval-only mode** returns evidence without generation | Automatic once provider quotas recover; workflows resume from their last activity |
| Bedrock (embeddings) | Throttling | 429 rate | Ingestion freshness | AIMD backoff; the bulk lane yields | Lag drains |
| Reranker GPUs | Pool down or saturated | Queue depth, errors | Relevance quality | Fall back to RRF order with lower confidence; reduce rerank depth (100 → 30) under load | Node replacement; on-demand capacity |
| Doc-AI GPUs | Spot reclaim wave | Pending pods, queue depth | OCR freshness | On-demand fallback node pool; non-urgent OCR deferred to the bulk lane | Automatic |
| Valkey | Node or cluster loss | Connection errors | Caches, rate limits, revocation overlay, SSE fan-out | Caches miss through to sources. Rate limiting falls back to local per-pod limits. **Revocation overlay falls back to a PostgreSQL check (fail closed).** SSE falls back to polling `workflow_events` | Multi-AZ replica promotion; caches warm again |
| Temporal Cloud | Namespace unavailable | SDK errors | Research workflows (new and in-flight) | Quick answers still work. New research requests are accepted and queued in PostgreSQL | Multi-region namespace failover; queued starts are replayed; in-flight workflows resume exactly where they were |
| Agent worker | Crash mid-activity | Heartbeat timeout | One activity | Temporal retries on another worker; activities are idempotent | Automatic |
| LLM output | Schema violation, hallucinated citation | Validators, verification | One answer | Repair loop (≤ 2); unsupported claims removed or flagged | — |
| Bad deploy | Error or latency regression | Argo Rollouts analysis | The canary share | Automated rollback | — |
| Data corruption by a bug (for example, a bad chunker) | Eval regression, golden-doc snapshot diff | Index generation | Pipeline version pinned per artefact | Fix → bump `pipeline_version` → `ReindexWorkflow` for affected versions |
| Region | Full regional outage | Multi-signal, human decision | Everything in the region | DR failover (§3) | Fail back after recovery and resync |

## 3. Disaster recovery

**Strategy: warm standby in a second region.** Targets: **RPO ≤ 15 min, RTO ≤ 4 h** for the platform. Tenants that need more can buy a dedicated active-active cell.

| Store | Replication to DR | Effective RPO | Failover action |
|---|---|---|---|
| S3 (raw, derived, workflows) | Cross-Region Replication with Replication Time Control | ≤ 15 min (RTC SLA) | Point configuration at the DR buckets |
| Aurora PostgreSQL | Aurora Global Database | Typically ≈1 s | Managed failover (switchover) promotes the secondary |
| OpenSearch: shared corpus | Cross-cluster replication to a DR follower domain (read-only until promoted) | Minutes | Stop replication, promote, repoint |
| OpenSearch: tenant corpus | Hourly snapshots to S3 (replicated), plus `ReindexWorkflow` from `embeddings.parquet` for the gap since the last snapshot | ≤ 1 h of index state; **0 data loss** because the gap is re-derived from S3 | Restore the snapshot, then replay the delta (documents with `valid_from` after the snapshot time) |
| Kafka | Not replicated. Events are re-derivable | n/a | **Reconciler**: scan `ingestion_status` for non-terminal states and re-emit `doc.received` from S3 |
| Temporal | Temporal Cloud multi-region namespace | Seconds | Namespace failover; workers in DR connect |
| Valkey | Not replicated | n/a | Cold start |

### Why the tenant search domain is not continuously replicated

Cross-cluster replication for the write-heavy tenant domain would roughly double that tier's cost (≈$6–7K/month more at 100M documents) to improve index RPO from about 1 h to minutes. With snapshot-plus-replay, **no document is lost**, because S3 and PostgreSQL hold everything. What is lost is up to an hour of *indexing work*, which the replay redoes. The trade-off is revisited if the DR drill misses the 4 h RTO (restore time for ≈9 TB is the number to measure).

### Failover runbook (summary)

1. Declare the incident. Freeze deploys. Confirm the primary region is impaired, using several independent signals.
2. Promote Aurora Global DB in DR. Fail over the Temporal namespace.
3. Promote the shared-corpus follower domain. Start the tenant-domain snapshot restore.
4. Scale the DR EKS node pools (pre-provisioned Karpenter limits). Argo CD syncs the DR overlays.
5. Flip DNS (Route 53 health-checked records) for the API. Serve with `coverage: partial` for tenant content until the restore completes, which the UI shows as a banner.
6. Run the reconciler to re-drive non-terminal ingestion and replay the index delta.
7. Fail back on a planned schedule with reverse replication.

## 4. Backups

| Store | Backup | Retention | Restore test |
|---|---|---|---|
| Aurora | Continuous (PITR) + daily snapshots copied to DR and to a backup account (AWS Backup, vault lock) | 35 days PITR; 1 year monthly | Monthly automated restore + integrity checks |
| S3 | Versioning + CRR + Object Lock for audit buckets | Lifecycle by tenant policy | Quarterly sample restore |
| OpenSearch | Automated + manual hourly snapshots to S3 | 7 days hourly, 30 days daily | Monthly restore into staging + eval smoke test |
| Temporal | Managed | Per Temporal Cloud | Failover drill semi-annually |

## 5. Verifying resilience

- **Chaos experiments** (AWS Fault Injection Service + Chaos Mesh in staging, monthly). Each experiment has a hypothesis, a steady-state metric, and an abort condition:
  - Kill 30% of agent workers during 200 research workflows → all workflows complete, none duplicated.
  - Blackhole one OpenSearch domain → answers return `coverage: partial` within budget, with no 5xx.
  - Throttle Bedrock to 20% → research p95 degrades, no workflow fails, and interactive users are protected over bulk.
  - Inject duplicate Kafka deliveries (consumer offset reset) → zero duplicate versions, chunks, or embeddings charges.
  - Valkey outage → the revocation probe still passes (fail closed).
- **DR drill** twice a year in staging (full failover) and annually in production (read-only promotion test). Measured RTO and RPO are recorded in `docs/benchmarks/dr-*.md`.
