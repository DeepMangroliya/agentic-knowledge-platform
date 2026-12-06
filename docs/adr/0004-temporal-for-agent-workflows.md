# ADR-0004: Temporal for durable agent workflows; no LangGraph checkpointing

- **Status:** Accepted (initial design, 2026-12-05). Re-evaluated at each scale-ladder stage.
- **Deciders:** Deep Mangroliya

## Context

Research workflows run for minutes, fan out in parallel, wait for human approval, and must survive worker and provider failures without repeating side effects or charges.

## Decision

Temporal Cloud is the only durable state for agent execution. Each LLM call and tool call is an activity. Plans are typed DAGs executed in topological waves of child workflows. Agents are a thin internal library (tool registry, validation, model routing, usage accounting). LangGraph is not used.

## Alternatives considered

- LangGraph with a checkpointer: good agent ergonomics, but retries, timeouts, multi-tenant scheduling and long waits would be application code, and combining it with Temporal creates two sources of truth.
- AWS Step Functions: durable, but JSON state machines are a poor fit for dynamic plans and code-heavy agent logic.
- Self-hosted Temporal: possible later; the persistence layer is a significant operational burden.

## Consequences

- Crash-safe, resumable, observable workflows with native approvals and cancellation.
- Workflow determinism rules must be followed; worker versioning is required for safe deploys.

## Revisit when

- Agent loops inside one activity become complex enough to need graph semantics; or Temporal Cloud action cost exceeds about 2× the self-hosting TCO.
