"use client";

import { useEffect, useState } from "react";
import { getIncidents, type IncidentRecord } from "@/lib/api";

export default function HistoryPage() {
  const [rows, setRows] = useState<IncidentRecord[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getIncidents()
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white">Incident history</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Analyses persisted by the API (<code className="text-zinc-600">data/incident_history.jsonl</code>
        ).
      </p>

      {error ? (
        <div className="mt-6 rounded-lg border border-red-900/50 bg-red-950/30 px-4 py-3 text-sm text-red-400">
          {error}
        </div>
      ) : null}

      <div className="mt-8 overflow-x-auto rounded-xl border border-zinc-800">
        <table className="w-full min-w-[640px] text-left text-sm">
          <thead className="border-b border-zinc-800 bg-zinc-900/80">
            <tr>
              <th className="px-4 py-3 font-medium text-zinc-400">ID</th>
              <th className="px-4 py-3 font-medium text-zinc-400">Time</th>
              <th className="px-4 py-3 font-medium text-zinc-400">Query preview</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-800">
            {rows.length === 0 && !error ? (
              <tr>
                <td colSpan={3} className="px-4 py-8 text-center text-zinc-500">
                  No incidents yet. Run an analysis from Analyze.
                </td>
              </tr>
            ) : (
              rows.map((r) => (
                <tr key={r.id} className="bg-zinc-950/40 hover:bg-zinc-900/30">
                  <td className="px-4 py-3 font-mono text-xs text-zinc-500">{r.id.slice(0, 12)}…</td>
                  <td className="px-4 py-3 text-zinc-400">{r.timestamp ?? "—"}</td>
                  <td className="max-w-md truncate px-4 py-3 text-zinc-300">
                    {r.query_preview ?? "—"}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
