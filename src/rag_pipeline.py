"""
RAG pipeline backed by a local Qdrant vector database.

Responsibilities:
1. Build an in-memory Qdrant index from ``src/ingest.py`` embeddings.
2. Upsert embeddings produced by ``src/ingest.py`` into a Qdrant collection with rich payload metadata.
3. Embed new user queries and retrieve the top-K most similar past incident chunks.
4. Return retrieved chunks in a format that can be used as LLM context.
"""

from __future__ import annotations

import logging
import os
import uuid
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

import numpy as np

# `src/` is not necessarily a Python package (no `src/__init__.py`), so we support both:
# - package import: `from src.rag_pipeline import ...`
# - script-style import when `src/` is on `PYTHONPATH`: `from rag_pipeline import ...`
try:
    from .ingest import IngestConfig, IngestResult, LogChunk, embed_texts, load_embedding_model  # type: ignore
except ImportError:  # pragma: no cover
    from ingest import IngestConfig, IngestResult, LogChunk, embed_texts, load_embedding_model

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QdrantConfig:
    """
    Configuration for Qdrant indexing.

    By default Qdrant uses **local on-disk** storage under ``data/qdrant_storage`` (set
    ``QDRANT_LOCAL_PATH`` / ``QDRANT_IN_MEMORY``). No HTTP server or Docker required.
    `host/port` are legacy fields for optional remote setups.
    """

    host: str = os.getenv("QDRANT_HOST", "localhost")
    port: int = int(os.getenv("QDRANT_PORT", "6333"))
    collection_name: str = os.getenv("QDRANT_COLLECTION", "incident_logs")

    # If the server isn't reachable, we try to start it locally.
    # Docker is optional; code will only attempt it when ``docker`` is available.
    docker_image: str = os.getenv("QDRANT_DOCKER_IMAGE", "qdrant/qdrant:latest")
    docker_container_name: str = os.getenv("QDRANT_DOCKER_CONTAINER", "incident-copilot-qdrant")
    qdrant_storage_dir: str = os.getenv("QDRANT_STORAGE_DIR", "data/qdrant")
    qdrant_binary_path: str = os.getenv("QDRANT_BINARY_PATH", "")
    qdrant_start_args: str = os.getenv("QDRANT_START_ARGS", "")
    allow_docker_start: bool = os.getenv("QDRANT_ALLOW_DOCKER_START", "true").lower() in (
        "1",
        "true",
        "yes",
    )

    # Timeouts / retries while waiting for Qdrant to become reachable.
    start_timeout_s: int = int(os.getenv("QDRANT_START_TIMEOUT_S", "60"))
    start_poll_interval_s: float = float(os.getenv("QDRANT_START_POLL_INTERVAL_S", "0.5"))

    # Upsert behavior
    recreate_collection: bool = os.getenv("QDRANT_RECREATE_COLLECTION", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    upsert_batch_size: int = int(os.getenv("QDRANT_UPSERT_BATCH_SIZE", "64"))

    # Search behavior
    default_top_k: int = int(os.getenv("RAG_DEFAULT_TOP_K", "3"))

    # Persistence: local on-disk Qdrant (default) so embeddings survive across processes.
    # Set QDRANT_IN_MEMORY=true to use ``:memory:`` only (no cross-run RAG corpus).
    in_memory_only: bool = field(
        default_factory=lambda: os.getenv("QDRANT_IN_MEMORY", "").lower() in ("1", "true", "yes")
    )
    local_storage_path: str = field(
        default_factory=lambda: (os.getenv("QDRANT_LOCAL_PATH", "data/qdrant_storage") or "data/qdrant_storage").strip()
    )

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def storage_path(self) -> Path:
        # Relative path is relative to the project root (parent of ``src``).
        p = Path(self.qdrant_storage_dir)
        if p.is_absolute():
            return p
        return (Path(__file__).resolve().parent.parent / p).resolve()


class QdrantConnectionError(RuntimeError):
    """Raised when Qdrant cannot be reached / started."""


def _port_open(host: str, port: int, timeout_s: float = 1.0) -> bool:
    """Best-effort check: can we establish a TCP connection to the host/port?"""
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def _which(exe: str) -> str | None:
    """Tiny wrapper to avoid importing shutil just for one call."""
    from shutil import which

    return which(exe)


def _run_checked(cmd: list[str], *, cwd: str | None = None, timeout_s: int = 120) -> None:
    """
    Run a subprocess and raise a helpful error if it fails.

    We use a list-form command to avoid shell escaping issues on Windows.
    """

    try:
        subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout_s)
    except subprocess.CalledProcessError as e:
        out = (e.stdout or b"").decode("utf-8", errors="replace")
        raise RuntimeError(f"Command failed: {cmd}\n{out}") from e


def ensure_local_qdrant(qcfg: QdrantConfig) -> None:
    """
    Deprecated: this project now uses Qdrant's in-memory mode.

    Kept only for backward compatibility with older code paths.
    """

    raise RuntimeError(
        "ensure_local_qdrant() is no longer used. The pipeline runs Qdrant in in-memory mode "
        "(`QdrantClient(\":memory:\")`) and requires a shared client instance across upsert + search."
    )


def create_qdrant_client(qcfg: QdrantConfig | None = None) -> Any:
    """
    Return a Qdrant client: persistent local directory by default, or ``:memory:`` if configured.

    Local path is resolved under the project root when relative (sibling of ``src/``).
    """
    try:
        from qdrant_client import QdrantClient
    except ImportError as e:
        raise RuntimeError(
            "qdrant-client is required. Install with: pip install qdrant-client"
        ) from e

    qcfg = qcfg or QdrantConfig()
    if qcfg.in_memory_only:
        logger.debug("Qdrant client: in-memory mode")
        return QdrantClient(":memory:")

    p = Path(qcfg.local_storage_path)
    if not p.is_absolute():
        p = (Path(__file__).resolve().parent.parent / p).resolve()
    p.mkdir(parents=True, exist_ok=True)
    logger.info("Qdrant client: local persistence at %s", p)
    return QdrantClient(path=str(p))


def _batched(items: Sequence[Any], batch_size: int) -> Iterator[Sequence[Any]]:
    """Yield lists of size up to batch_size (simple and reliable)."""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    for i in range(0, len(items), batch_size):
        yield items[i : i + batch_size]


def upsert_ingest_result_to_qdrant(
    ingest_result: IngestResult,
    qcfg: QdrantConfig,
    *,
    qdrant_client: Any | None = None,
    vector_distance: str = "cosine",
) -> Any:
    """
    Create (or reuse) a Qdrant collection and upsert all embeddings + chunk payloads.

    Payload includes:
    - `text`: chunk text (so retrieval can return chunks directly)
    - `source_path`, `chunk_index`, `start_line`, `end_line`, `byte_length`
    - `ingest_model`: embedding model id used for these embeddings
    """

    try:
        from qdrant_client import QdrantClient
        from qdrant_client.http import models
    except ImportError as e:
        raise RuntimeError(
            "qdrant-client is required for rag_pipeline.py. Install with: pip install qdrant-client"
        ) from e

    # Use the same client instance for upsert + search in one request; for a new process,
    # ``create_qdrant_client`` reopens the same on-disk store (default) or ``:memory:``.
    client = qdrant_client or create_qdrant_client(qcfg)
    dim = int(ingest_result.embedding_dim)
    if dim <= 0:
        raise ValueError("IngestResult.embedding_dim must be positive")

    distance_enum = models.Distance.COSINE
    if vector_distance.lower() == "dot":
        distance_enum = models.Distance.DOT

    if qcfg.recreate_collection:
        logger.info("Recreating Qdrant collection %s", qcfg.collection_name)
        client.recreate_collection(
            collection_name=qcfg.collection_name,
            vectors_config=models.VectorParams(size=dim, distance=distance_enum),
        )
    else:
        # Create if missing, keep otherwise.
        collections = client.get_collections().collections
        existing_names = {c.name for c in collections}
        if qcfg.collection_name not in existing_names:
            logger.info("Creating Qdrant collection %s", qcfg.collection_name)
            client.create_collection(
                collection_name=qcfg.collection_name,
                vectors_config=models.VectorParams(size=dim, distance=distance_enum),
            )

    # Upsert points in batches.
    # Qdrant uses `PointStruct` ids (int or str); we use stable ids from source + chunk_index.
    points_total = len(ingest_result.chunks)
    logger.info("Upserting %d chunks into %s", points_total, qcfg.collection_name)

    # Basic sanity: embeddings align row-wise with chunks.
    if ingest_result.embeddings.shape[0] != points_total:
        raise ValueError(
            "Embedding rows do not match number of chunks: "
            f"{ingest_result.embeddings.shape[0]} vs {points_total}"
        )

    payload_model_id = ingest_result.model_name

    def build_payload(chunk: LogChunk) -> dict[str, Any]:
        return {
            "text": chunk.text,
            "source_path": chunk.source_path,
            "chunk_index": chunk.chunk_index,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
            "byte_length": chunk.byte_length,
            "ingest_model": payload_model_id,
        }

    try:
        models.PointStruct  # type: ignore[attr-defined]
    except AttributeError:
        # Defensive: in case qdrant-client API differs.
        raise RuntimeError("Unexpected qdrant-client API; PointStruct not found.")

    from qdrant_client.http import models as http_models

    points: list[Any] = []
    for idx, (chunk, vector_row) in enumerate(zip(ingest_result.chunks, ingest_result.embeddings)):
        # Convert to Python floats; Qdrant expects JSON-serializable vectors.
        vector_list = np.asarray(vector_row, dtype=np.float32).tolist()
        # In local/in-memory mode, Qdrant requires UUID point ids.
        # Use deterministic UUIDv5 so repeated ingests address the same chunk points.
        stable_name = f"{chunk.source_path}:{chunk.chunk_index}"
        stable_id = str(uuid.uuid5(uuid.NAMESPACE_URL, stable_name))
        points.append(
            http_models.PointStruct(id=stable_id, vector=vector_list, payload=build_payload(chunk))
        )

        if len(points) >= qcfg.upsert_batch_size:
            client.upsert(collection_name=qcfg.collection_name, points=points)
            points.clear()

    if points:
        client.upsert(collection_name=qcfg.collection_name, points=points)

    logger.info("Upsert complete for collection %s", qcfg.collection_name)
    return client


def _chunks_from_search_hits(hits: Iterable[Any]) -> list[tuple[LogChunk, float]]:
    """
    Convert Qdrant search hits to ``LogChunk`` + similarity score.
    """

    out: list[tuple[LogChunk, float]] = []
    for h in hits:
        payload = getattr(h, "payload", None) or {}
        # Guard against missing payload if user changed ingestion logic.
        text = payload.get("text")
        if not isinstance(text, str) or not text:
            continue

        chunk = LogChunk(
            text=text,
            source_path=str(payload.get("source_path", "")),
            chunk_index=int(payload.get("chunk_index", 0)),
            start_line=int(payload.get("start_line", 0)),
            end_line=int(payload.get("end_line", 0)),
            byte_length=int(payload.get("byte_length", len(text.encode("utf-8")))),
        )
        score = float(getattr(h, "score", 0.0))
        out.append((chunk, score))
    return out


def retrieve_top_k_chunks(
    query: str,
    ingest_result: IngestResult,
    qcfg: QdrantConfig,
    *,
    top_k: int | None = None,
    qdrant_client: Any | None = None,
) -> list[tuple[LogChunk, float]]:
    """
    Embed ``query`` using the same model used for ``ingest_result``,
    then retrieve top-K most similar log chunks from Qdrant.
    """

    top_k = int(top_k or qcfg.default_top_k)
    if top_k <= 0:
        return []
    if not query.strip():
        return []

    if qdrant_client is None:
        raise RuntimeError(
            "retrieve_top_k_chunks() requires the Qdrant client returned by build_or_update_index(). "
            "Pass it as qdrant_client=... so upsert and search use the same store."
        )
    client = qdrant_client

    # Use the same embedding model used during ingestion.
    model = load_embedding_model(ingest_result.model_name)
    query_embedding = embed_texts(
        model,
        [query],
        batch_size=1,
        show_progress=False,
    )
    # query_embedding shape: (1, dim)
    query_vector = np.asarray(query_embedding[0], dtype=np.float32).tolist()

    # In Qdrant in-memory/local mode (and depending on qdrant-client version), `search()` may
    # not be available; `query_points()` provides the same functionality.
    query_response = client.query_points(
        collection_name=qcfg.collection_name,
        query=query_vector,
        limit=top_k,
        with_payload=True,
    )

    ranked = _chunks_from_search_hits(getattr(query_response, "points", []))
    # Qdrant already returns in similarity order, but keep deterministic anyway.
    ranked.sort(key=lambda x: x[1], reverse=True)
    return ranked


def format_chunks_for_llm(
    chunks_with_scores: Sequence[tuple[LogChunk, float]],
    *,
    max_total_chars: int = 6000,
) -> str:
    """
    Format retrieved chunks into a single context string for an LLM.

    The formatting is stable and includes source + line ranges for traceability.
    """

    if max_total_chars <= 0:
        raise ValueError("max_total_chars must be positive")

    parts: list[str] = []
    total = 0
    for i, (chunk, score) in enumerate(chunks_with_scores, start=1):
        header = f"[MATCH {i} | score={score:.4f} | {chunk.source_path} lines {chunk.start_line}-{chunk.end_line}]\n"
        body = chunk.text.strip()

        # Respect max length while keeping the most important matches earlier.
        candidate = header + body + "\n\n"
        if total + len(candidate) > max_total_chars and parts:
            break

        parts.append(candidate)
        total += len(candidate)

    return "".join(parts).strip()


def build_or_update_index(
    ingest_result: IngestResult,
    *,
    qcfg: QdrantConfig | None = None,
) -> Any:
    """
    Convenience wrapper to upsert embeddings into Qdrant.
    """

    qcfg = qcfg or QdrantConfig()
    return upsert_ingest_result_to_qdrant(
        ingest_result=ingest_result,
        qcfg=qcfg,
        qdrant_client=None,
    )

