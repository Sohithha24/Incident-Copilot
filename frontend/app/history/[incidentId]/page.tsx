"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { getIncident, type IncidentDetail } from "@/lib/api";

type IncidentAnalysis = {
  triage?: { severity?: string; rationale?: string; customer_impact?: string };
  root_cause?: { summary?: string; hypothesis?: string };
  fix_steps?: { immediate?: string[]; short_term?: string[]; long_term?: string[] };
  postmortem?: {
    summary?: string;
    impact?: string;
    detection_gaps?: string[];
    prevention_actions?: string[];
  };
  rag_matches?: Array<{
    source_path?: string;
    score?: number;
    text_preview?: string;
    chunk_index?: number;
    start_line?: number;
    end_line?: number;
  }>;
};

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

export default function IncidentDetailPage() {
  const params = useParams<{ incidentId: string }>();
  const router = useRouter();
  const incidentId = decodeURIComponent(String(params.incidentId || ""));

  const [detail, setDetail] = useState<IncidentDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getIncident(incidentId)
      .then(setDetail)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, [incidentId]);

  const analysis = (detail?.analysis ?? {}) as unknown as IncidentAnalysis;
  const triage = analysis.triage ?? {};
  const rootCause = analysis.root_cause ?? {};
  const fixSteps = analysis.fix_steps ?? {};
  const postmortem = analysis.postmortem ?? {};
  const ragMatches = analysis.rag_matches ?? [];

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-white">Incident detail</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {detail?.timestamp ?? "—"} · <span className="font-mono">{incidentId}</span>
          </p>
        </div>
        <button
          type="button"
          onClick={() => router.push("/history")}
          className="rounded-lg border border-zinc-800 bg-zinc-900/40 px-4 py-2 text-sm font-medium text-zinc-200 hover:bg-zinc-900/70"
        >
          ← Back
        </button>
      </div>

      {error ? (
        <div className="mt-6 rounded-lg border border-red-900/50 bg-red-950/30 px-4 py-3 text-sm text-red-400">
          {error}
        </div>
      ) : null}

      {loading ? (
        <div className="mt-8 rounded-xl border border-zinc-800 bg-zinc-900/40 p-6 text-sm text-zinc-400">
          Loading…
        </div>
      ) : detail ? (
        <div className="mt-8 space-y-8">
          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Original log</h2>
            <pre className="mt-4 max-h-[360px] overflow-auto whitespace-pre-wrap rounded-lg border border-zinc-800/80 bg-zinc-950/50 p-4 text-sm text-zinc-300">
              {detail.query}
            </pre>
          </section>

          {triage?.severity ? (
            <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
              <h2 className="text-lg font-semibold text-white">Triage</h2>
              <p className="mt-3">
                <span className="rounded-md bg-amber-500/15 px-2 py-1 font-mono text-sm text-amber-400">
                  {String(triage.severity)}
                </span>
              </p>
              {triage?.rationale ? (
                <p className="mt-3 text-sm text-zinc-400">{String(triage.rationale)}</p>
              ) : null}
              {triage?.customer_impact ? (
                <p className="mt-2 text-sm text-zinc-500">
                  <span className="text-zinc-400">Customer impact: </span>
                  {String(triage.customer_impact)}
                </p>
              ) : null}
            </section>
          ) : null}

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Root cause</h2>
            <p className="mt-3 text-zinc-300">{rootCause?.summary ? String(rootCause.summary) : "—"}</p>
            {rootCause?.hypothesis ? (
              <p className="mt-2 text-sm text-zinc-500">
                <span className="font-medium text-zinc-400">Hypothesis: </span>
                {String(rootCause.hypothesis)}
              </p>
            ) : null}
          </section>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Fix recommendations</h2>
            <div className="mt-4 grid gap-6 md:grid-cols-3">
              <ListBlock title="Immediate" items={fixSteps?.immediate} />
              <ListBlock title="Short-term" items={fixSteps?.short_term} />
              <ListBlock title="Long-term" items={fixSteps?.long_term} />
            </div>
          </section>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">Postmortem</h2>
            <p className="mt-3 text-zinc-300">{postmortem?.summary ? String(postmortem.summary) : "—"}</p>
            {postmortem?.impact ? (
              <p className="mt-2 text-sm text-zinc-400">
                <span className="text-zinc-500">Impact: </span>
                {String(postmortem.impact)}
              </p>
            ) : null}
            <ListBlock title="Detection gaps" items={postmortem?.detection_gaps} />
            <div className="mt-4">
              <ListBlock title="Prevention" items={postmortem?.prevention_actions} />
            </div>
          </section>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-lg font-semibold text-white">RAG matches</h2>
            {!ragMatches?.length ? (
              <p className="mt-3 text-sm text-zinc-500">—</p>
            ) : (
              <ul className="mt-4 space-y-4">
                {ragMatches.map((m, i) => (
                  <li key={i} className="rounded-lg border border-zinc-800/80 bg-zinc-950/50 p-4 text-sm">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span className="font-mono text-emerald-400/90">{String(m.source_path ?? "")}</span>
                      <span className="text-xs text-zinc-500">
                        score {String(m.score ?? "—")} · lines {String(m.start_line ?? "—")}–
                        {String(m.end_line ?? "—")}
                      </span>
                    </div>
                    {m.text_preview ? (
                      <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-zinc-500">
                        {String(m.text_preview)}
                      </pre>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      ) : (
        <div className="mt-8 rounded-xl border border-zinc-800 bg-zinc-900/40 p-6 text-sm text-zinc-400">
          Incident not found.
        </div>
      )}
    </div>
  );
}

