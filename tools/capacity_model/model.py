"""Capacity and cost model for the Agentic Knowledge Platform.

Usage:
    python model.py                 # prints markdown report using assumptions.yaml
    python model.py --corpus 10e6   # override corpus size (scale-ladder stage)

Every output is derived from assumptions.yaml so that, as benchmarks replace assumptions,
the plan updates mechanically. Nothing here is a measured result.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import yaml

HOURS_PER_MONTH = 730
DAYS_PER_MONTH = 30


@dataclass
class Corpus:
    docs: float
    tokens_per_doc: float
    chunks_per_doc: float
    chunks: float
    embed_tokens_per_doc: float


def corpus(a: dict, docs: float) -> Corpus:
    w, c = a["workload"], a["chunking"]
    tokens = w["avg_pages_per_doc"] * w["avg_tokens_per_page"]
    stride = c["child_chunk_tokens"] - c["overlap_tokens"]
    chunks_per_doc = max(1.0, (tokens - c["overlap_tokens"]) / stride)
    return Corpus(
        docs=docs,
        tokens_per_doc=tokens,
        chunks_per_doc=chunks_per_doc,
        chunks=docs * chunks_per_doc,
        embed_tokens_per_doc=chunks_per_doc * c["child_chunk_tokens"],
    )


def search_sizing(a: dict, cp: Corpus, min_nodes: int | None = None) -> dict:
    o, c = a["opensearch"], a["chunking"]
    copies = 1 + o["replicas"]
    text_bytes = cp.chunks * a["chunking"]["child_chunk_tokens"] * o["text_bytes_per_token"]
    non_vector = text_bytes * (1 + o["inverted_index_overhead"]) + cp.chunks * o["metadata_bytes_per_chunk"]
    fp32_vec = cp.chunks * c["embedding_dims"] * 4
    graph = o["hnsw_m"] * 2 * 4  # neighbour ids per vector (layer 0 dominates)

    modes = {
        "fp32 in-memory HNSW": c["embedding_dims"] * 4 + graph,
        "int8 scalar quantized (4x) in-memory": c["embedding_dims"] * 1 + graph,
        "binary quantized + on-disk rescoring": c["embedding_dims"] / 8 + graph,
    }
    knn_ram_per_node = o["node_ram_gb"] * 1e9 * o["knn_memory_fraction_of_node_ram"]
    disk_bytes = (non_vector + fp32_vec) * copies
    nodes_for_disk = disk_bytes / (o["node_usable_disk_tb"] * 1e12)

    rows = []
    for name, bytes_per_vec in modes.items():
        ram = cp.chunks * bytes_per_vec * copies
        nodes = max(o["min_data_nodes"] if min_nodes is None else min_nodes, math.ceil(max(ram / knn_ram_per_node, nodes_for_disk)))
        rows.append((name, ram, nodes))
    chosen = rows[2]
    return {
        "non_vector_tb_per_copy": non_vector / 1e12,
        "fp32_vectors_tb_per_copy": fp32_vec / 1e12,
        "disk_tb_total": disk_bytes / 1e12,
        "modes": rows,
        "data_nodes": chosen[2],
        "knn_ram_tb": chosen[1] / 1e12,
    }


def ingestion(a: dict, cp: Corpus) -> dict:
    w = a["workload"]
    events = w["daily_ingest_events"]
    new_docs = events * (1 - w["update_fraction"])
    changed_updates = events * w["update_fraction"] * (1 - w["noop_update_fraction"])
    processed_docs = new_docs + changed_updates
    # page-level hashing: only changed pages are re-OCR'd / re-embedded on update
    effective_docs = new_docs + changed_updates * w["changed_chunk_fraction_on_update"]
    pages_day = effective_docs * w["avg_pages_per_doc"]
    return {
        "processed_docs_day": processed_docs,
        "peak_docs_s": processed_docs / 86400 * w["peak_to_avg_ingest"],
        "embed_tokens_day": effective_docs * cp.embed_tokens_per_doc,
        "ocr_pages_month": pages_day * w["ocr_fraction"] * DAYS_PER_MONTH,
        "table_pages_month": pages_day * w["table_page_fraction"] * DAYS_PER_MONTH,
        "chunks_written_day": processed_docs * cp.chunks_per_doc,  # a new version rewrites all its chunks (new _ids)
    }


def tiered(units: float, first_price: float, after_price: float, tier: float = 1e6) -> float:
    return min(units, tier) * first_price + max(0.0, units - tier) * after_price


def queries(a: dict) -> dict:
    u, r = a["users"], a["retrieval"]
    peak_rps = u["peak_concurrent_sessions"] / u["seconds_between_requests_per_active_session"]
    avg_rps = peak_rps * u["avg_to_peak_ratio"]
    monthly = avg_rps * 3600 * u["business_hours_per_day"] * u["business_days_per_month"]
    q = u["quick_answer_share"]
    searches_per_req = q * r["queries_per_quick_answer"] + (1 - q) * r["queries_per_research_workflow"]
    return {
        "peak_rps": peak_rps,
        "monthly_requests": monthly,
        "peak_search_qps": peak_rps * searches_per_req,
        "monthly_searches": monthly * searches_per_req,
    }


def llm_cost(a: dict, kind: str) -> float:
    p, t = a["prices"], a["llm"][kind]
    small = t["small_model_in"] * p["claude_haiku_55_in_per_m"] + t["small_model_out"] * p["claude_haiku_55_out_per_m"]
    cached = t["large_model_in"] * t["cached_input_share"]
    fresh = t["large_model_in"] - cached
    large = (
        fresh * p["claude_sonnet_55_in_per_m"]
        + cached * p["claude_sonnet_55_cache_read_per_m"]
        + t["large_model_out"] * p["claude_sonnet_55_out_per_m"]
    )
    return (small + large) / 1e6 * (1 + p["bedrock_regional_premium"])


def report(a: dict, docs: float) -> str:
    p = a["prices"]
    cp = corpus(a, docs)
    s = search_sizing(a, cp)
    ing = ingestion(a, cp)
    q = queries(a)
    out: list[str] = []
    w = out.append

    w(f"## Corpus: {docs:,.0f} documents\n")
    w("| Quantity | Value |\n|---|---|")
    w(f"| Tokens per document (mean) | {cp.tokens_per_doc:,.0f} |")
    w(f"| Child chunks per document | {cp.chunks_per_doc:.1f} |")
    w(f"| Total embedded chunks | {cp.chunks/1e9:,.2f} B |")
    w(f"| Text + inverted index + metadata, per copy | {s['non_vector_tb_per_copy']:.2f} TB |")
    w(f"| fp32 vectors on disk, per copy | {s['fp32_vectors_tb_per_copy']:.2f} TB |")
    w(f"| Total search disk (with replica) | {s['disk_tb_total']:.2f} TB |\n")

    w("### Vector memory by quantization mode (primary + replica)\n")
    w("| Mode | k-NN RAM | r7g.4xlarge data nodes |\n|---|---|---|")
    for name, ram, nodes in s["modes"]:
        w(f"| {name} | {ram/1e12:,.2f} TB | {nodes} |")
    w("")

    # ---- monthly cost ----
    os_nodes = s["data_nodes"] * p["opensearch_r7g_4xlarge_hr"] * HOURS_PER_MONTH
    os_masters = 3 * p["opensearch_master_m7g_large_hr"] * HOURS_PER_MONTH
    os_ebs = s["disk_tb_total"] / 0.75 * 1000 * p["gp3_gb_month"]
    msk = 3 * p["msk_m7g_large_hr"] * HOURS_PER_MONTH + 3 * 1000 * p["msk_storage_gb_month"]
    aurora = 3 * p["aurora_r7g_2xlarge_month"] + 2000 * 0.10
    raw_tb = docs * 0.5e6 / 1e12  # 500 KB mean source file
    s3 = raw_tb * 1000 * p["s3_standard_gb_month"] + raw_tb * 1.5 * 1000 * p["s3_ia_gb_month"]
    embed_titan = ing["embed_tokens_day"] * DAYS_PER_MONTH / 1e6 * p["embed_titan_v2_per_m_tokens"]
    embed_cohere = ing["embed_tokens_day"] * DAYS_PER_MONTH / 1e6 * p["embed_cohere_v4_per_m_tokens"]
    textract_ocr = tiered(ing["ocr_pages_month"], p["textract_detect_first_1m_page"], p["textract_detect_after_1m_page"])
    textract_tables = tiered(ing["table_pages_month"], p["textract_tables_first_1m_page"], p["textract_tables_after_1m_page"])
    docai_pages_s = (ing["ocr_pages_month"] + ing["table_pages_month"]) / (DAYS_PER_MONTH * 86400)
    docai_gpus = max(2, math.ceil(docai_pages_s / 3.0))  # 3 pages/s/L4 assumed for layout+OCR+tables
    self_docai = docai_gpus * p["gpu_g6_xlarge_hr"] * HOURS_PER_MONTH
    rerank_cohere = q["monthly_searches"] / 1000 * p["rerank_cohere_35_per_1k_queries"]
    rerank_gpus = math.ceil(q["peak_search_qps"] / a["compute"]["self_hosted_rerank_queries_per_gpu_s"]) + 2
    rerank_self = rerank_gpus * p["gpu_g6_xlarge_hr"] * HOURS_PER_MONTH
    ingest_vcpu_avg = ing["peak_docs_s"] / a["workload"]["peak_to_avg_ingest"] * a["compute"]["ingestion_cpu_vcpu_per_doc_per_s"]
    compute = (
        a["compute"]["api_vcpu"] + a["compute"]["agent_worker_vcpu"] + ingest_vcpu_avg * 1.5
    ) * HOURS_PER_MONTH * p["general_compute_vcpu_hr"] + 2 * p["eks_cluster_hr"] * HOURS_PER_MONTH
    cost_quick, cost_research = llm_cost(a, "quick"), llm_cost(a, "research")
    share = a["users"]["quick_answer_share"]
    blended = share * cost_quick + (1 - share) * cost_research
    llm_monthly = blended * q["monthly_requests"]

    w("### Ingestion load (base case)\n")
    w("| Quantity | Value |\n|---|---|")
    w(f"| Documents processed / day (after no-op dedup) | {ing['processed_docs_day']:,.0f} |")
    w(f"| Peak documents / second | {ing['peak_docs_s']:.1f} |")
    w(f"| Embedding tokens / day | {ing['embed_tokens_day']/1e9:,.2f} B |")
    w(f"| Chunks written to index / day | {ing['chunks_written_day']/1e6:,.1f} M |")
    w(f"| OCR pages / month | {ing['ocr_pages_month']/1e6:,.1f} M |")
    w(f"| Table pages / month | {ing['table_pages_month']/1e6:,.1f} M |\n")

    w("### Query load\n")
    w("| Quantity | Value |\n|---|---|")
    w(f"| Peak user requests / s | {q['peak_rps']:.1f} |")
    w(f"| User requests / month | {q['monthly_requests']/1e6:,.2f} M |")
    w(f"| Peak search QPS (after multi-query fan-out) | {q['peak_search_qps']:.0f} |")
    w(f"| Searches / month | {q['monthly_searches']/1e6:,.1f} M |\n")

    infra = {
        f"OpenSearch data nodes ({s['data_nodes']} x r7g.4xlarge)": os_nodes,
        "OpenSearch dedicated masters (3)": os_masters,
        "OpenSearch gp3 storage": os_ebs,
        "MSK (3 brokers + storage)": msk,
        "Aurora PostgreSQL (writer + 2 readers)": aurora,
        f"S3 (raw ~{raw_tb:,.0f} TB + derived artefacts)": s3,
        "EKS + general compute (API, ingestion CPU, agent workers)": compute,
        f"Self-hosted doc AI: OCR/layout/tables ({docai_gpus} x L4)": self_docai,
        f"Self-hosted reranker ({rerank_gpus} x L4)": rerank_self,
        "Embeddings (Titan Text v2, incremental)": embed_titan,
    }
    total_infra = sum(infra.values())
    w("### Monthly run-rate (base case, on-demand list prices)\n")
    w("| Line item | USD / month |\n|---|---:|")
    for k, v in infra.items():
        w(f"| {k} | {v:,.0f} |")
    w(f"| **Platform subtotal** | **{total_infra:,.0f}** |")
    w(f"| LLM inference ({q['monthly_requests']/1e6:,.1f} M requests) | {llm_monthly:,.0f} |")
    w(f"| **Total** | **{total_infra + llm_monthly:,.0f}** |\n")

    w("### Rejected alternatives at this scale (monthly)\n")
    w("| Option | USD / month | Chosen instead | USD / month |\n|---|---:|---|---:|")
    w(f"| Textract OCR + tables | {textract_ocr + textract_tables:,.0f} | Self-hosted doc AI | {self_docai:,.0f} |")
    w(f"| Cohere Rerank 3.5 on Bedrock | {rerank_cohere:,.0f} | Self-hosted cross-encoder | {rerank_self:,.0f} |")
    w(f"| Cohere Embed v4 | {embed_cohere:,.0f} | Titan Text v2 (pending eval) | {embed_titan:,.0f} |\n")

    w("### Unit economics\n")
    w("| Unit | USD |\n|---|---:|")
    w(f"| LLM cost per quick answer | {cost_quick:.4f} |")
    w(f"| LLM cost per research workflow | {cost_research:.4f} |")
    w(f"| Blended LLM cost per request | {blended:.4f} |")
    w(f"| Platform cost per request (infra / requests) | {total_infra / q['monthly_requests']:.4f} |")
    per_doc = (embed_titan + self_docai + compute * 0.3 + msk) / (ing["processed_docs_day"] * DAYS_PER_MONTH)
    w(f"| Incremental ingestion cost per processed document | {per_doc:.5f} |\n")

    backfill_embed = docs * cp.embed_tokens_per_doc / 1e6 * p["embed_titan_v2_per_m_tokens"]
    backfill_pages = docs * a["workload"]["avg_pages_per_doc"]
    backfill_textract = tiered(backfill_pages * a["workload"]["ocr_fraction"], p["textract_detect_first_1m_page"], p["textract_detect_after_1m_page"])
    w("### One-time backfill\n")
    w("| Item | Value |\n|---|---|")
    w(f"| Embedding tokens | {docs * cp.embed_tokens_per_doc / 1e9:,.0f} B |")
    w(f"| Embedding cost (Titan v2, batch where available) | ${backfill_embed:,.0f} |")
    w(f"| OCR pages | {backfill_pages * a['workload']['ocr_fraction'] / 1e6:,.0f} M |")
    w(f"| Textract DetectText equivalent | ${backfill_textract:,.0f} |")
    w(f"| Wall-clock at 300 docs/s sustained | {docs / 300 / 86400:,.1f} days |\n")
    return "\n".join(out)


def ladder(a: dict) -> str:
    rows = ["| Stage | Chunks | Search disk (TB) | k-NN RAM (TB) | Data nodes |", "|---|---:|---:|---:|---:|"]
    for docs in (1e5, 1e6, 1e7, 1e8):
        cp = corpus(a, docs)
        s = search_sizing(a, cp, min_nodes=3)
        rows.append(f"| {docs:,.0f} | {cp.chunks/1e6:,.1f} M | {s['disk_tb_total']:.2f} | {s['knn_ram_tb']:.3f} | {s['data_nodes']} |")
    return "\n".join(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--assumptions", default=str(Path(__file__).with_name("assumptions.yaml")))
    ap.add_argument("--corpus", type=float, default=None)
    args = ap.parse_args()
    assumptions = yaml.safe_load(Path(args.assumptions).read_text())
    docs = args.corpus or assumptions["workload"]["corpus_docs"]
    print(report(assumptions, docs))
    print("## Scale ladder (search tier only)\n")
    print(ladder(assumptions))
