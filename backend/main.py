"""
FastAPI backend for Incident Copilot.

Run from repo root (recommended):
  uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000

Or from backend/:
  uvicorn main:app --reload --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# Project root (parent of backend/)
ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

load_dotenv(ROOT / ".env")

from langfuse_observability import (  # noqa: E402
    fetch_langfuse_trace_stats,
    fetch_langfuse_usage_cost_latency,
    shutdown_langfuse,
)
from pipeline_api import FEEDBACK_PATH, HISTORY_PATH, analyze_log  # noqa: E402


def _classify_error_type(text: str) -> str:
    if not (text or "").strip():
        return "Other / unknown"
    low = text.lower()
    rules: list[tuple[str, str]] = [
        ("connection refused", "Connection refused"),
        ("connection reset", "Connection reset"),
        ("timeout", "Timeout"),
        ("timed out", "Timeout"),
        ("out of memory", "Out of memory"),
        ("kill process", "Out of memory"),
        ("max_connections", "DB capacity"),
        ("too many connections", "DB capacity"),
        (" 503", "HTTP 5xx"),
        (" 502", "HTTP 5xx"),
        (" 500", "HTTP 5xx"),
        ("service unavailable", "HTTP 5xx"),
        ("bad gateway", "HTTP 5xx"),
        ("no space left", "Disk full"),
        ("disk full", "Disk full"),
        ("crashloopbackoff", "Kubernetes"),
        ("back-off restarting", "Kubernetes"),
        ("certificate", "TLS / cert"),
        ("ssl handshake", "TLS / cert"),
    ]
    for needle, label in rules:
        if needle in low:
            return label
    if "[error]" in low or "error:" in low:
        return "Generic error"
    return "Other / unknown"


def _error_type_from_incident(inc: dict[str, Any]) -> str:
    parts: list[str] = []
    q = str(inc.get("query", ""))
    if q:
        parts.append(q)
    analysis = inc.get("analysis")
    if isinstance(analysis, dict):
        rc = analysis.get("root_cause")
        if isinstance(rc, dict):
            parts.append(str(rc.get("summary", "")))
            parts.append(str(rc.get("hypothesis", "")))
    return _classify_error_type(" ".join(parts))


def _incidents_per_day(incidents: list[dict[str, Any]], days: int = 30) -> list[dict[str, Any]]:
    from collections import Counter

    end = datetime.utcnow().date()
    start = end - timedelta(days=days - 1)
    counts: Counter[str] = Counter()
    for inc in incidents:
        ts = inc.get("timestamp")
        if not ts:
            continue
        try:
            d = datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S").date()
        except ValueError:
            continue
        if start <= d <= end:
            counts[d.isoformat()] += 1
    out: list[dict[str, Any]] = []
    cur = start
    while cur <= end:
        k = cur.isoformat()
        out.append({"day": k, "count": counts.get(k, 0)})
        cur += timedelta(days=1)
    return out


def _error_type_counts(incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from collections import Counter

    c: Counter[str] = Counter()
    for inc in incidents:
        c[_error_type_from_incident(inc)] += 1
    ordered = sorted(c.items(), key=lambda x: (-x[1], x[0]))
    return [{"name": name, "count": count} for name, count in ordered]


def _incident_severity(inc: dict[str, Any]) -> str:
    analysis = inc.get("analysis")
    if isinstance(analysis, dict):
        triage = analysis.get("triage")
        if isinstance(triage, dict):
            sev = str(triage.get("severity", "")).upper().strip()
            if sev in {"P0", "P1", "P2"}:
                return sev
    return "P2"


def _severity_counts(incidents: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"P0": 0, "P1": 0, "P2": 0}
    for inc in incidents:
        counts[_incident_severity(inc)] += 1
    return counts


def _severity_over_time(incidents: list[dict[str, Any]], days: int = 30) -> list[dict[str, Any]]:
    from collections import defaultdict

    end = datetime.utcnow().date()
    start = end - timedelta(days=days - 1)
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"P0": 0, "P1": 0, "P2": 0})
    for inc in incidents:
        ts = inc.get("timestamp")
        if not ts:
            continue
        try:
            d = datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S").date()
        except ValueError:
            continue
        if start <= d <= end:
            day = d.isoformat()
            counts[day][_incident_severity(inc)] += 1
    out: list[dict[str, Any]] = []
    cur = start
    while cur <= end:
        k = cur.isoformat()
        c = counts.get(k, {"P0": 0, "P1": 0, "P2": 0})
        out.append({"day": k, "P0": c["P0"], "P1": c["P1"], "P2": c["P2"]})
        cur += timedelta(days=1)
    return out


def _read_jsonl_all(path: Path) -> list[dict[str, Any]]:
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
                continue
    return rows


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    shutdown_langfuse()


app = FastAPI(
    title="Incident Copilot API",
    description="RAG + Claude analysis for DevOps incidents",
    version="1.0.0",
    lifespan=lifespan,
)

_cors_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000,"
    "http://localhost:3001,http://127.0.0.1:3001",
).split(",")
_cors_origins = [o.strip() for o in _cors_origins if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AnalyzeRequest(BaseModel):
    log_text: str = Field(..., min_length=1, description="Raw log text to analyze")


class AnalyzeResponse(BaseModel):
    incident_id: str
    timestamp: str | None = None
    triage: dict[str, Any] = Field(default_factory=dict)
    root_cause: dict[str, Any]
    fix_steps: dict[str, Any]
    postmortem: dict[str, Any]
    rag_matches: list[dict[str, Any]]
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    analysis_time_s: float | None = None


class IncidentRecord(BaseModel):
    id: str
    timestamp: str | None = None
    query_preview: str | None = None
    analysis: dict[str, Any] | None = None


class IncidentDetail(BaseModel):
    id: str
    timestamp: str | None = None
    query: str
    analysis: dict[str, Any] | None = None


class LangfuseMetrics(BaseModel):
    """LangFuse trace aggregates from the project API (optional)."""

    configured: bool = False
    total_traces: int | None = None
    traces_last_7_days: int | None = None
    total_cost_usd: float | None = None
    avg_generation_latency_ms: float | None = None
    error: str | None = None
    usage_metrics_error: str | None = None


class DayCount(BaseModel):
    day: str
    count: int


class ErrorTypeCount(BaseModel):
    name: str
    count: int


class MetricsResponse(BaseModel):
    total_incidents: int
    feedback_up: int
    feedback_down: int
    incidents_last_7_days: int
    log_files_indexed: int
    incidents_per_day: list[DayCount] = Field(default_factory=list)
    error_types: list[ErrorTypeCount] = Field(default_factory=list)
    severity_counts: dict[str, int] = Field(default_factory=dict)
    severity_over_time: list[dict[str, Any]] = Field(default_factory=list)
    langfuse: LangfuseMetrics


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest) -> AnalyzeResponse:
    try:
        data = analyze_log(req.log_text.strip(), persist=True)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e

    return AnalyzeResponse(
        incident_id=data["incident_id"],
        timestamp=data.get("timestamp"),
        triage=data.get("triage", {}),
        root_cause=data["root_cause"],
        fix_steps=data["fix_steps"],
        postmortem=data["postmortem"],
        rag_matches=data["rag_matches"],
        evidence=data.get("evidence", []),
        usage=data.get("usage", {}),
        analysis_time_s=data.get("analysis_time_s"),
    )


@app.get("/incidents", response_model=list[IncidentRecord])
def list_incidents() -> list[IncidentRecord]:
    rows = _read_jsonl_all(HISTORY_PATH)
    out: list[IncidentRecord] = []
    for r in reversed(rows):
        q = str(r.get("query", ""))
        out.append(
            IncidentRecord(
                id=str(r.get("id", "")),
                timestamp=r.get("timestamp"),
                query_preview=q[:200] + ("…" if len(q) > 200 else ""),
                analysis=r.get("analysis"),
            )
        )
    return out


@app.get("/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: str) -> IncidentDetail:
    rows = _read_jsonl_all(HISTORY_PATH)
    for r in reversed(rows):
        if str(r.get("id", "")) == incident_id:
            return IncidentDetail(
                id=str(r.get("id", "")),
                timestamp=r.get("timestamp"),
                query=str(r.get("query", "")),
                analysis=r.get("analysis") if isinstance(r.get("analysis"), dict) else None,
            )
    raise HTTPException(status_code=404, detail="Incident not found")


@app.get("/metrics", response_model=MetricsResponse)
def metrics() -> MetricsResponse:
    incidents = _read_jsonl_all(HISTORY_PATH)
    feedback = _read_jsonl_all(FEEDBACK_PATH)

    up = sum(1 for f in feedback if f.get("feedback") == "up")
    down = sum(1 for f in feedback if f.get("feedback") == "down")

    cutoff = datetime.utcnow() - timedelta(days=7)
    last_7 = 0
    for inc in incidents:
        ts = inc.get("timestamp")
        if not ts:
            continue
        try:
            dt = datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S")
            if dt >= cutoff:
                last_7 += 1
        except ValueError:
            continue

    log_files = 0
    try:
        from ingest import IngestConfig, default_logs_dir, discover_log_files

        cfg = IngestConfig(logs_dir=default_logs_dir())
        log_files = len(discover_log_files(cfg))
    except Exception:
        log_files = 0

    lf_stats = fetch_langfuse_trace_stats()
    lf_usage = fetch_langfuse_usage_cost_latency()
    langfuse = LangfuseMetrics(
        configured=bool(lf_stats.get("configured")),
        total_traces=lf_stats.get("total_traces"),
        traces_last_7_days=lf_stats.get("traces_last_7_days"),
        total_cost_usd=lf_usage.get("total_cost_usd"),
        avg_generation_latency_ms=lf_usage.get("avg_generation_latency_ms"),
        error=lf_stats.get("error"),
        usage_metrics_error=lf_usage.get("error"),
    )

    per_day = _incidents_per_day(incidents, days=30)
    err_types = _error_type_counts(incidents)
    sev_counts = _severity_counts(incidents)
    sev_over_time = _severity_over_time(incidents, days=30)

    return MetricsResponse(
        total_incidents=len(incidents),
        feedback_up=up,
        feedback_down=down,
        incidents_last_7_days=last_7,
        log_files_indexed=log_files,
        incidents_per_day=[DayCount(**x) for x in per_day],
        error_types=[ErrorTypeCount(**x) for x in err_types],
        severity_counts=sev_counts,
        severity_over_time=sev_over_time,
        langfuse=langfuse,
    )
