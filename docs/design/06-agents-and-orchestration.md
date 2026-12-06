# 06 — Agent Architecture, Orchestration, and Execution

> Status: Draft v0.1

## 1. Design position

The "orchestrator" is two things, and keeping them apart is the most important decision in this document:

- A **Planner agent** (an LLM) decides *what* to do. It turns a request into a typed, validated **plan**: a DAG of tasks with dependencies, budgets, and the specialist that should handle each task.
- A **Temporal workflow** (deterministic code) decides *how it gets done*: dependency order, parallelism, retries, timeouts, checkpoints, cancellation, human approvals, and cost limits.

LLMs never own execution state, retry logic, or permissions. Temporal never makes judgement calls. Each side does what it is reliable at.

## 2. Boundaries: agent, tool, workflow, or service?

| Use … | When the work … | Examples |
|---|---|---|
| **Deterministic service / function** | Has a correct answer that code can compute | Parsing, chunking, ACL filtering, citation span resolution, quote matching, document diff alignment, date math, dedup, cost accounting |
| **Tool** (typed function an agent may call) | Is a capability an agent needs, with fixed inputs and outputs | `search`, `find_documents`, `get_section`, `get_document_outline`, `compare_versions`, `follow_citations`, `lookup_entity`, `get_defined_terms` |
| **Single LLM call** (no agent loop) | Needs judgement but no iteration | Query rewrite, intent classification, claim splitting, per-section clause extraction, change characterization |
| **Agent** (LLM in a bounded loop with tools) | Needs iteration, where the next step depends on what was found | Research on a sub-question, open-ended document analysis, verification that may trigger more retrieval |
| **Workflow** | Spans many steps, must survive failures, may wait on humans | Research, bulk review, deletion, reindex |

**Anti-goals.** No "Citation Agent" (resolution is code). No "Retriever Agent" separate from research (retrieval is a tool). No LLM deciding whether a user may see a document. No agent-to-agent free-form chat.

## 3. Agent catalogue

| Agent | Model tier | Tools | Output schema | Loop bound |
|---|---|---|---|---|
| **Planner** | Sonnet | `get_document_outline`, `find_documents` (scoping only) | `ResearchPlan` (tasks, deps, specialist, budget, success criteria) | 1 call + ≤ 2 replans |
| **Research** | Haiku for query refinement and sufficiency checks; Sonnet only to escalate on ambiguity | `search`, `find_documents`, `follow_citations`, `lookup_entity`, `get_section` | `Findings` (sub-question, evidence ids, gaps, confidence) | ≤ 6 iterations or sufficiency ≥ threshold |
| **Document Analysis** | Haiku for the map step per section; Sonnet for the reduce step | `get_document_outline`, `get_section`, `get_defined_terms`, `compare_versions` | `DocumentAnalysis` (clauses, obligations, entities, risks, each with evidence ids) | Map-reduce, one pass + targeted follow-ups |
| **Reasoning & Synthesis** | Sonnet (Opus is an option for premium tenants and contested questions) | none; works only on the evidence ledger | `Answer` (sections, claims[], each claim with evidence ids, conflicts[], open questions) | 1 call + ≤ 2 revisions |
| **Verification** | Haiku for claim splitting and entailment screening; Sonnet to adjudicate borderline claims | `get_evidence`, `search` (gap filling) | `VerificationReport` (per-claim verdict, citation checks, unsupported spans) | ≤ 2 rounds |
| **Domain specialists** (legal research, contract review, regulatory change, financial filings) | Per specialist | Base tools + domain tools (e.g. `shepardize_like_status`, `playbook_rules`) | Domain schema extending a base | Declared in the specialist manifest |

### Domain specialists are plug-ins, not forks

A specialist is a **manifest** plus code, registered in the agent registry:

```yaml
name: contract_review.v1
applies_to: { intents: [contract_review, clause_extraction], doc_types: [contract, amendment] }
model_policy: { map: haiku-5-5, reduce: sonnet-5-5 }
tools: [get_document_outline, get_section, get_defined_terms, compare_versions, playbook_rules]
output_schema: akp_agents.domain.contracts.ContractReviewResult
prompts: prompts/contract_review/v1/
eval_suite: evals/contract_review/
budgets: { max_input_tokens: 400000, max_tool_calls: 60 }
```

The Planner selects specialists by intent and document type (**dynamic agent selection**). The registry validates that every tool a manifest requests exists and that its permission scopes are allowed for the tenant.

## 4. Shared task state: the evidence ledger

Agents do not message each other. They read and write a **shared, typed task state** owned by the workflow (a blackboard pattern):

```python
class TaskState(BaseModel):
    plan: ResearchPlan
    evidence: dict[str, EvidenceRef]      # "E1" -> pointer (chunk_id, version, span, sha); text kept in S3
    findings: dict[TaskId, Findings]
    analyses: dict[TaskId, DocumentAnalysis]
    draft: Answer | None
    verification: VerificationReport | None
    cost: CostLedger                      # tokens and USD per model, per task
    events: list[ProgressEvent]           # streamed to the client
```

- **Evidence ids are global within a workflow.** Every claim anywhere cites `E#`, and the citation module resolves `E#` to document, page, and span deterministically.
- **Workflow state holds references, not text.** Evidence text, tool outputs, and drafts larger than 8 KB go to S3 (`s3://…/workflows/{workflow_id}/…`). This keeps Temporal histories well under their size limits and makes replays cheap.

## 5. Research workflow

```mermaid
sequenceDiagram
  autonumber
  participant UI as Client (SSE)
  participant API as gateway-api
  participant WF as ResearchWorkflow (Temporal)
  participant PL as Planner
  participant RA as Research agents (parallel)
  participant DA as Doc Analysis
  participant SY as Synthesis
  participant VE as Verification
  participant R as Retrieval (tool)

  UI->>API: POST /v1/research {question, scope}
  API->>WF: start(workflow_id=uuid7, principal, tenant tier queue)
  API-->>UI: 202 {workflow_id, events_url}
  WF->>PL: plan(question, scope, tenant policy)
  PL-->>WF: ResearchPlan (5 tasks, DAG)
  alt plan cost > approval threshold
    WF-->>UI: progress: awaiting_approval (estimated cost, docs)
    UI->>API: POST /v1/research/{id}/approve
    API->>WF: update(approve)
  end
  par sub-questions with no dependencies
    WF->>RA: research(task 1)
    RA->>R: search / follow_citations (×n)
    RA-->>WF: Findings(1)
  and
    WF->>RA: research(task 2)
    RA-->>WF: Findings(2)
  and
    WF->>DA: analyze(docs in scope)
    DA-->>WF: DocumentAnalysis
  end
  WF->>PL: replan?(findings, gaps)  
  PL-->>WF: +1 task (gap) or done
  WF->>SY: synthesize(evidence ledger, findings)
  SY-->>WF: Answer draft (claims → E#)
  WF->>VE: verify(draft)
  VE->>R: gap-fill searches for weak claims
  VE-->>WF: VerificationReport
  alt unsupported claims
    WF->>SY: revise(draft, report)
    SY-->>WF: Answer v2
  end
  WF-->>UI: completed (answer, citations, verification summary, cost)
```

### Workflow code shape (Temporal Python SDK)

```python
@workflow.defn(name="ResearchWorkflow")
class ResearchWorkflow:
    def __init__(self) -> None:
        self.state: TaskState | None = None
        self.approved: bool | None = None
        self.cancel_requested = False

    @workflow.run
    async def run(self, req: ResearchRequest) -> ResearchResultRef:
        budget = Budget.from_policy(req.tenant_policy)
        plan = await workflow.execute_activity(
            plan_research, req, start_to_close_timeout=timedelta(seconds=60),
            retry_policy=LLM_RETRY)
        self.state = TaskState.new(plan)

        if plan.estimated_cost_usd > req.tenant_policy.approval_threshold_usd:
            await self._emit("awaiting_approval", plan.summary())
            await workflow.wait_condition(lambda: self.approved is not None,
                                          timeout=timedelta(hours=24))
            if not self.approved:
                return await self._finish(status="rejected")

        for wave in plan.topological_waves():                 # parallel within a wave
            results = await asyncio.gather(*[
                workflow.execute_child_workflow(
                    TASK_WORKFLOWS[t.specialist], t.to_input(req.principal_ref),
                    id=f"{workflow.info().workflow_id}/{t.id}",
                    task_queue=req.queue)
                for t in wave], return_exceptions=True)
            self.state.merge(wave, results)                     # failed tasks recorded as gaps
            budget.charge(self.state.cost)
            if budget.exhausted or self.cancel_requested:
                break
            plan = await self._maybe_replan(budget)

        draft = await workflow.execute_activity(synthesize, self.state.ref(), ...)
        report = await workflow.execute_activity(verify, draft.ref(), ...)
        if report.needs_revision and budget.allows("revision"):
            draft = await workflow.execute_activity(revise, draft.ref(), report.ref(), ...)
            report = await workflow.execute_activity(verify, draft.ref(), ...)
        return await self._finish(status="completed", draft=draft, report=report)

    @workflow.update
    async def approve(self, decision: ApprovalDecision) -> None:
        self.approved = decision.approved

    @workflow.signal
    def cancel(self) -> None:
        self.cancel_requested = True

    @workflow.query
    def progress(self) -> ProgressSnapshot:
        return ProgressSnapshot.of(self.state)
```

Every LLM call and tool call runs inside an **activity**, which makes it checkpointed, retryable, and observable. The workflow function itself only coordinates, so replays are deterministic.

## 6. The research agent loop (inside an activity sequence)

```
for i in range(max_iterations):
    queries   = refine(sub_question, findings_so_far)          # Haiku
    evidence  = search(queries, filters, mode="research_step") # tool, ACL-scoped
    findings  = assess(sub_question, evidence)                 # Haiku: what is answered, what is missing
    if sufficiency(findings) >= τ or no_new_evidence(i):       # calibrated rerank + judge; τ from eval
        break
    expand_strategy(findings.gaps)                             # broaden filters, follow citations, find_documents
```

Stop conditions are numeric (calibrated sufficiency, no new evidence in the last iteration, budget exhausted) rather than "the model says it is done". Each iteration is its own activity, so a crash loses at most one iteration.

## 7. Document analysis and comparison

- **Map-reduce over structure.** The outline comes from `parsed.json`. Each section is mapped with Haiku into a typed schema (clauses, obligations, parties, dates, amounts, each with evidence spans). The reduce step (Sonnet) consolidates, resolves defined terms, and flags inconsistencies, such as a notice period that differs between §7.2 and Schedule B.
- **Version comparison is deterministic first.** Sections are aligned by heading path and fuzzy title match, then a text diff runs per aligned pair. Only *changed* section pairs go to the LLM, to classify materiality ("changes liability cap from 12 to 6 months of fees"). Cost scales with the size of the change, not the size of the document.
- **Multi-document comparison** (for example, one clause across 400 contracts) runs as a `BulkReviewWorkflow`: fan out in batches of 50 child workflows, apply per-tenant concurrency caps, write results to a table artefact, and require approval when the estimated cost exceeds the threshold.

## 8. Verification

| Check | Method | Deterministic? |
|---|---|---|
| Every claim cites at least one `E#` | Schema validation | Yes |
| Cited `E#` exists in this workflow's ledger and is ACL-visible *now* | Ledger lookup + re-check of the ACL fingerprint at completion | Yes |
| Quoted text appears in the cited evidence | Exact match, then normalized fuzzy match (≥ 0.95) on the span | Yes |
| Numbers, dates, and amounts in a claim appear in the cited evidence | Extract and compare | Yes |
| Claim is entailed by the cited evidence | Haiku entailment screen → Sonnet adjudication for "uncertain" | No (LLM judge, calibrated on the eval set) |
| Conflicting evidence is acknowledged | Detect evidence pairs with opposite polarity on the same proposition; check that the answer mentions them | Partly |

Outcome per claim: `supported`, `partially_supported`, `unsupported`, or `contradicted`. Unsupported claims trigger one gap-fill search. If they remain unsupported, they are removed or visibly marked. The final answer carries a verification summary ("27 claims, 26 supported, 1 marked as unverified").

## 9. Execution guarantees

| Requirement | Mechanism |
|---|---|
| Stateful execution, checkpointing, resumability | Temporal event history; every step is an activity or child workflow |
| Parallel and sequential execution, dependencies | Plan DAG → topological waves → `asyncio.gather` of child workflows |
| Timeouts | Per-activity `start_to_close` (LLM: 60–120 s); `heartbeat_timeout` for long tool calls; workflow run timeout from tenant policy |
| Retries | Activity retry policies by error class: provider throttling (exponential, up to 10 min), transient I/O (5 attempts), schema violation (≤ 2 repair attempts with the validator error fed back, then non-retryable) |
| Human approval | `@workflow.update` handlers with validation. The workflow waits durably for days if needed |
| Cancellation | `cancel` signal plus Temporal cancellation, which propagates to activities through heartbeats. Partial results are saved |
| Recovery | Worker loss → activity retried elsewhere. Region loss → see doc 12 (Temporal Cloud multi-region namespace) |
| Workflow versioning | Temporal Worker Versioning (pinned deployments for long-running workflows) plus `workflow.patched()` for small changes. Prompts and schemas are versioned, and the version is recorded in each activity's result |
| Cost tracking | Each LLM activity returns `Usage` (tokens in, cached, out; model; USD). The workflow keeps a `CostLedger`, which is emitted to metrics and stored with the result |
| Budgets | Hard per-workflow token/USD budget from tenant policy, checked before each wave and each LLM activity |

## 10. Isolation between users and tenants

- **Task queues by tier** (`agents-standard`, `agents-premium`, `agents-bulk`), each with its own worker deployment and autoscaling, so bulk reviews cannot occupy interactive workers.
- **Per-tenant concurrency limits.** A distributed semaphore in Valkey caps concurrent workflows and concurrent LLM activities per tenant. Excess workflows wait in a `queued` state that is visible to the user.
- **Provider quota partitioning.** Bedrock throughput is split into per-tier token buckets, so a tenant's bulk job cannot consume the interactive quota.
- **Bulkheads in workers.** Separate semaphores for LLM, retrieval, and S3 calls stop one slow dependency from exhausting a worker.

## 11. Tool permission boundaries

- Tools declare **scopes** (`read:shared_corpus`, `read:tenant_corpus`, `read:workflow_artifacts`, `write:workflow_artifacts`, `external:web`). The specialist manifest requests scopes, and tenant policy grants them.
- **The principal is injected, never passed by the model.** Tool functions receive `PrincipalContext` from the activity context. LLM-supplied arguments cannot contain tenant, user, or ACL fields, because the Pydantic tool input models do not have those fields.
- **No tool sends corpus content outside the platform.** `external:web` (if enabled) accepts only model-generated query strings, never evidence text.
- **Prompt-injection posture.** Retrieved text is wrapped as quoted data with provenance tags. System prompts instruct models to treat it as untrusted. Tools are read-only. The worst a successful injection can do is degrade an answer, and verification is designed to catch that.

## 12. Why not LangGraph (or another agent framework) for orchestration

| Consideration | LangGraph | Temporal + thin agent library (chosen) |
|---|---|---|
| Durable execution across process and host failure | Checkpointer persists graph state; retries and timeouts are partly application concerns | Core feature: retries, timeouts, heartbeats, and histories built in and battle-tested |
| Long waits (human approval for hours or days) | Interrupts + checkpointer | Native and cheap: `wait_condition` with a durable timer |
| Multi-tenant scheduling and isolation | Application-level | Task queues, worker versioning, rate limiting |
| Agent ergonomics (tool calling, state graph) | Strong | Thin internal library: ≈500 lines covering the tool registry, schema validation and repair, model routing, and usage accounting |
| Two sources of truth risk | If combined with Temporal, the checkpointer and Temporal history disagree on failure | One source of truth |

**Decision.** Temporal is the only durable state for agent execution. LangGraph is not used inside activities either: an activity is one LLM call or one bounded tool loop, which does not need a graph framework. This is revisited if agent loops inside one activity become complex enough to need graph semantics (ADR-0004).
