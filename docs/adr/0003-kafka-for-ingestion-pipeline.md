# ADR-0003: Kafka (MSK) as the ingestion event backbone

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Ingestion has several stages with different scaling, needs per-document ordering (versions), multiple independent consumers (indexer, status projector, enrichment, audit), backpressure and replay.

## Decision

MSK Provisioned (Redpanda locally) with document-keyed topics, the claim-check pattern (payloads in S3), tiered retry topics and DLQs per stage, and separate interactive and bulk lanes.

## Alternatives considered

- SQS + SNS: simpler, but no replay, weaker ordering (FIFO throughput limits), and fan-out needs extra plumbing.
- Kinesis: viable; smaller ecosystem and no local parity with Redpanda.
- Temporal workflow per document: about 30M actions a day; cost and operational load without a matching benefit.

## Consequences

- Replay by offset reset; per-document ordering; lag is the autoscaling signal.
- Kafka is an operational dependency. MSK manages brokers, and the outbox covers MSK outages.

## Revisit when

- Sustained throughput needs make Express brokers or tiered storage cheaper; or the event count drops so low that SQS would suffice.
