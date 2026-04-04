"""
Log ingestion: load production logs from ``data/logs``, clean and chunk them, and embed with
sentence-transformers.

Discovery uses ``IngestConfig.log_file_globs`` (default: ``**/*.log``, ``**/*.txt``, ``**/*.out``,
``**/*.err``) under ``data/logs/``, so every new log file in that tree is included automatically.

Optional ``sync_to_qdrant=True`` (or ``INGEST_SYNC_TO_QDRANT`` when running ``python ingest.py``)
upserts all chunk embeddings into Qdrant via ``rag_pipeline`` (default: on-disk
``data/qdrant_storage``; see ``QDRANT_IN_MEMORY`` / ``QDRANT_LOCAL_PATH``).
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Sequence

import numpy as np

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# Environment defaults (no API keys required for ingest).
# Optionally load ``.env`` from project root if python-dotenv is installed.
# -----------------------------------------------------------------------------

try:
    from dotenv import load_dotenv

    _env_path = Path(__file__).resolve().parent.parent / ".env"
    if _env_path.is_file():
        load_dotenv(_env_path)
except ImportError:
    pass

_DEFAULT_MODEL = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/all-MiniLM-L6-v2",
)
_DEFAULT_LOGS_SUBPATH = os.getenv("INGEST_LOGS_SUBPATH", "data/logs")
_DEFAULT_CHUNK_CHARS = int(os.getenv("INGEST_CHUNK_MAX_CHARS", "2500"))
_DEFAULT_OVERLAP_LINES = int(os.getenv("INGEST_CHUNK_OVERLAP_LINES", "3"))
_DEFAULT_BATCH_SIZE = int(os.getenv("INGEST_EMBED_BATCH_SIZE", "32"))
# When a single log line exceeds chunk_max_chars (e.g. JSON blob), split it with this stride.
_DEFAULT_LONG_LINE_OVERLAP = int(os.getenv("INGEST_LONG_LINE_OVERLAP_CHARS", "200"))
_DEFAULT_SYNC_QDRANT = os.getenv("INGEST_SYNC_TO_QDRANT", "true").lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class IngestConfig:
    """Tunable parameters for discovery, preprocessing, chunking, and embedding."""

    logs_dir: Path
    embedding_model_name: str = _DEFAULT_MODEL
    chunk_max_chars: int = _DEFAULT_CHUNK_CHARS
    chunk_overlap_lines: int = _DEFAULT_OVERLAP_LINES
    embed_batch_size: int = _DEFAULT_BATCH_SIZE
    encoding: str = "utf-8"
    log_file_globs: tuple[str, ...] = ("**/*.log", "**/*.txt", "**/*.out", "**/*.err")
    allow_extensionless_files: bool = field(
        default_factory=lambda: os.getenv("INGEST_ALLOW_NO_EXT", "").lower() in ("1", "true", "yes")
    )
    normalize_unicode: bool = True
    long_line_overlap_chars: int = _DEFAULT_LONG_LINE_OVERLAP


@dataclass
class LogChunk:
    """One searchable slice of a log file with stable metadata for citations."""

    text: str
    source_path: str
    chunk_index: int
    start_line: int
    end_line: int
    byte_length: int


@dataclass
class IngestResult:
    """Output of a full ingest pass: chunks aligned row-wise with ``embeddings``."""

    chunks: list[LogChunk]
    embeddings: np.ndarray
    model_name: str
    embedding_dim: int


class IngestError(Exception):
    """Raised when ingest cannot complete (e.g. no logs, model failure)."""


def project_root_from_src() -> Path:
    """
    Resolve the incident-copilot project root as the parent of this ``src`` directory.

    Assumes this file lives at ``<root>/src/ingest.py``. Override with ``INGEST_PROJECT_ROOT``
    if your layout differs.
    """
    env_root = os.getenv("INGEST_PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parent.parent


def default_logs_dir() -> Path:
    """``<project_root>/data/logs`` (or ``INGEST_LOGS_SUBPATH`` relative to project root)."""
    sub = Path(_DEFAULT_LOGS_SUBPATH)
    if sub.is_absolute():
        return sub.resolve()
    return (project_root_from_src() / sub).resolve()


def display_source_path(path: Path, logs_dir: Path) -> str:
    """
    Return a stable, portable id for ``path`` (relative to ``logs_dir`` when possible).

    Uses POSIX separators so metadata is consistent across Windows and Linux.
    """
    try:
        return path.resolve().relative_to(logs_dir.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def discover_log_files(config: IngestConfig) -> list[Path]:
    """
    Collect candidate log files under ``config.logs_dir``.

    Matches common extensions via glob; optionally includes extensionless regular files when
    ``INGEST_ALLOW_NO_EXT`` is enabled (useful for rotated logs without suffixes).
    """
    root = config.logs_dir.resolve()
    if not root.is_dir():
        raise IngestError(f"Logs directory does not exist or is not a directory: {root}")

    seen: set[Path] = set()
    paths: list[Path] = []

    for pattern in config.log_file_globs:
        for p in sorted(root.glob(pattern)):
            if p.is_file() and not p.name.startswith("."):
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    paths.append(rp)

    if config.allow_extensionless_files:
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.name.startswith("."):
                continue
            if p.suffix:
                continue
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                paths.append(rp)

    return paths


_ANSI_ESCAPE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def preprocess_log_text(raw: str, *, normalize_unicode: bool = True) -> str:
    """
    Normalize raw log text for embedding and retrieval.

    Steps:
    - Strip UTF-8 BOM if present
    - Normalize newlines to ``\\n``
    - Remove ANSI color / terminal control sequences
    - Collapse runs of blank lines (keeps paragraph structure, reduces noise)
    - Optional Unicode NFKC normalization for consistent tokenization
    """
    text = raw.lstrip("\ufeff")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ANSI_ESCAPE.sub("", text)

    if normalize_unicode:
        text = unicodedata.normalize("NFKC", text)

    lines = text.split("\n")
    cleaned: list[str] = []
    prev_blank = False
    for line in lines:
        stripped = line.rstrip()
        is_blank = stripped == ""
        if is_blank:
            if prev_blank:
                continue
            prev_blank = True
            cleaned.append("")
        else:
            prev_blank = False
            cleaned.append(stripped)

    return "\n".join(cleaned).strip()


def read_log_file(path: Path, *, encoding: str = "utf-8") -> str:
    """Read a single file; undecodable bytes are replaced so ingest never aborts on mixed encodings."""
    return path.read_text(encoding=encoding, errors="replace")


def split_oversized_lines(
    lines: Sequence[str],
    max_chars: int,
    overlap_chars: int,
) -> list[str]:
    """
    Ensure no logical line exceeds ``max_chars`` (e.g. single-line JSON or stack dumps).

    Long lines are split into overlapping windows so adjacent chunks still share context.
    ``overlap_chars`` is clamped so each step advances the window.
    """
    if max_chars < 64:
        raise ValueError("max_chars must be large enough to split meaningful log fragments.")

    overlap_chars = max(0, min(overlap_chars, max_chars - 1))
    step = max(1, max_chars - overlap_chars)
    out: list[str] = []

    for line in lines:
        if len(line) <= max_chars:
            out.append(line)
            continue
        start = 0
        n = len(line)
        while start < n:
            end = min(start + max_chars, n)
            out.append(line[start:end])
            if end >= n:
                break
            start += step

    return out


def chunk_log_lines(
    lines: Sequence[str],
    *,
    source_path: str,
    chunk_max_chars: int,
    overlap_lines: int,
) -> list[LogChunk]:
    """
    Group lines into chunks bounded by ``chunk_max_chars`` total character count.

    ``overlap_lines`` repeats the last N lines at the start of the next chunk so stack traces and
    multi-line errors appear in two adjacent chunks, improving recall for the retriever.
    """
    if chunk_max_chars < 256:
        raise ValueError("chunk_max_chars should be at least a few hundred characters for logs.")
    if overlap_lines < 0:
        raise ValueError("overlap_lines must be non-negative.")

    chunks: list[LogChunk] = []
    i = 0
    chunk_index = 0
    n = len(lines)

    while i < n:
        part: list[str] = []
        char_count = 0
        start_line = i + 1  # 1-based inclusive

        j = i
        while j < n:
            line = lines[j]
            add_len = len(line) + (1 if part else 0)
            if part and char_count + add_len > chunk_max_chars:
                break
            if not part:
                char_count = len(line)
            else:
                char_count += 1 + len(line)
            part.append(line)
            j += 1

        # Should not happen after split_oversized_lines; guard for empty slices.
        if not part:
            part = [lines[j]]
            j = j + 1

        body = "\n".join(part)
        end_line = j
        chunks.append(
            LogChunk(
                text=body,
                source_path=source_path,
                chunk_index=chunk_index,
                start_line=start_line,
                end_line=end_line,
                byte_length=len(body.encode("utf-8")),
            )
        )
        chunk_index += 1

        if j >= n:
            break

        next_i = j - overlap_lines
        i = max(i + 1, next_i)

    return chunks


def chunk_file_content(
    cleaned_text: str,
    *,
    source_path: str,
    chunk_max_chars: int,
    overlap_lines: int,
    long_line_overlap_chars: int,
) -> list[LogChunk]:
    """Split preprocessed file text into :class:`LogChunk` records."""
    if not cleaned_text:
        return []
    lines = cleaned_text.split("\n")
    lines = split_oversized_lines(lines, chunk_max_chars, long_line_overlap_chars)
    return chunk_log_lines(
        lines,
        source_path=source_path,
        chunk_max_chars=chunk_max_chars,
        overlap_lines=overlap_lines,
    )


def load_embedding_model(model_name: str):
    """Lazy import so importing this module does not require GPU/torch until embedding runs."""
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as e:
        raise IngestError(
            "sentence-transformers is required for embeddings. "
            "Install with: pip install sentence-transformers"
        ) from e

    logger.info("Loading embedding model: %s", model_name)
    return SentenceTransformer(model_name)


def push_ingest_result_to_qdrant(
    ingest_result: IngestResult,
    *,
    qcfg: Any | None = None,
) -> None:
    """
    Upsert :class:`IngestResult` into Qdrant (same store as the RAG pipeline).

    Lazy-imports ``rag_pipeline`` to avoid import cycles at module load time.
    """
    try:
        from rag_pipeline import QdrantConfig, upsert_ingest_result_to_qdrant
    except ImportError:  # pragma: no cover
        raise IngestError(
            "rag_pipeline / qdrant-client not available. Install with: pip install qdrant-client"
        ) from None

    cfg = qcfg or QdrantConfig()
    upsert_ingest_result_to_qdrant(ingest_result, cfg, qdrant_client=None)
    logger.info(
        "Qdrant upsert complete (%d vectors -> collection %s)",
        len(ingest_result.chunks),
        cfg.collection_name,
    )


def embed_texts(
    model,
    texts: Sequence[str],
    *,
    batch_size: int = _DEFAULT_BATCH_SIZE,
    show_progress: bool = False,
) -> np.ndarray:
    """
    Encode texts to a float32 matrix of shape ``(n, dim)``.

    Embeddings are L2-normalized so cosine similarity in Qdrant (or dot product on unit vectors)
    matches common semantic-search setups.
    """
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)

    vectors = model.encode(
        list(texts),
        batch_size=batch_size,
        show_progress_bar=show_progress,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    return np.asarray(vectors, dtype=np.float32)


def ingest_logs(
    config: IngestConfig | None = None,
    *,
    show_progress: bool = False,
    sync_to_qdrant: bool = False,
) -> IngestResult:
    """
    End-to-end ingest: discover files under ``data/logs``, preprocess, chunk, and embed.

    Set ``sync_to_qdrant=True`` to upsert vectors into Qdrant after embedding (full corpus refresh).

    Returns :class:`IngestResult` with ``chunks`` and ``embeddings`` in identical row order.
    """
    cfg = config or IngestConfig(logs_dir=default_logs_dir())
    logs_root = cfg.logs_dir.resolve()
    paths = discover_log_files(cfg)
    if not paths:
        raise IngestError(f"No log files found under {cfg.logs_dir}")

    all_chunks: list[LogChunk] = []
    for path in paths:
        source_id = display_source_path(path, logs_root)
        try:
            raw = read_log_file(path, encoding=cfg.encoding)
        except OSError as e:
            logger.warning("Skipping unreadable file %s: %s", path, e)
            continue

        cleaned = preprocess_log_text(raw, normalize_unicode=cfg.normalize_unicode)
        if not cleaned:
            logger.debug("Skipping empty file after preprocess: %s", path)
            continue

        file_chunks = chunk_file_content(
            cleaned,
            source_path=source_id,
            chunk_max_chars=cfg.chunk_max_chars,
            overlap_lines=cfg.chunk_overlap_lines,
            long_line_overlap_chars=cfg.long_line_overlap_chars,
        )
        all_chunks.extend(file_chunks)

    if not all_chunks:
        raise IngestError("No non-empty chunks produced after preprocessing.")

    model = load_embedding_model(cfg.embedding_model_name)
    texts = [c.text for c in all_chunks]
    embeddings = embed_texts(
        model,
        texts,
        batch_size=cfg.embed_batch_size,
        show_progress=show_progress,
    )

    dim = int(embeddings.shape[1]) if embeddings.size else 0
    logger.info(
        "Ingest complete: %d chunks from %d files, dim=%d",
        len(all_chunks),
        len(paths),
        dim,
    )

    result = IngestResult(
        chunks=all_chunks,
        embeddings=embeddings,
        model_name=cfg.embedding_model_name,
        embedding_dim=dim,
    )

    if sync_to_qdrant:
        push_ingest_result_to_qdrant(result)

    return result


def iter_chunks_only(config: IngestConfig | None = None) -> Iterator[LogChunk]:
    """
    Discover, preprocess, and chunk without loading the embedding model.

    Use for dry runs, size estimates, or pushing text to a remote embedding worker.
    """
    cfg = config or IngestConfig(logs_dir=default_logs_dir())
    logs_root = cfg.logs_dir.resolve()
    for path in discover_log_files(cfg):
        try:
            raw = read_log_file(path, encoding=cfg.encoding)
        except OSError as e:
            logger.warning("Skipping unreadable file %s: %s", path, e)
            continue
        cleaned = preprocess_log_text(raw, normalize_unicode=cfg.normalize_unicode)
        if not cleaned:
            continue
        yield from chunk_file_content(
            cleaned,
            source_path=display_source_path(path, logs_root),
            chunk_max_chars=cfg.chunk_max_chars,
            overlap_lines=cfg.chunk_overlap_lines,
            long_line_overlap_chars=cfg.long_line_overlap_chars,
        )


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


if __name__ == "__main__":
    _configure_logging()
    cfg = IngestConfig(logs_dir=default_logs_dir())
    try:
        result = ingest_logs(cfg, show_progress=True, sync_to_qdrant=_DEFAULT_SYNC_QDRANT)
    except IngestError as e:
        logger.error("%s", e)
        raise SystemExit(1) from e

    print(f"Chunks: {len(result.chunks)}")
    print(f"Embeddings shape: {result.embeddings.shape}")
    print(f"Model: {result.model_name}")
    if result.chunks:
        sample = result.chunks[0]
        preview = sample.text[:200].replace("\n", " ")
        print(f"Sample [{sample.source_path} lines {sample.start_line}-{sample.end_line}]: {preview!r}...")
