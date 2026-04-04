"""
End-to-end incident analysis demo:
1) Ingest logs -> embeddings
2) Upsert embeddings into Qdrant
3) Retrieve top-3 similar past incidents for a new query
4) Ask Claude for root-cause + fix using retrieved context
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

import anthropic
import numpy as np

try:
    # When running as a module (package import)
    from .ingest import IngestConfig, IngestResult, LogChunk, default_logs_dir, discover_log_files, ingest_logs
    from .langfuse_observability import flush_langfuse, trace_claude_messages_create
    from .rag_pipeline import (
        QdrantConfig,
        build_or_update_index,
        format_chunks_for_llm,
        retrieve_top_k_chunks,
    )
except ImportError:  # pragma: no cover
    # When running as a script from `src/` on PYTHONPATH.
    from ingest import IngestConfig, IngestResult, LogChunk, default_logs_dir, discover_log_files, ingest_logs
    from langfuse_observability import flush_langfuse, trace_claude_messages_create
    from rag_pipeline import (
        QdrantConfig,
        build_or_update_index,
        format_chunks_for_llm,
        retrieve_top_k_chunks,
    )


def _get_claude_client() -> anthropic.Anthropic:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY in environment/.env")
    return anthropic.Anthropic(api_key=api_key)


def _fingerprint_logs(cfg: IngestConfig) -> dict[str, Any]:
    """
    Compute a lightweight fingerprint of log inputs for cache invalidation.
    Uses file paths, sizes, and mtimes (ns).
    """
    paths = discover_log_files(cfg)
    out: list[dict[str, Any]] = []
    for p in sorted(paths):
        st = p.stat()
        out.append({"path": str(p), "mtime_ns": st.st_mtime_ns, "size": st.st_size})
    return {"files": out}


def _cache_key(cfg: IngestConfig) -> str:
    payload = {
        "embedding_model_name": cfg.embedding_model_name,
        "chunk_max_chars": cfg.chunk_max_chars,
        "chunk_overlap_lines": cfg.chunk_overlap_lines,
        "embed_batch_size": cfg.embed_batch_size,
        "encoding": cfg.encoding,
        "normalize_unicode": cfg.normalize_unicode,
        "allow_extensionless_files": cfg.allow_extensionless_files,
        "long_line_overlap_chars": cfg.long_line_overlap_chars,
        "logs_fingerprint": _fingerprint_logs(cfg),
    }
    blob = repr(payload).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _cache_dir() -> Path:
    # Project root is parent of `src/`.
    return (Path(__file__).resolve().parent.parent / "data" / "ingest_cache").resolve()


def _load_ingest_cache(key: str) -> IngestResult | None:
    base = _cache_dir()
    emb_path = base / f"embeddings_{key}.npz"
    chunks_path = base / f"chunks_{key}.json"
    if not emb_path.exists() or not chunks_path.exists():
        return None

    embeddings = np.load(emb_path)["embeddings"]
    if embeddings.dtype != np.float32:
        embeddings = embeddings.astype(np.float32)

    import json

    with chunks_path.open("r", encoding="utf-8") as f:
        raw_chunks = json.load(f)

    chunks = [LogChunk(**c) for c in raw_chunks]
    embedding_dim = int(embeddings.shape[1]) if embeddings.ndim == 2 and embeddings.shape[1] else 0
    # The cached model name is stored in chunks payload (ingest_model isn't available here),
    # so we set it to a placeholder; it is only used by rag_pipeline for payload metadata.
    model_name = os.getenv("EMBEDDING_MODEL", "cached")
    return IngestResult(chunks=chunks, embeddings=embeddings, model_name=model_name, embedding_dim=embedding_dim)


def _save_ingest_cache(key: str, ingest_result: IngestResult) -> None:
    base = _cache_dir()
    base.mkdir(parents=True, exist_ok=True)

    import json

    emb_path = base / f"embeddings_{key}.npz"
    chunks_path = base / f"chunks_{key}.json"

    np.savez_compressed(emb_path, embeddings=ingest_result.embeddings)
    raw_chunks = [
        {
            "text": c.text,
            "source_path": c.source_path,
            "chunk_index": c.chunk_index,
            "start_line": c.start_line,
            "end_line": c.end_line,
            "byte_length": c.byte_length,
        }
        for c in ingest_result.chunks
    ]
    with chunks_path.open("w", encoding="utf-8") as f:
        json.dump(raw_chunks, f, ensure_ascii=False)


def main() -> None:
    load_dotenv()

    # 2) Build / update Qdrant index (strict local mode: no Docker auto-start)
    qcfg = QdrantConfig()

    # 1) Ingest + embed logs (cached to avoid recomputing embeddings on every run)
    cfg = IngestConfig(logs_dir=default_logs_dir())
    key = _cache_key(cfg)
    ingest_result = _load_ingest_cache(key)
    if ingest_result is None:
        ingest_result = ingest_logs(config=cfg, show_progress=True)
        _save_ingest_cache(key, ingest_result)
    else:
        # Ensure metadata reflects the configured embedding model.
        ingest_result.model_name = cfg.embedding_model_name
        print(f"[cache] Loaded ingest artifacts: {len(ingest_result.chunks)} chunks")

    # 2) Build / update Qdrant index fully in-memory.
    qdrant_client = build_or_update_index(ingest_result, qcfg=qcfg)

    # 3) New log query
    query = "[ERROR] payment-service: Connection refused at db-host:5432"

    # 4) Retrieve top-3 similar past incidents
    retrieved = retrieve_top_k_chunks(
        query,
        ingest_result=ingest_result,
        qcfg=qcfg,
        top_k=3,
        qdrant_client=qdrant_client,
    )

    # 5) Format retrieved chunks for LLM context
    retrieved_context = format_chunks_for_llm(retrieved)

    # 6) Ask Claude with new log + retrieved context
    client = _get_claude_client()
    model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")

    prompt = (
        "You are an AI DevOps incident assistant.\n"
        "Analyze the NEW incident log below using the retrieved historical context. "
        "Give a crisp and actionable incident write-up.\n\n"
        "NEW LOG QUERY:\n"
        f"{query}\n\n"
        "RETRIEVED PAST INCIDENT CONTEXT (MOST SIMILAR CHUNKS):\n"
        f"{retrieved_context if retrieved_context else '[No retrieved context]'}\n\n"
        "Return:\n"
        "1) Root Cause (hypothesis supported by the retrieved context)\n"
        "2) Recommended Fixes (immediate + short-term + long-term)\n"
        "3) Postmortem Summary (what happened, impact, detection/monitoring gaps, prevention actions)\n"
    )

    message = trace_claude_messages_create(
        lambda: client.messages.create(
            model=model,
            max_tokens=int(os.getenv("ANTHROPIC_MAX_TOKENS", "1024")),
            messages=[
                {
                    "role": "user",
                    "content": prompt,
                }
            ],
        ),
        model=model,
        max_tokens=int(os.getenv("ANTHROPIC_MAX_TOKENS", "1024")),
        temperature=1.0,
        messages=[{"role": "user", "content": prompt}],
        observation_name="claude-incident-cli",
    )

    flush_langfuse()

    # 7) Print the full analysis
    print("=== AI ANALYSIS ===")
    if not message.content:
        print("(Claude returned an empty response)")
        return
    # Claude SDK returns a list of content blocks; extract the first text block.
    print(message.content[0].text)


if __name__ == "__main__":
    main()
