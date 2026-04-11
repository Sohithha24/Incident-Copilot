"""
Shared analysis entrypoint for HTTP APIs (FastAPI) and tools.

Runs the same flow as the Streamlit dashboard: ingest (cached) -> in-memory Qdrant ->
retrieve similar chunks -> Claude structured JSON. Returns a dict suitable for JSON responses.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

import anthropic
from dotenv import load_dotenv

from ingest import IngestConfig, ingest_logs, default_logs_dir
from langfuse_observability import flush_langfuse
from main import _cache_key, _load_ingest_cache, _save_ingest_cache
from incident_crew import run_incident_crew
from rag_pipeline import (
    QdrantConfig,
    build_or_update_index,
    format_chunks_for_llm,
    retrieve_top_k_chunks,
)

# History aligned with Streamlit dashboard
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
HISTORY_PATH = DATA_DIR / "incident_history.jsonl"
FEEDBACK_PATH = DATA_DIR / "incident_feedback.jsonl"


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.touch(exist_ok=True)
    FEEDBACK_PATH.touch(exist_ok=True)


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _get_claude_client() -> anthropic.Anthropic:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY")
    return anthropic.Anthropic(api_key=api_key)


def analyze_log(log_text: str, *, persist: bool = True) -> dict[str, Any]:
    """
    Run full RAG + Claude pipeline. Returns API-shaped dict.

    Keys: incident_id, triage, root_cause, fix_steps, postmortem, rag_matches, evidence
    """
    load_dotenv()
    started = time.perf_counter()
    log_text = (log_text or "").strip()
    if not log_text:
        raise ValueError("log_text cannot be empty")

    lines = log_text.split("\n")
    if len(lines) > 100:
        log_text = "\n".join(lines[:100])

    cfg = IngestConfig(logs_dir=default_logs_dir())
    cache_key = _cache_key(cfg)
    ingest_result = _load_ingest_cache(cache_key)
    if ingest_result is None:
        ingest_result = ingest_logs(config=cfg, show_progress=False)
        _save_ingest_cache(cache_key, ingest_result)
    else:
        ingest_result.model_name = cfg.embedding_model_name

    qcfg = QdrantConfig()
    qdrant_client = build_or_update_index(ingest_result, qcfg=qcfg)
    retrieved = retrieve_top_k_chunks(
        log_text,
        ingest_result=ingest_result,
        qcfg=qcfg,
        top_k=3,
        qdrant_client=qdrant_client,
    )
    retrieved_context = format_chunks_for_llm(retrieved)

    rag_matches: list[dict[str, Any]] = []
    for chunk, score in retrieved:
        rag_matches.append(
            {
                "source_path": chunk.source_path,
                "score": round(float(score), 6),
                "text_preview": chunk.text[:800],
                "chunk_index": chunk.chunk_index,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
            }
        )

    client = _get_claude_client()
    model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    max_tokens = int(os.getenv("ANTHROPIC_MAX_TOKENS", "1400"))

    structured = run_incident_crew(
        log_text,
        retrieved_context,
        client=client,
        model=model,
        max_tokens=max_tokens,
        temperature=0.2,
    )

    incident_id = uuid.uuid4().hex
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    triage = structured.get("triage", {})
    root_cause = structured.get("root_cause", {})
    fix_steps = structured.get("fix_steps", {})
    postmortem = structured.get("postmortem", {})
    usage = structured.get("llm_usage", {}) if isinstance(structured, dict) else {}
    in_tokens = int(usage.get("input_tokens", 0) or 0)
    out_tokens = int(usage.get("output_tokens", 0) or 0)
    total_tokens = int(usage.get("total_tokens", in_tokens + out_tokens) or (in_tokens + out_tokens))
    if total_tokens <= 0:
        total_tokens = max(1, int((len(log_text) + len(retrieved_context) + len(json.dumps(structured))) / 4))
        in_tokens = max(1, total_tokens // 2)
        out_tokens = max(1, total_tokens - in_tokens)
    estimated = bool(usage.get("estimated", True))
    input_cost_per_million = float(os.getenv("ANTHROPIC_INPUT_COST_PER_MILLION", "3.0"))
    output_cost_per_million = float(os.getenv("ANTHROPIC_OUTPUT_COST_PER_MILLION", "15.0"))
    estimated_cost_usd = round(
        (in_tokens / 1_000_000) * input_cost_per_million
        + (out_tokens / 1_000_000) * output_cost_per_million,
        6,
    )
    analysis_time_s = round(time.perf_counter() - started, 2)
    model_used = str(usage.get("model") or model)

    result = {
        "incident_id": incident_id,
        "timestamp": timestamp,
        "triage": triage,
        "root_cause": root_cause,
        "fix_steps": fix_steps,
        "postmortem": postmortem,
        "rag_matches": rag_matches,
        "evidence": structured.get("evidence", []),
        "usage": {
            "model": model_used,
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "total_tokens": total_tokens,
            "estimated_cost_usd": estimated_cost_usd,
            "estimated": estimated,
        },
        "analysis_time_s": analysis_time_s,
    }

    if persist:
        _ensure_data_dir()
        _append_jsonl(
            HISTORY_PATH,
            {
                "id": incident_id,
                "timestamp": timestamp,
                "query": log_text[:20000],
                "analysis": {
                    "triage": triage,
                    "root_cause": root_cause,
                    "fix_steps": fix_steps,
                    "postmortem": postmortem,
                    "rag_matches": rag_matches,
                    "evidence": structured.get("evidence", []),
                    "usage": result["usage"],
                    "analysis_time_s": analysis_time_s,
                },
            },
        )

    flush_langfuse()
    return result
