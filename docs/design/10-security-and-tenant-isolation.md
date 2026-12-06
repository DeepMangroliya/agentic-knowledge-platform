# 10 — Security and Tenant-Isolation Model

> Status: Draft v0.1

## 1. Threat model (what we defend against first)

| # | Threat | Impact | Primary controls |
|---|---|---|---|
| T1 | A user sees another tenant's content (search result, citation, cache hit, LLM output) | Catastrophic: contractual and regulatory | Tenant from token only; in-engine filters; routing; RLS; ACL-scoped cache keys; isolation tests in production |
| T2 | A user sees a document in their own tenant they are not allowed to (ethical wall, matter restriction) | Severe, especially in legal | Document ACLs + deny lists in the engine filter; revocation overlay; citation re-check on read |
| T3 | Revoked access still works for some time | Severe | ACL fast path (p95 ≤ 60 s) plus a revocation overlay checked on every request |
| T4 | Prompt injection in a document makes an agent leak or misreport | High | Read-only tools; no egress tools carrying evidence; data/instruction separation; verification agent |
| T5 | Sensitive data leaks through logs, traces, or analytics | High | No document text in logs or traces; hashes and ids only; prompt capture off by default |
| T6 | Compromised workload credentials | High | Pod Identity with least privilege per deployable; no long-lived keys; VPC endpoints with endpoint policies |
| T7 | Insider or admin misuse | High | Break-glass access with approval; all admin actions audited; customer-visible access log |
| T8 | Data not actually deleted | Regulatory | Deletion workflow with certificate; crypto-shredding at tenant level |

## 2. Identity

- **Users.** Federated SSO per tenant (OIDC or SAML through the platform IdP broker). SCIM provisioning for users and groups. Access tokens are short-lived (≤ 15 min), carry `tenant_id`, `sub`, and `sid`, and are validated at the API with cached JWKS.
- **Groups and principals.** Group membership comes from SCIM and from DMS ACL sync. Memberships are flattened (transitive closure) at sync time into `effective_principals(user)`, cached in Valkey, and stored in PostgreSQL.
- **Services.** EKS Pod Identity, one IAM role per deployable. For example, `ingest-embed` can call `bedrock:InvokeModel` for embedding models only and read and write only `derived/*` prefixes.

## 3. Authorization model

**RBAC for actions, ABAC plus ACLs for data.**

| Layer | Question | Model |
|---|---|---|
| Action | May this user start a bulk review, approve a workflow, upload, administer? | Roles per tenant: `viewer`, `researcher`, `reviewer`, `matter_admin`, `tenant_admin`. Cedar policies evaluated in-process |
| Corpus | Which shared collections may this tenant see? | `entitlements` → `entitlement_keys` filter + index selection |
| Document | May this user read this tenant document? | `tenant_id = T` ∧ (`acl_principals ∩ P ≠ ∅`) ∧ (`acl_deny_principals ∩ P = ∅`) ∧ `classification ≤ clearance(user)` ∧ `status = active` |

`P` is the user's effective principal set (user id + all groups + matter memberships).

### One compiler, two targets, proven equivalent

`akp_authz.compile(principal) -> AuthzFilter` produces both the OpenSearch `bool` filter and the SQL predicate from **one** definition. Property-based tests (Hypothesis) generate random principals, documents, and ACLs and assert three things:

1. The OpenSearch filter, evaluated against a local OpenSearch, matches the reference Python predicate.
2. The SQL predicate matches the reference predicate.
3. No generated query ever returns a document whose `tenant_id` differs from the principal's.

These tests block merges.

```json
{ "bool": { "filter": [
    { "term":  { "tenant_id": "t_4821" } },
    { "term":  { "status": "active" } },
    { "terms": { "acl_principals": ["u:4410", "g:litigation-team", "g:all-staff", "m:8812"] } },
    { "terms": { "classification": ["public", "internal", "confidential"] } }
  ],
  "must_not": [ { "terms": { "acl_deny_principals": ["u:4410", "g:litigation-team", "g:all-staff", "m:8812"] } } ] } }
```

Users with very large principal sets (more than 1,000 groups) use a `terms` lookup against a per-user principals document instead of an inline list. The cost of that is measured in the benchmark (doc 14, B-4).

## 4. Enforcement points: authorization before relevance

```mermaid
flowchart LR
  A[JWT → PrincipalContext<br/>tenant from token only] --> B[ACL filter compiled]
  B --> C[OpenSearch query:<br/>filter inside BM25 and k-NN legs]
  C --> D[Revocation overlay check<br/>Valkey recent revocations]
  D --> E[Reranker sees only D's output]
  E --> F[LLM context built only from EvidenceSet]
  F --> G[Answer + citations]
  G --> H[Citation resolve: ACL re-check at read time]
  B -.-> K[Cache keys include<br/>acl_fingerprint + index_generation]
```

| Point | Rule |
|---|---|
| Construction of `PrincipalContext` | Only the authn middleware and the Temporal activity interceptor (from a signed workflow header) can create one. Tools and agents receive it and cannot alter it |
| Search | Filters are applied *in the engine* on both legs. Application-side post-filtering is never the primary control: it is a recall bug when used alone and a leak if it is ever forgotten |
| Rerank / LLM | They receive only `EvidenceSet` items. There is no code path from the raw OpenSearch response to a prompt |
| Caches | Keys include `tenant_id` and `acl_fingerprint`. Retrieval caches store ids, not text. Text fetched for display is re-authorized |
| Workflows | The workflow carries the initiating principal. When results are shared with another user, evidence is **re-filtered for the viewer**, and citations the viewer cannot see are shown as "restricted source" |
| Citations | `GET /v1/citations/...` re-checks the ACL on every call. Answers saved before a revocation stop revealing revoked sources |
| PostgreSQL | RLS on every tenant table (`SET LOCAL akp.tenant_id`) |
| OpenSearch | Fine-grained access control: each service role is mapped to the index patterns it needs (ingestion: write to its lane's indexes; API: read-only). Document-level security is not used as the primary control (the application filter is), but dedicated-domain tenants also get a DLS role as a second layer |
| S3 | Per-tenant buckets and KMS keys; bucket policies restricted to VPC endpoints and the deployable's roles |

## 5. Revocation

1. The control plane commits the ACL or group change in PostgreSQL and publishes `acl.changed` with `is_revocation=true`.
2. It also immediately adds `(principal, document | matter)` to a **revocation overlay** in Valkey with a 15-minute TTL, and invalidates affected principal-context caches.
3. Retrieval checks candidates against the overlay before reranking. This is a cheap set lookup on fewer than 200 candidates.
4. The ACL fast-path consumer updates OpenSearch chunks (`_update_by_query` scoped to the document ids) with a p95 target of 60 s. Once the update is indexed, the overlay entry is redundant, and the TTL takes it out.
5. If Valkey is unavailable, retrieval falls back to a PostgreSQL check of `document_acl` for the candidate set. That is slower but correct (*fail closed*).

## 6. Encryption and secrets

| Data | At rest | In transit |
|---|---|---|
| S3 | SSE-KMS with a **per-tenant customer managed key**; bucket keys enabled to reduce KMS calls | TLS via the VPC endpoint |
| OpenSearch | Domain encryption (AWS KMS). BYOK tenants get dedicated domains with their key | TLS 1.2+, node-to-node encryption |
| Aurora | KMS (cluster key); field-level encryption is not needed because no document text is stored | TLS required (`rds.force_ssl`) |
| MSK | KMS | TLS, IAM auth |
| Valkey | At-rest encryption | TLS + AUTH via IAM |
| Temporal Cloud | Payloads encrypted client-side by a **data converter** with a KMS-backed key. Temporal never sees plaintext evidence or prompts | mTLS |

Secrets live in AWS Secrets Manager and are synced by External Secrets, with rotation on. Containers have no secrets in images or environment manifests.

**Crypto-shredding.** Offboarding a tenant schedules deletion of its KMS key after the deletion workflow completes. Any remaining backups or replicas encrypted with that key become unreadable.

## 7. Audit

Logged (append-only, hash-chained, exported to S3 Object Lock and optionally to the tenant's SIEM):

- Authentication events, role and ACL changes, entitlement changes, admin actions (including break-glass).
- `search.execute` (query hash, filters, result document ids), `answer.generate` (workflow id, cited document ids), `document.read` (citation resolution, viewer opens), `document.delete`, and export events.
- Authorization denials, with the policy that denied them.

Query text is stored as a salted hash by default. Tenants can opt in to storing full text for their own investigations, with a retention limit.

## 8. Data retention, deletion, and legal hold

- Retention policy per tenant and per collection (`retention_until` on documents). Expiry runs the same `DeletionWorkflow` as user-initiated deletion.
- **Legal hold** overrides retention and user deletion. It is set by `matter_admin` or above and fully audited.
- Deletion SLA: searchable removal ≤ 5 min; full removal from every primary store ≤ 24 h; backups age out by policy, or immediately by crypto-shredding for tenant offboarding.

## 9. PII and sensitive data

- **Detection.** At the enrichment stage, Presidio-style recognizers plus custom ones (SSN, bank account, health identifiers) tag chunks with `pii_types` (stored as a keyword field and in PostgreSQL), so tenants can filter or restrict access by classification.
- **Policy, not blanket redaction.** In legal work, PII is often the substance of the document, so it is not removed from evidence. Tenants can choose to (a) restrict PII-tagged chunks to a role, (b) mask selected PII types in LLM context, or (c) exclude collections from LLM processing altogether.
- **Telemetry hygiene.** Logs and traces carry ids, hashes, counts, and timings, never document text, prompts, or completions. Prompt and completion capture for debugging is off by default, enabled per tenant with consent, encrypted, and kept for 30 days at most.

## 10. LLM-specific controls

- All inference goes through Bedrock in-region via PrivateLink. The model allow-list is set per tenant policy. Prompts and completions are not used for training, under the provider's terms (confirmed in the vendor review).
- Evidence is wrapped in delimited, provenance-tagged blocks, and system prompts state that retrieved content is untrusted data.
- Tools are read-only. There is no tool that sends evidence text to an external destination. Web access (if ever enabled) takes only model-written queries.
- Output checks: verification (doc 06 §8), plus a scan for canary strings planted in honeytoken documents (§11).

## 11. Proving isolation continuously

| Test | When | Pass criterion |
|---|---|---|
| Property-based authz equivalence (§3) | Every PR | 100% |
| Cross-tenant integration suite: 2 synthetic tenants with overlapping content; every API is exercised as tenant A looking for B's unique tokens | Every PR + nightly against staging | Zero hits |
| **Honeytoken tenants in production**: synthetic tenants whose documents contain unique canary phrases; probes from other tenants search for them every 5 min; LLM outputs are scanned for canaries | Continuous | Zero hits; any hit pages on-call as a SEV-1 |
| Revocation latency probe: revoke a synthetic user, then search until the document disappears | Every 15 min | p95 ≤ 60 s |
| External penetration test, including prompt-injection red teaming | Before GA and twice a year | No high findings open |
