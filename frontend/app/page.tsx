"use client";

import { useEffect, useState } from "react";
import { API_BASE, getMetrics, type Metrics } from "@/lib/api";

function MetricCard({
  title,
  value,
  subtitle,
}: {
  title: string;
  value: string | number;
  subtitle?: string;
}) {
  return (
    <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6 shadow-sm">
      <p className="text-sm font-medium text-zinc-500">{title}</p>
      <p className="mt-2 text-3xl font-semibold tracking-tight text-white">{value}</p>
      {subtitle ? (
        <p className="mt-1 text-xs text-zinc-600">{subtitle}</p>
      ) : null}
    </div>
  );
}

export default function DashboardPage() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getMetrics()
      .then(setMetrics)
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white">Dashboard</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Overview of incidents, feedback, and indexed logs.
      </p>

      {error ? (
        <div className="mt-6 rounded-lg border border-red-900/50 bg-red-950/30 px-4 py-3 text-sm text-red-400">
          Could not load metrics. Is the API running at{" "}
          <code className="rounded bg-zinc-800 px-1">{API_BASE}</code>?{" "}
          {error}
        </div>
      ) : null}

      <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          title="Total incidents"
          value={metrics?.total_incidents ?? "—"}
          subtitle="Recorded analyses"
        />
        <MetricCard
          title="Last 7 days"
          value={metrics?.incidents_last_7_days ?? "—"}
          subtitle="Recent activity"
        />
        <MetricCard
          title="Positive feedback"
          value={metrics?.feedback_up ?? "—"}
          subtitle="Thumbs up"
        />
        <MetricCard
          title="Log files indexed"
          value={metrics?.log_files_indexed ?? "—"}
          subtitle="Under data/logs"
        />
      </div>

      {metrics?.langfuse?.configured ? (
        <div className="mt-8">
          <h2 className="text-sm font-medium text-zinc-400">LangFuse traces</h2>
          <div className="mt-3 grid gap-4 sm:grid-cols-2">
            <MetricCard
              title="Total traces (project)"
              value={metrics.langfuse.total_traces ?? "—"}
              subtitle="From LangFuse API"
            />
            <MetricCard
              title="Traces (last 7 days)"
              value={metrics.langfuse.traces_last_7_days ?? "—"}
              subtitle="Filtered by timestamp"
            />
          </div>
          {metrics.langfuse.error ? (
            <p className="mt-2 text-xs text-amber-500/90">
              LangFuse stats error: {metrics.langfuse.error}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
