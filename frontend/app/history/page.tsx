"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getIncidents, type IncidentRecord } from "@/lib/api";

export default function HistoryPage() {
  const router = useRouter();
  const [rows, setRows] = useState<IncidentRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [keyword, setKeyword] = useState("");
  const [severity, setSeverity] = useState<"ALL" | "P0" | "P1" | "P2">("ALL");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");

  useEffect(() => {
    getIncidents()
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);

  const filteredRows = rows.filter((r) => {
    const analysis = (r.analysis ?? {}) as Record<string, unknown>;
    const triage = (analysis.triage ?? {}) as Record<string, unknown>;
    const rootCause = (analysis.root_cause ?? {}) as Record<string, unknown>;
    const sev = String(triage.severity ?? "P2").toUpperCase();
    const ts = String(r.timestamp ?? "");
    const day = ts ? ts.slice(0, 10) : "";

    if (severity !== "ALL" && sev !== severity) return false;
    if (fromDate && day && day < fromDate) return false;
    if (toDate && day && day > toDate) return false;

    if (!keyword.trim()) return true;
    const q = keyword.toLowerCase();
    const haystack = `${r.query_preview ?? ""} ${rootCause.summary ?? ""} ${rootCause.hypothesis ?? ""}`.toLowerCase();
    return haystack.includes(q);
  });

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

      <div className="mt-6 grid gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 md:grid-cols-4">
        <input
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          placeholder="Search root cause keyword..."
          className="rounded-md border border-zinc-700 bg-zinc-950/50 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-emerald-600/50 focus:outline-none"
        />
        <div className="flex gap-2 md:col-span-2">
          {(["ALL", "P0", "P1", "P2"] as const).map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => setSeverity(s)}
              className={`rounded-md px-3 py-2 text-xs font-medium ${
                severity === s
                  ? "bg-emerald-600 text-white"
                  : "border border-zinc-700 bg-zinc-950/50 text-zinc-300 hover:bg-zinc-800"
              }`}
            >
              {s}
            </button>
          ))}
        </div>
        <div className="flex gap-2">
          <input
            type="date"
            value={fromDate}
            onChange={(e) => setFromDate(e.target.value)}
            className="w-full rounded-md border border-zinc-700 bg-zinc-950/50 px-2 py-2 text-xs text-zinc-200"
          />
          <input
            type="date"
            value={toDate}
            onChange={(e) => setToDate(e.target.value)}
            className="w-full rounded-md border border-zinc-700 bg-zinc-950/50 px-2 py-2 text-xs text-zinc-200"
          />
        </div>
      </div>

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
            {filteredRows.length === 0 && !error ? (
              <tr>
                <td colSpan={3} className="px-4 py-8 text-center text-zinc-500">
                  No incidents match the current filters.
                </td>
              </tr>
            ) : (
              filteredRows.map((r) => (
                <tr
                  key={r.id}
                  onClick={() => router.push(`/history/${encodeURIComponent(r.id)}`)}
                  className="cursor-pointer bg-zinc-950/40 hover:bg-zinc-900/30"
                >
                  <td className="px-4 py-3 font-mono text-xs text-zinc-500">{r.id.slice(0, 12)}…</td>
                  <td className="px-4 py-3 text-zinc-400">{r.timestamp ?? "—"}</td>
                  <td className="max-w-md truncate px-4 py-3 text-zinc-300">{r.query_preview ?? "—"}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
