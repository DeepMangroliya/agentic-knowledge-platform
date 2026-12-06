# 09 — Infrastructure and Deployment Architecture (AWS)

> Status: Draft v0.1

## 1. Topology

```mermaid
flowchart TB
  subgraph Region["us-east-1 (primary)"]
    subgraph VPC["VPC · 3 AZs · private subnets only (except ALB)"]
      ALB[ALB + WAF]
      subgraph EKS["EKS cluster (one per region)"]
        NP1[api pool<br/>m7g · on-demand]
        NP2[agent pool<br/>m7g · on-demand + Spot for bulk]
        NP3[ingest-cpu pool<br/>c7g · Spot-first]
        NP4[gpu-docai pool<br/>g6.xlarge · Spot-first]
        NP5[gpu-rerank pool<br/>g6.xlarge · on-demand]
        NP6[system pool<br/>Karpenter, KEDA, OTel, Argo CD]
      end
      OS1[(OpenSearch: shared domain<br/>Multi-AZ with Standby)]
      OS2[(OpenSearch: tenant domain<br/>Multi-AZ with Standby)]
      AUR[(Aurora PostgreSQL<br/>writer + 2 readers)]
      MSK[(MSK · 3 brokers · 3 AZ)]
      VK[(ElastiCache Valkey<br/>cluster mode · Multi-AZ)]
      VPCE[[VPC endpoints:<br/>S3 · Bedrock runtime · KMS · STS · Secrets Manager · ECR]]
    end
    S3[(S3 · per-tenant buckets · versioned · SSE-KMS)]
    BR[[Amazon Bedrock]]
  end
  TC[(Temporal Cloud<br/>multi-region namespace)]
  subgraph DR["us-west-2 (DR, warm standby)"]
    AUR2[(Aurora Global DB secondary)]
    S32[(S3 CRR replicas)]
    OS3[(OpenSearch: restore target<br/>+ shared domain replica via CCR)]
    EKS2[EKS scaled to minimum]
  end
  ALB --> NP1
  NP1 & NP2 & NP3 --> OS1 & OS2 & AUR & MSK & VK
  NP1 & NP2 & NP3 --> VPCE --> S3 & BR
  NP2 <--> TC
  AUR -. async replication .-> AUR2
  S3 -. CRR .-> S32
  OS1 -. cross-cluster replication .-> OS3
```

## 2. Choices and justification

| Layer | Choice | Alternatives | Why |
|---|---|---|---|
| Compute | EKS + Karpenter | ECS/Fargate; Lambda | GPU pools, Spot mixing, KEDA on Kafka lag and Temporal backlog, and one deployment model for 5 workloads. Fargate has no GPU support. Lambda limits (15 min, no GPU) rule it out for workers |
| Autoscaling | Karpenter for nodes; KEDA for pods (Kafka lag, Temporal task queue backlog, Prometheus queries); HPA for API | Cluster Autoscaler | Faster bin-packing, Spot diversification, consolidation |
| Search | Amazon OpenSearch Service, 2 domains, Multi-AZ with Standby, dedicated masters, gp3 | Self-managed on EKS | Managed upgrades, snapshots, FGAC, VPC; standby gives AZ-loss failover without reindexing |
| Database | Aurora PostgreSQL (I/O-Optimized once I/O spend passes ≈25% of the Aurora bill), Global Database to DR | RDS PostgreSQL; DynamoDB | Fast failover; cross-region RPO in seconds; RLS; relational catalog |
| Streaming | MSK Provisioned (3 × kafka.m7g.large, tiered storage off at first) | MSK Serverless; Redpanda Cloud; Kinesis | Kafka API compatibility with local Redpanda; predictable cost at a steady rate; partitions under our control |
| Workflows | **Temporal Cloud** | Self-hosted Temporal on EKS + Aurora/Cassandra | Running the Temporal persistence layer at scale is a team's full-time job. Cloud provides multi-region namespaces. Revisit if action costs exceed ≈2× the self-hosting TCO |
| Cache | ElastiCache for Valkey, cluster mode, Multi-AZ | Redis OSS; MemoryDB | Cheaper than Redis and API-compatible. Durability is not required |
| LLM and embeddings | Amazon Bedrock via PrivateLink, with cross-region inference profiles for burst | Direct vendor APIs | Data stays on AWS and in-VPC, with IAM, CloudTrail, and regional controls tenants expect |
| GPU inference | g6.xlarge (L4 24 GB); TEI for the reranker; custom batching server for doc-AI | Inferentia2; SageMaker endpoints | L4 runs cross-encoders and layout models efficiently. Inferentia2 is a later cost experiment. SageMaker adds a second deployment platform |
| Delivery | GitHub Actions (build, test, sign images with cosign) → ECR → Argo CD (GitOps) with Argo Rollouts canaries | Spinnaker; Flux | Declarative, auditable, progressive delivery with automated SLO analysis |
| IaC | Terraform (modules per layer, one state per environment and layer) + Helm | CDK; Pulumi | Team familiarity, provider maturity, policy-as-code (OPA conftest) in CI |
| Secrets | AWS Secrets Manager + External Secrets Operator; EKS Pod Identity for AWS access | Vault | No static credentials. Rotation is managed |

## 3. Environments

| Environment | Shape | Data |
|---|---|---|
| `local` | `docker compose`: Redpanda, OpenSearch 2.19 (single node), PostgreSQL 16, MinIO, Temporal dev server, Valkey, a CPU reranker, a stub Bedrock (recorded responses) or a real Bedrock dev account | Synthetic + public-domain corpus (100K docs) |
| `dev` | Shared AWS account, smallest instance sizes, single AZ | Synthetic |
| `staging` | Production-shaped at 1/10 scale, 3 AZ | 10M-doc benchmark corpus; load and chaos tests run here |
| `prod` | Per region; multi-account (one AWS account per environment, plus separate accounts for security/log archive) | Customer |

## 4. Workload isolation on the cluster

- **Node pools by plane** with taints and tolerations, so ingestion can never schedule onto API or agent nodes.
- **Namespaces** per deployable, with ResourceQuotas and LimitRanges, and NetworkPolicies (default deny; only explicit egress to data-plane endpoints).
- **PriorityClasses**: `serving-critical` > `agents-interactive` > `ingest-interactive` > `agents-bulk` = `ingest-bulk`. Under node pressure, bulk work is preempted first.
- **PodDisruptionBudgets** on API, agent workers, and the reranker.
- **Large-tenant silos.** A tenant can be moved to dedicated OpenSearch indexes or a domain, dedicated task queues and worker deployments, and (rarely) a dedicated cell, all by configuration in the control plane.

## 5. Cells (the 100M → 1B path)

The first production deployment is **one cell per region**. When one cell nears its limits (OpenSearch domain size, MSK partitions, Aurora writer IOPS, blast radius), new tenants are placed in **cell 2**, with an identical stack. A thin **cell router** at the edge maps `tenant → cell` from a global directory (DynamoDB global table). The shared corpus is replicated into each cell by cross-cluster replication from a publishing domain. Nothing here needs to be built until the 100M-document stage shows a cell limit. Code stays cell-agnostic now: there are no global singletons, and every resource address comes from configuration.

## 6. Deployment safety

| Mechanism | Detail |
|---|---|
| Canary | Argo Rollouts: 5% → 25% → 100%, with automated analysis on error rate, p95 latency, and (for agent workers) task failure rate |
| Model and prompt changes | Shipped as configuration with version ids. They go through the offline eval gate (doc 13) before canary, then an online A/B by tenant cohort |
| Index generation changes | Blue/green by alias after the eval gate. The old index is kept for 7 days for rollback |
| Database migrations | Expand/contract; migrations run as a pre-sync Argo hook; backward-compatible with N−1 code |
| Temporal workflow changes | Worker Versioning: new deployments take new workflows, and pinned workflows finish on their original build |
| Feature flags | Per tenant and per cohort (an OpenFeature SDK with a flag service such as AWS AppConfig) |
