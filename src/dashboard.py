from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import streamlit as st

import anthropic

try:
    # When running as a package import
    from .ingest import IngestConfig, ingest_logs, default_logs_dir
    from .langfuse_observability import flush_langfuse, trace_claude_messages_create
    from .rag_pipeline import (
        QdrantConfig,
        build_or_update_index,
        retrieve_top_k_chunks,
        format_chunks_for_llm,
    )
    from .main import _cache_key, _load_ingest_cache, _save_ingest_cache
except ImportError:  # pragma: no cover
    # When running from `src/` on PYTHONPATH
    from ingest import IngestConfig, ingest_logs, default_logs_dir
    from langfuse_observability import flush_langfuse, trace_claude_messages_create
    from rag_pipeline import (
        QdrantConfig,
        build_or_update_index,
        retrieve_top_k_chunks,
        format_chunks_for_llm,
    )
    from main import _cache_key, _load_ingest_cache, _save_ingest_cache


HISTORY_DIR = Path(__file__).resolve().parent.parent / "data"
HISTORY_PATH = HISTORY_DIR / "incident_history.jsonl"
FEEDBACK_PATH = HISTORY_DIR / "incident_feedback.jsonl"


@dataclass
class AnalysisResult:
    raw_text: str
    structured: dict[str, Any]


def _get_claude_client() -> anthropic.Anthropic:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY. Put it in `.env` at project root.")
    return anthropic.Anthropic(api_key=api_key)


def _ensure_history_files() -> None:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.touch(exist_ok=True)
    FEEDBACK_PATH.touch(exist_ok=True)


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _read_recent_jsonl(path: Path, *, limit: int = 50) -> list[dict[str, Any]]:
    if not path.exists():
        return []

    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                # Skip corrupt lines rather than breaking the dashboard.
                continue
    return rows[-limit:]


def _parse_claude_json(text: str) -> dict[str, Any]:
    """
    Best-effort parse of a JSON object from Claude output.
    Claude should be instructed to output valid JSON only.
    """
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Fallback: extract the first {...} block.
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def analyze_incident_with_rag(query: str) -> AnalysisResult:
    """
    Full pipeline:
    - ingest logs -> embeddings (cached)
    - build Qdrant in-memory index
    - retrieve top-3 similar chunks
    - send query + retrieved context to Claude
    - return structured result
    """
    if not query.strip():
        raise ValueError("Query/logs cannot be empty.")

    # Ingest & embed logs (cached to disk via the helpers in `main.py`).
    cfg = IngestConfig(logs_dir=default_logs_dir())
    cache_key = _cache_key(cfg)
    ingest_result = _load_ingest_cache(cache_key)
    if ingest_result is None:
        ingest_result = ingest_logs(config=cfg, show_progress=False)
        _save_ingest_cache(cache_key, ingest_result)

    # Qdrant in-memory retrieval.
    qcfg = QdrantConfig()
    qdrant_client = build_or_update_index(ingest_result, qcfg=qcfg)
    retrieved = retrieve_top_k_chunks(
        query,
        ingest_result=ingest_result,
        qcfg=qcfg,
        top_k=3,
        qdrant_client=qdrant_client,
    )
    retrieved_context = format_chunks_for_llm(retrieved)

    # Claude reasoning.
    client = _get_claude_client()
    model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    max_tokens = int(os.getenv("ANTHROPIC_MAX_TOKENS", "1400"))

    prompt = f"""
You are an AI DevOps incident assistant.
Return a JSON object ONLY (no markdown, no backticks) with this schema:
{{
  "root_cause": {{
    "summary": "string",
    "hypothesis": "string"
  }},
  "fix_recommendations": {{
    "immediate": ["string"],
    "short_term": ["string"],
    "long_term": ["string"]
  }},
  "postmortem": {{
    "summary": "string",
    "impact": "string",
    "detection_gaps": ["string"],
    "prevention_actions": ["string"]
  }},
  "evidence": [
    {{
      "source_path": "string",
      "chunk_index": 0,
      "start_line": 0,
      "end_line": 0,
      "relevant_excerpt": "string"
    }}
  ]
}}

NEW LOG QUERY:
{query}

RETRIEVED PAST INCIDENT CONTEXT (MOST SIMILAR CHUNKS):
{retrieved_context if retrieved_context else "[]"}

Rules:
- Base the root-cause hypothesis on the retrieved context when possible.
- If you are unsure, say so in the hypothesis and still recommend safe mitigations.
- evidence.relevant_excerpt should be a short excerpt from the provided chunks.
""".strip()

    message = trace_claude_messages_create(
        lambda: client.messages.create(
            model=model,
            max_tokens=max_tokens,
            temperature=0.2,
            messages=[{"role": "user", "content": prompt}],
        ),
        model=model,
        max_tokens=max_tokens,
        temperature=0.2,
        messages=[{"role": "user", "content": prompt}],
        observation_name="claude-incident-streamlit",
    )

    raw_text = message.content[0].text if message.content else ""
    structured = _parse_claude_json(raw_text)

    flush_langfuse()
    return AnalysisResult(raw_text=raw_text, structured=structured)


def _format_feedback_label(feedback: Optional[str]) -> str:
    if feedback is None:
        return "No feedback"
    if feedback == "up":
        return "Thumbs up"
    if feedback == "down":
        return "Thumbs down"
    return f"Feedback: {feedback}"


def main() -> None:
    st.set_page_config(page_title="Incident Copilot", layout="wide")
    st.title("Incident Copilot (RAG + Claude)")

    _ensure_history_files()

    # Sidebar: controls and history.
    with st.sidebar:
        st.header("Incident History")
        history = _read_recent_jsonl(HISTORY_PATH, limit=30)
        feedback_rows = _read_recent_jsonl(FEEDBACK_PATH, limit=200)
        feedback_by_id: dict[str, str] = {}
        for r in feedback_rows:
            rid = str(r.get("id", ""))
            fb = r.get("feedback")
            if rid and fb in ("up", "down"):
                feedback_by_id[rid] = fb

        incident_options: list[str] = []
        if history:
            for r in reversed(history):
                ts = r.get("timestamp", "")
                short = str(r.get("query", ""))[:40].replace("\n", " ")
                rid = str(r.get("id", ""))
                incident_options.append(f"{rid} | {ts} | {short}...")
        else:
            incident_options.append("No incidents yet")

        selected = st.selectbox("Select an incident", incident_options, index=0)

    # Inputs.
    st.subheader("Input")
    col1, col2 = st.columns(2)
    with col1:
        uploaded = st.file_uploader(
            "Upload log file(s)",
            type=["log", "txt", "out", "err"],
            accept_multiple_files=True,
        )
    with col2:
        pasted_logs = st.text_area("Or paste logs directly", height=220)

    # Decide query source.
    query_text = ""
    if uploaded:
        # Concatenate uploaded logs.
        parts: list[str] = []
        for f in uploaded:
            content = f.read().decode("utf-8", errors="replace")
            parts.append(f"[FILE: {f.name}]\n{content}")
        query_text = "\n\n".join(parts)
    else:
        query_text = pasted_logs

    # Analysis.
    st.subheader("AI Analysis")
    analyze_button = st.button("Analyze incident", type="primary")

    if analyze_button:
        with st.spinner("Ingesting logs, retrieving context, and asking Claude..."):
            rid = uuid.uuid4().hex
            try:
                result = analyze_incident_with_rag(query_text)
            except Exception as e:
                st.error(f"Pipeline failed: {e}")
                return

            # Persist incident.
            _append_jsonl(
                HISTORY_PATH,
                {
                    "id": rid,
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "query": query_text,
                    "analysis": result.structured,
                },
            )

        st.success("Analysis complete.")

        analysis = result.structured
        root = analysis.get("root_cause", {})
        fixes = analysis.get("fix_recommendations", {})
        post = analysis.get("postmortem", {})
        evidence = analysis.get("evidence", [])

        st.markdown("### Root Cause")
        st.write(root.get("summary", ""))
        st.markdown("**Hypothesis**")
        st.write(root.get("hypothesis", ""))

        st.markdown("### Fix Recommendations")
        st.markdown("**Immediate**")
        st.write(fixes.get("immediate", []))
        st.markdown("**Short-term**")
        st.write(fixes.get("short_term", []))
        st.markdown("**Long-term**")
        st.write(fixes.get("long_term", []))

        st.markdown("### Postmortem (Auto-generated)")
        st.write(post.get("summary", ""))
        st.markdown("**Impact**")
        st.write(post.get("impact", ""))
        st.markdown("**Detection / Monitoring gaps**")
        st.write(post.get("detection_gaps", []))
        st.markdown("**Prevention actions**")
        st.write(post.get("prevention_actions", []))

        with st.expander("Retrieved evidence (from past incidents)"):
            st.json(evidence)

        # Feedback buttons.
        st.markdown("### Feedback")
        col_up, col_down = st.columns(2)
        with col_up:
            if st.button("Thumbs up", key=f"{rid}_up"):
                _append_jsonl(FEEDBACK_PATH, {"id": rid, "timestamp": time.time(), "feedback": "up"})
                st.toast("Thanks for the feedback (up).")
        with col_down:
            if st.button("Thumbs down", key=f"{rid}_down"):
                _append_jsonl(
                    FEEDBACK_PATH, {"id": rid, "timestamp": time.time(), "feedback": "down"}
                )
                st.toast("Thanks for the feedback (down).")

    # If a historical incident is selected, show it too.
    with st.expander("View selected incident details", expanded=False):
        if history and selected != "No incidents yet":
            selected_id = selected.split("|", 1)[0].strip()
            rows = [h for h in history if str(h.get("id", "")) == selected_id]
            if rows:
                row = rows[0]
                analysis = row.get("analysis", {})
                fb = feedback_by_id.get(selected_id)
                st.write(f"Incident id: {selected_id}")
                st.write(f"Feedback: {_format_feedback_label(fb)}")
                st.json(
                    {
                        "timestamp": row.get("timestamp"),
                        "query_preview": str(row.get("query", ""))[:300],
                        "analysis": analysis,
                    }
                )
            else:
                st.info("Incident not found in recent history.")
        else:
            st.info("No incident selected yet.")


if __name__ == "__main__":
    main()

