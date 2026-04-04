"""
LangFuse tracing for Anthropic Claude calls (Incident Copilot).

Uses env: LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST (or LANGFUSE_BASE_URL).
When keys are missing, tracing is skipped and the caller's LLM code runs unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

_langfuse_client: Any = None


def is_langfuse_configured() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def get_langfuse():
    """Singleton Langfuse client; None if not configured."""
    global _langfuse_client
    if not is_langfuse_configured():
        return None
    if _langfuse_client is None:
        from langfuse import Langfuse

        _langfuse_client = Langfuse()
    return _langfuse_client


def shutdown_langfuse() -> None:
    """Flush and shutdown the SDK (call on app exit)."""
    global _langfuse_client
    if _langfuse_client is None:
        return
    try:
        _langfuse_client.flush()
        _langfuse_client.shutdown()
    except Exception as e:
        logger.warning("Langfuse shutdown failed: %s", e)
    finally:
        _langfuse_client = None


def flush_langfuse() -> None:
    lf = get_langfuse()
    if lf is None:
        return
    try:
        lf.flush()
    except Exception as e:
        logger.warning("Langfuse flush failed: %s", e)


def trace_claude_messages_create(
    create_fn: Callable[[], T],
    *,
    model: str,
    max_tokens: int,
    temperature: float,
    messages: list[dict[str, Any]],
    observation_name: str = "claude-incident-analysis",
) -> T:
    """
    Wrap ``anthropic_client.messages.create(...)`` with a Langfuse generation span.

    Records input (user messages), output text, latency (ms), token usage, and model name.
    """
    lf = get_langfuse()
    if lf is None:
        return create_fn()

    # Serializable prompt for Langfuse UI
    prompt_for_ui: Any = messages
    if (
        len(messages) == 1
        and messages[0].get("role") == "user"
        and isinstance(messages[0].get("content"), str)
    ):
        prompt_for_ui = messages[0]["content"]

    t0 = time.perf_counter()
    with lf.start_as_current_observation(
        name=observation_name,
        as_type="generation",
        model=model,
        input=prompt_for_ui,
        model_parameters={
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
        metadata={
            "source": "incident-copilot",
            "provider": "anthropic",
        },
    ) as generation:
        try:
            message = create_fn()
        except Exception as e:
            try:
                generation.update(
                    level="ERROR",
                    status_message=str(e)[:500],
                )
            except Exception:
                pass
            raise

        latency_ms = (time.perf_counter() - t0) * 1000
        out_text = ""
        if hasattr(message, "content") and message.content:
            try:
                out_text = message.content[0].text  # type: ignore[union-attr]
            except (AttributeError, IndexError):
                out_text = str(message.content)

        usage_details: dict[str, int] = {}
        if hasattr(message, "usage") and message.usage is not None:
            u = message.usage
            usage_details["input"] = int(getattr(u, "input_tokens", 0) or 0)
            usage_details["output"] = int(getattr(u, "output_tokens", 0) or 0)

        try:
            generation.update(
                output=out_text,
                usage_details=usage_details or None,
                metadata={
                    "latency_ms": round(latency_ms, 2),
                    "model": model,
                },
            )
        except Exception as e:
            logger.warning("Langfuse generation.update failed: %s", e)

        return message


def fetch_langfuse_trace_stats() -> dict[str, Any]:
    """
    Pull aggregate trace counts from the Langfuse API (same project as the SDK).

    Returns a dict safe to embed in JSON API responses. On failure, includes ``error``.
    """
    out: dict[str, Any] = {
        "configured": is_langfuse_configured(),
        "total_traces": None,
        "traces_last_7_days": None,
        "error": None,
    }
    if not is_langfuse_configured():
        return out

    lf = get_langfuse()
    if lf is None:
        return out

    try:
        from datetime import datetime, timedelta, timezone

        # Total traces (project-wide; cheap: limit=1, read meta)
        page = lf.api.trace.list(page=1, limit=1, fields="core")
        out["total_traces"] = page.meta.total_items

        now = datetime.now(timezone.utc)
        from_ts = now - timedelta(days=7)
        page7 = lf.api.trace.list(
            page=1,
            limit=1,
            from_timestamp=from_ts,
            fields="core",
        )
        out["traces_last_7_days"] = page7.meta.total_items
    except Exception as e:
        # Keep API responses short (Fern/httpx errors can include full headers).
        body = getattr(e, "body", None)
        if isinstance(body, (dict, list)):
            out["error"] = json.dumps(body)[:400]
        else:
            out["error"] = (str(body) if body else str(e))[:400]

    return out


def fetch_langfuse_usage_cost_latency() -> dict[str, Any]:
    """
    Aggregate LLM cost (USD) and average observation latency (ms) via Langfuse Metrics API v2.

    Requires the project's Langfuse deployment to expose ``/api/public/v2/metrics``.
    Self-hosted instances on older versions may return an error; callers should handle ``error``.
    """
    out: dict[str, Any] = {
        "total_cost_usd": None,
        "avg_generation_latency_ms": None,
        "error": None,
    }
    if not is_langfuse_configured():
        return out

    lf = get_langfuse()
    if lf is None:
        return out

    try:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        from_ts = now - timedelta(days=365)
        query_obj: dict[str, Any] = {
            "view": "observations",
            "dimensions": [],
            "metrics": [
                {"measure": "totalCost", "aggregation": "sum"},
                {"measure": "latency", "aggregation": "avg"},
            ],
            "fromTimestamp": from_ts.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "toTimestamp": now.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        }
        resp = lf.api.metrics.metrics(query=json.dumps(query_obj))
        rows = resp.data or []
        total_cost = 0.0
        saw_cost_metric = False
        lat_vals: list[float] = []
        for row in rows:
            for key, val in row.items():
                if val is None or not isinstance(val, (int, float)):
                    continue
                lk = key.lower()
                if "totalcost" in lk and "sum" in lk:
                    total_cost += float(val)
                    saw_cost_metric = True
                if "latency" in lk and "avg" in lk:
                    lat_vals.append(float(val))
        if saw_cost_metric:
            out["total_cost_usd"] = round(total_cost, 6)
        elif rows:
            for row in rows:
                for key, val in row.items():
                    if isinstance(val, (int, float)) and "totalcost" in key.lower():
                        out["total_cost_usd"] = round(float(val), 6)
                        saw_cost_metric = True
                        break
                if saw_cost_metric:
                    break
        if lat_vals:
            out["avg_generation_latency_ms"] = round(
                sum(lat_vals) / len(lat_vals), 2
            )
        else:
            for row in rows:
                for key, val in row.items():
                    lk = key.lower()
                    if isinstance(val, (int, float)) and "latency" in lk and (
                        "avg" in lk or "mean" in lk
                    ):
                        out["avg_generation_latency_ms"] = round(float(val), 2)
                        break
                if out["avg_generation_latency_ms"] is not None:
                    break
    except Exception as e:
        body = getattr(e, "body", None)
        if isinstance(body, (dict, list)):
            out["error"] = json.dumps(body)[:400]
        else:
            out["error"] = (str(body) if body else str(e))[:400]

    return out
