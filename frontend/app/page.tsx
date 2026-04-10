"use client";

import { useEffect, useState } from "react";
import { API_BASE, getMetrics, type Metrics } from "@/lib/api";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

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

      <section className="mt-8 rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
        <h2 className="text-sm font-medium text-zinc-400">Severity breakdown</h2>
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-red-900/50 bg-red-950/20 px-4 py-3">
            <p className="text-xs uppercase tracking-wide text-red-300">P0 incidents</p>
            <p className="mt-1 text-2xl font-semibold text-red-400">
              {metrics?.severity_counts?.P0 ?? 0}
            </p>
          </div>
          <div className="rounded-lg border border-amber-900/50 bg-amber-950/20 px-4 py-3">
            <p className="text-xs uppercase tracking-wide text-amber-300">P1 incidents</p>
            <p className="mt-1 text-2xl font-semibold text-amber-400">
              {metrics?.severity_counts?.P1 ?? 0}
            </p>
          </div>
          <div className="rounded-lg border border-blue-900/50 bg-blue-950/20 px-4 py-3">
            <p className="text-xs uppercase tracking-wide text-blue-300">P2 incidents</p>
            <p className="mt-1 text-2xl font-semibold text-blue-400">
              {metrics?.severity_counts?.P2 ?? 0}
            </p>
          </div>
        </div>

        <div className="mt-6 h-[280px] w-full">
          {metrics?.severity_over_time?.length ? (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={metrics.severity_over_time} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="#27272a" vertical={false} />
                <XAxis
                  dataKey="day"
                  tick={{ fill: "#71717a", fontSize: 11 }}
                  tickLine={false}
                  axisLine={{ stroke: "#3f3f46" }}
                  minTickGap={24}
                />
                <YAxis
                  tick={{ fill: "#71717a", fontSize: 11 }}
                  tickLine={false}
                  axisLine={{ stroke: "#3f3f46" }}
                  allowDecimals={false}
                  width={36}
                />
                <Tooltip
                  contentStyle={{
                    background: "#18181b",
                    border: "1px solid #3f3f46",
                    borderRadius: 8,
                  }}
                  labelStyle={{ color: "#a1a1aa" }}
                  itemStyle={{ color: "#e4e4e7" }}
                />
                <Bar dataKey="P0" stackId="sev" fill="#ef4444" />
                <Bar dataKey="P1" stackId="sev" fill="#f59e0b" />
                <Bar dataKey="P2" stackId="sev" fill="#3b82f6" />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <p className="flex h-full items-center justify-center text-sm text-zinc-500">
              No severity data yet.
            </p>
          )}
        </div>
      </section>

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
