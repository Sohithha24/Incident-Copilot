"use client";

import { useState } from "react";
import { analyzeLog, type AnalyzeResponse } from "@/lib/api";

function ListBlock({ title, items }: { title: string; items?: string[] }) {
  if (!items?.length) return null;
  return (
    <div>
      <h4 className="text-sm font-medium text-zinc-400">{title}</h4>
      <ul className="mt-2 list-inside list-disc space-y-1 text-sm text-zinc-300">
        {items.map((x, i) => (
          <li key={i}>{x}</li>
        ))}
      </ul>
    </div>
  );
}

export default function AnalyzePage() {
  const [logText, setLogText] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);

  async function onAnalyze() {
    setError(null);
    setResult(null);
    if (!logText.trim()) {
      setError("Paste or type log text first.");
      return;
    }
    setLoading(true);
    try {
      const data = await analyzeLog(logText);
      setResult(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white">Analyze</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Submit log lines; the backend runs ingest, RAG retrieval, and a multi-agent crew (triage →
        analysis → remediation → postmortem).
      </p>

      <div className="mt-8 space-y-4">
        <label className="block text-sm font-medium text-zinc-400">Log text</label>
        <textarea
          value={logText}
          onChange={(e) => setLogText(e.target.value)}
          rows={14}
          placeholder="[ERROR] payment-service: Connection refused at db-host:5432"
          className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-4 py-3 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-emerald-600/50 focus:outline-none focus:ring-1 focus:ring-emerald-600/30"
        />
        <button
          type="button"
          onClick={onAnalyze}
          disabled={loading}
          className="rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-medium text-white transition hover:bg-emerald-500 disabled:opacity-50"
        >
          {loading ? "Analyzing…" : "Analyze"}
        </button>
      </div>

      {error ? (
        <div className="mt-6 rounded-lg border border-red-900/50 bg-red-950/30 px-4 py-3 text-sm text-red-400">
          {error}
        </div>
      ) : null}

      {result ? (
        <div className="mt-10 space-y-8">
          <p className="text-xs text-zinc-600">Incident ID: {result.incident_id}</p>

          {result.triage?.severity ? (
            <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
              <h2 className="text-lg font-semibold text-white">Triage</h2>
              <p className="mt-3">
                <span className="rounded-md bg-amber-500/15 px-2 py-1 font-mono text-sm text-amber-400">
                  {result.triage.severity}
                </span>
              </p>
              {result.triage.rationale ? (
                <p className="mt-3 text-sm text-zinc-400">{result.triage.rationale}</p>
              ) : null}
              {result.triage.customer_impact ? (
                <p className="mt-2 text-sm text-zinc-500">
                  <span className="text-zinc-400">Customer impact: </span>
                  {result.triage.customer_impact}
                </p>
              ) : null}
            </section>
          ) : null}

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Root cause</h2>
            <p className="mt-3 text-zinc-300">{result.root_cause?.summary}</p>
            <p className="mt-2 text-sm text-zinc-500">
              <span className="font-medium text-zinc-400">Hypothesis: </span>
              {result.root_cause?.hypothesis}
            </p>
          </section>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Fix recommendations</h2>
            <div className="mt-4 grid gap-6 md:grid-cols-3">
              <ListBlock title="Immediate" items={result.fix_steps?.immediate} />
              <ListBlock title="Short-term" items={result.fix_steps?.short_term} />
              <ListBlock title="Long-term" items={result.fix_steps?.long_term} />
            </div>
          </section>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Postmortem</h2>
            <p className="mt-3 text-zinc-300">{result.postmortem?.summary}</p>
            <p className="mt-2 text-sm text-zinc-400">
              <span className="text-zinc-500">Impact: </span>
              {result.postmortem?.impact}
            </p>
            <ListBlock title="Detection gaps" items={result.postmortem?.detection_gaps} />
            <div className="mt-4">
              <ListBlock
                title="Prevention"
                items={result.postmortem?.prevention_actions}
              />
            </div>
          </section>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">RAG matches</h2>
            <ul className="mt-4 space-y-4">
              {result.rag_matches.map((m, i) => (
                <li
                  key={i}
                  className="rounded-lg border border-zinc-800/80 bg-zinc-950/50 p-4 text-sm"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <span className="font-mono text-emerald-400/90">{m.source_path}</span>
                    <span className="text-xs text-zinc-500">
                      score {m.score} · lines {m.start_line}–{m.end_line}
                    </span>
                  </div>
                  <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-zinc-500">
                    {m.text_preview}
                  </pre>
                </li>
              ))}
            </ul>
          </section>
        </div>
      ) : null}
    </div>
  );
}
