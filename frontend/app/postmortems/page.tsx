"use client";

import { useEffect, useState } from "react";
import { getIncidents, type IncidentRecord } from "@/lib/api";

type Postmortem = {
  summary?: string;
  impact?: string;
};

export default function PostmortemsPage() {
  const [rows, setRows] = useState<IncidentRecord[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getIncidents()
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white">Postmortems</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Auto-generated postmortem summaries from stored analyses.
      </p>

      {error ? (
        <div className="mt-6 rounded-lg border border-red-900/50 bg-red-950/30 px-4 py-3 text-sm text-red-400">
          {error}
        </div>
      ) : null}

      <div className="mt-8 space-y-4">
        {rows.length === 0 && !error ? (
          <p className="text-zinc-500">No postmortems yet.</p>
        ) : (
          (() => {
            const cards = rows
              .map((r) => {
                const analysis = r.analysis as { postmortem?: Postmortem } | undefined;
                const pm = analysis?.postmortem;
                if (!pm?.summary && !pm?.impact) return null;
                return (
                  <article
                    key={r.id}
                    className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-xs text-zinc-500">{r.id}</span>
                      <span className="text-xs text-zinc-600">{r.timestamp}</span>
                    </div>
                    <h2 className="mt-3 text-base font-medium text-white">{pm.summary}</h2>
                    {pm.impact ? (
                      <p className="mt-2 text-sm text-zinc-400">
                        <span className="text-zinc-500">Impact: </span>
                        {pm.impact}
                      </p>
                    ) : null}
                  </article>
                );
              })
              .filter(Boolean);
            if (cards.length === 0 && rows.length > 0) {
              return (
                <p className="text-zinc-500">
                  Incidents exist but no postmortem fields were stored (legacy format).
                </p>
              );
            }
            return cards;
          })()
        )}
      </div>
    </div>
  );
}
