"""
Multi-agent incident pipeline: Triage → Analysis (RAG) → Remediation → Postmortem.

Uses CrewAI (sequential crew) when the package is installed and Python < 3.14.
Otherwise falls back to the same four specialist passes via the Anthropic API
(so Python 3.14 / Windows builds without CrewAI wheels still work).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import anthropic

from langfuse_observability import trace_claude_messages_create

logger = logging.getLogger(__name__)

_JSON_ONLY = "Return a JSON object ONLY (no markdown, no code fences)."


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _parse_json_or_repair(
    client: anthropic.Anthropic,
    *,
    model: str,
    raw_text: str,
    schema_hint: str,
    observation_name: str,
) -> dict[str, Any]:
    """
    Parse a JSON object from the model output. If invalid JSON is returned,
    do a single, small follow-up generation to repair it into valid JSON.
    """
    try:
        return _parse_json(raw_text)
    except json.JSONDecodeError as e:
        repair_prompt = f"""You are a strict JSON formatter.

The text below is intended to be JSON but is invalid. Fix it.

{_JSON_ONLY}
Requirements:
- Output must be a single JSON object (not an array).
- Preserve as much content as possible.
- Must conform to this schema hint:
{schema_hint}

INVALID JSON:
{raw_text}
""".strip()

        repaired, _ = _claude_phase(
            client,
            model=model,
            max_tokens=700,
            temperature=0.0,
            user_prompt=repair_prompt,
            observation_name=f"{observation_name}-repair",
        )
        try:
            return _parse_json(repaired)
        except json.JSONDecodeError:
            logger.warning("JSON repair failed for %s: %s", observation_name, str(e))
            raise


def _tokens_per_phase(total: int) -> int:
    return max(400, min(1200, total // 3 + 150))


def _crewai_supported() -> bool:
    try:
        import crewai  # noqa: F401

        return True
    except ImportError:
        return False


def _anthropic_model_for_crewai(model: str) -> str:
    if "/" in model:
        return model
    return f"anthropic/{model}"


def _merge_crew_outputs(
    triage: dict[str, Any],
    analysis: dict[str, Any],
    remediation: dict[str, Any],
    postmortem: dict[str, Any],
) -> dict[str, Any]:
    fix_rec = remediation.get("fix_recommendations") or {}
    pm = postmortem.get("postmortem") or postmortem
    return {
        "triage": {
            "severity": triage.get("severity", "P2"),
            "rationale": triage.get("rationale", ""),
            "customer_impact": triage.get("customer_impact", ""),
        },
        "root_cause": analysis.get("root_cause") or {},
        "fix_steps": {
            "immediate": fix_rec.get("immediate", []),
            "short_term": fix_rec.get("short_term", []),
            "long_term": fix_rec.get("long_term", []),
        },
        "postmortem": pm if isinstance(pm, dict) else {},
        "evidence": analysis.get("evidence", []),
    }


def _claude_phase(
    client: anthropic.Anthropic,
    *,
    model: str,
    max_tokens: int,
    temperature: float,
    user_prompt: str,
    observation_name: str,
) -> tuple[str, dict[str, int]]:
    message = trace_claude_messages_create(
        lambda: client.messages.create(
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            messages=[{"role": "user", "content": user_prompt}],
        ),
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        messages=[{"role": "user", "content": user_prompt}],
        observation_name=observation_name,
    )
    usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    if hasattr(message, "usage") and message.usage is not None:
        usage["input_tokens"] = int(getattr(message.usage, "input_tokens", 0) or 0)
        usage["output_tokens"] = int(getattr(message.usage, "output_tokens", 0) or 0)
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    if not message.content:
        return "", usage
    return message.content[0].text, usage


def run_incident_crew_sequential_anthropic(
    log_text: str,
    retrieved_context: str,
    *,
    client: anthropic.Anthropic,
    model: str,
    max_tokens: int,
    temperature: float = 0.2,
) -> dict[str, Any]:
    ctx = retrieved_context if retrieved_context else "[]"
    tok = _tokens_per_phase(max_tokens)
    total_input_tokens = 0
    total_output_tokens = 0

    triage_prompt = f"""You are the Triage Agent in an incident response crew.
Classify severity for this production incident. Use:
- P0: complete outage / data loss / security breach / SLO badly violated
- P1: major degradation, many users affected, no workaround
- P2: limited impact, workaround exists, or unclear

{_JSON_ONLY}
Schema:
{{"severity":"P0"|"P1"|"P2","rationale":"string","customer_impact":"string"}}

NEW LOG:
{log_text}
""".strip()

    triage_raw, triage_usage = _claude_phase(
        client,
        model=model,
        max_tokens=tok,
        temperature=temperature,
        user_prompt=triage_prompt,
        observation_name="crew-triage",
    )
    total_input_tokens += triage_usage.get("input_tokens", 0)
    total_output_tokens += triage_usage.get("output_tokens", 0)
    triage = _parse_json_or_repair(
        client,
        model=model,
        raw_text=triage_raw,
        schema_hint='{"severity":"P0"|"P1"|"P2","rationale":"string","customer_impact":"string"}',
        observation_name="crew-triage",
    )

    analysis_prompt = f"""You are the Analysis Agent. Another agent triaged this incident as:
{json.dumps(triage, ensure_ascii=False)}

Use the log and retrieved similar past incidents (RAG) to infer the most likely root cause.
{_JSON_ONLY}
Schema:
{{
  "root_cause": {{"summary": "string", "hypothesis": "string"}},
  "evidence": [
    {{"source_path": "string", "chunk_index": 0, "start_line": 0, "end_line": 0, "relevant_excerpt": "string"}}
  ]
}}

NEW LOG:
{log_text}

RETRIEVED PAST INCIDENT CONTEXT:
{ctx}

Rules: Ground the hypothesis in retrieved context when possible; if uncertain, say so.
""".strip()

    analysis_raw, analysis_usage = _claude_phase(
        client,
        model=model,
        max_tokens=tok,
        temperature=temperature,
        user_prompt=analysis_prompt,
        observation_name="crew-analysis-rag",
    )
    total_input_tokens += analysis_usage.get("input_tokens", 0)
    total_output_tokens += analysis_usage.get("output_tokens", 0)
    analysis = _parse_json_or_repair(
        client,
        model=model,
        raw_text=analysis_raw,
        schema_hint=(
            '{"root_cause":{"summary":"string","hypothesis":"string"},'
            '"evidence":[{"source_path":"string","chunk_index":0,"start_line":0,"end_line":0,"relevant_excerpt":"string"}]}'
        ),
        observation_name="crew-analysis-rag",
    )

    remediation_prompt = f"""You are the Remediation Agent. Prior crew outputs:
Triage: {json.dumps(triage, ensure_ascii=False)}
Analysis: {json.dumps(analysis, ensure_ascii=False)}

Propose concrete fix steps (safe, ordered).
{_JSON_ONLY}
Schema:
{{
  "fix_recommendations": {{
    "immediate": ["string"],
    "short_term": ["string"],
    "long_term": ["string"]
  }}
}}

NEW LOG:
{log_text}
""".strip()

    remediation_raw, remediation_usage = _claude_phase(
        client,
        model=model,
        max_tokens=tok,
        temperature=temperature,
        user_prompt=remediation_prompt,
        observation_name="crew-remediation",
    )
    total_input_tokens += remediation_usage.get("input_tokens", 0)
    total_output_tokens += remediation_usage.get("output_tokens", 0)
    remediation = _parse_json_or_repair(
        client,
        model=model,
        raw_text=remediation_raw,
        schema_hint='{"fix_recommendations":{"immediate":["string"],"short_term":["string"],"long_term":["string"]}}',
        observation_name="crew-remediation",
    )

    postmortem_prompt = f"""You are the Postmortem Agent. Summarize the incident for stakeholders using:
Triage: {json.dumps(triage, ensure_ascii=False)}
Analysis: {json.dumps(analysis, ensure_ascii=False)}
Remediation plan: {json.dumps(remediation, ensure_ascii=False)}

{_JSON_ONLY}
Schema:
{{
  "postmortem": {{
    "summary": "string",
    "impact": "string",
    "detection_gaps": ["string"],
    "prevention_actions": ["string"]
  }}
}}

NEW LOG:
{log_text}
""".strip()

    post_raw, post_usage = _claude_phase(
        client,
        model=model,
        max_tokens=tok,
        temperature=temperature,
        user_prompt=postmortem_prompt,
        observation_name="crew-postmortem",
    )
    total_input_tokens += post_usage.get("input_tokens", 0)
    total_output_tokens += post_usage.get("output_tokens", 0)
    postmortem = _parse_json_or_repair(
        client,
        model=model,
        raw_text=post_raw,
        schema_hint=(
            '{"postmortem":{"summary":"string","impact":"string","detection_gaps":["string"],"prevention_actions":["string"]}}'
        ),
        observation_name="crew-postmortem",
    )

    merged = _merge_crew_outputs(triage, analysis, remediation, postmortem)
    merged["llm_usage"] = {
        "model": model,
        "input_tokens": total_input_tokens,
        "output_tokens": total_output_tokens,
        "total_tokens": total_input_tokens + total_output_tokens,
        "estimated": False,
    }
    return merged


def run_incident_crew_crewai(
    log_text: str,
    retrieved_context: str,
    *,
    model: str,
    max_tokens: int,
    temperature: float = 0.2,
) -> dict[str, Any]:
    from crewai import Agent, Crew, LLM, Process, Task

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY")

    llm = LLM(
        model=_anthropic_model_for_crewai(model),
        api_key=api_key,
        temperature=temperature,
        max_tokens=_tokens_per_phase(max_tokens),
    )

    triage_agent = Agent(
        role="Incident Triage Specialist",
        goal="Classify incident severity as P0, P1, or P2 with clear rationale",
        backstory="You prioritize customer impact and production stability when classifying incidents.",
        llm=llm,
        verbose=False,
    )
    analysis_agent = Agent(
        role="Root Cause Analyst",
        goal="Determine the most likely root cause using logs and retrieved historical incidents",
        backstory="You excel at correlating log signals with past incidents and stating uncertainty honestly.",
        llm=llm,
        verbose=False,
    )
    remediation_agent = Agent(
        role="Remediation Engineer",
        goal="Propose safe, ordered mitigation and follow-up actions",
        backstory="You focus on immediate containment, short-term fixes, and durable prevention.",
        llm=llm,
        verbose=False,
    )
    postmortem_agent = Agent(
        role="Postmortem Author",
        goal="Write a concise executive postmortem with impact, gaps, and prevention",
        backstory="You write clear incident reports for engineering and leadership.",
        llm=llm,
        verbose=False,
    )

    ctx_placeholder = "{retrieved_context}"

    task_triage = Task(
        description=(
            "Review the new log and classify severity.\n"
            f"{_JSON_ONLY}\n"
            'Schema: {{"severity":"P0"|"P1"|"P2","rationale":"string","customer_impact":"string"}}\n\n'
            "NEW LOG:\n{log_text}"
        ),
        expected_output="JSON object with severity P0, P1, or P2",
        agent=triage_agent,
    )
    task_analysis = Task(
        description=(
            "Using triage context from the prior task, analyze root cause with RAG context.\n"
            f"{_JSON_ONLY}\n"
            "Schema with root_cause.summary, root_cause.hypothesis, and evidence array "
            "(source_path, chunk_index, start_line, end_line, relevant_excerpt).\n\n"
            "NEW LOG:\n{log_text}\n\n"
            "RETRIEVED PAST INCIDENT CONTEXT:\n"
            f"{ctx_placeholder}"
        ),
        expected_output="JSON with root_cause and evidence",
        agent=analysis_agent,
        context=[task_triage],
    )
    task_remediation = Task(
        description=(
            "Using triage and analysis from prior tasks, propose fix steps.\n"
            f"{_JSON_ONLY}\n"
            "Schema: fix_recommendations with immediate, short_term, long_term string arrays.\n\n"
            "NEW LOG:\n{log_text}"
        ),
        expected_output="JSON with fix_recommendations",
        agent=remediation_agent,
        context=[task_triage, task_analysis],
    )
    task_postmortem = Task(
        description=(
            "Using all prior task outputs, write the postmortem section.\n"
            f"{_JSON_ONLY}\n"
            "Schema: postmortem with summary, impact, detection_gaps, prevention_actions.\n\n"
            "NEW LOG:\n{log_text}"
        ),
        expected_output="JSON with postmortem object",
        agent=postmortem_agent,
        context=[task_triage, task_analysis, task_remediation],
    )

    crew = Crew(
        agents=[triage_agent, analysis_agent, remediation_agent, postmortem_agent],
        tasks=[task_triage, task_analysis, task_remediation, task_postmortem],
        process=Process.sequential,
        verbose=False,
    )

    inputs = {
        "log_text": log_text,
        "retrieved_context": retrieved_context if retrieved_context else "[]",
    }
    result = crew.kickoff(inputs=inputs)

    tasks_output = getattr(result, "tasks_output", None)
    if not tasks_output or len(tasks_output) < 4:
        raise RuntimeError(
            "CrewAI kickoff did not yield four task outputs; "
            "try INCIDENT_CREW_BACKEND=anthropic or upgrade crewai."
        )
    raw_outputs = []
    for t in tasks_output[:4]:
        raw = getattr(t, "raw", None) or str(t)
        raw_outputs.append(_parse_json(raw))
    merged = _merge_crew_outputs(raw_outputs[0], raw_outputs[1], raw_outputs[2], raw_outputs[3])
    raw_joined = " ".join(str(getattr(t, "raw", "") or "") for t in tasks_output[:4])
    est_total = max(1, int(len(raw_joined) / 4))
    merged["llm_usage"] = {
        "model": model,
        "input_tokens": max(1, est_total // 2),
        "output_tokens": max(1, est_total // 2),
        "total_tokens": est_total,
        "estimated": True,
    }
    return merged


def run_incident_crew(
    log_text: str,
    retrieved_context: str,
    *,
    client: anthropic.Anthropic,
    model: str,
    max_tokens: int,
    temperature: float = 0.2,
) -> dict[str, Any]:
    """
    Run the four-agent incident crew. Prefers CrewAI when available unless
    INCIDENT_CREW_BACKEND=anthropic (force Anthropic sequential).
    """
    backend = os.getenv("INCIDENT_CREW_BACKEND", "auto").strip().lower()
    if backend == "anthropic":
        return run_incident_crew_sequential_anthropic(
            log_text,
            retrieved_context,
            client=client,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    if backend == "crewai":
        if not _crewai_supported():
            raise RuntimeError(
                "INCIDENT_CREW_BACKEND=crewai but the crewai package is not installed."
            )
        return run_incident_crew_crewai(
            log_text,
            retrieved_context,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    if _crewai_supported():
        try:
            return run_incident_crew_crewai(
                log_text,
                retrieved_context,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as e:
            logger.warning("CrewAI crew failed (%s); falling back to Anthropic sequential crew", e)

    return run_incident_crew_sequential_anthropic(
        log_text,
        retrieved_context,
        client=client,
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
    )
