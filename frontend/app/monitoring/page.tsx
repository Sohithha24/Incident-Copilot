"use client";

import { useEffect, useState } from "react";
import {
  API_BASE,
  getHealth,
  getMetrics,
  type Metrics,
} from "@/lib/api";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

const chartTooltip = {
  contentStyle: {
    background: "#18181b",
    border: "1px solid #3f3f46",
    borderRadius: 8,
  },
  labelStyle: { color: "#a1a1aa" },
  itemStyle: { color: "#e4e4e7" },
};

function formatDayLabel(isoDay: string) {
  const d = new Date(`${isoDay}T12:00:00Z`);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export default function MonitoringPage() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [health, setHealth] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [apiLatencyMs, setApiLatencyMs] = useState<number | null>(null);

  useEffect(() => {
    Promise.all([getMetrics(), getHealth()])
      .then(([m, h]) => {
        setMetrics(m);
        setHealth(h.status);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function ping() {
      try {
        const t0 = performance.now();
        await getHealth();
        if (!cancelled) {
          setApiLatencyMs(Math.round(performance.now() - t0));
        }
      } catch {
        if (!cancelled) setApiLatencyMs(null);
      }
    }
    ping();
    const id = setInterval(ping, 3000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  useEffect(() => {
    const id = setInterval(() => {
      getMetrics()
        .then(setMetrics)
        .catch(() => {});
    }, 60000);
    return () => clearInterval(id);
  }, []);

  const costFormatted =
    metrics?.langfuse.total_cost_usd != null
      ? new Intl.NumberFormat(undefined, {
          style: "currency",
          currency: "USD",
          minimumFractionDigits: 2,
          maximumFractionDigits: 4,
        }).format(metrics.langfuse.total_cost_usd)
      : null;

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white">Monitoring</h1>
      <p className="mt-1 text-sm text-zinc-500">
        API health, incident trends, error mix, Langfuse spend, and live API latency.
      </p>

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
          <h2 className="text-sm font-medium text-zinc-400">API</h2>
          <p className="mt-2 text-sm text-zinc-500">
            Base URL: <code className="text-emerald-500/80">{API_BASE}</code>
          </p>
          {error ? (
            <p className="mt-3 text-sm text-red-400">{error}</p>
          ) : (
            <p className="mt-3 text-lg font-medium text-white">
              Status:{" "}
              <span
                className={
                  health === "ok" ? "text-emerald-400" : "text-amber-400"
                }
              >
                {health ?? "…"}
              </span>
            </p>
          )}
        </div>

        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
          <h2 className="text-sm font-medium text-zinc-400">Snapshot</h2>
          <dl className="mt-4 space-y-2 text-sm">
            <div className="flex justify-between">
              <dt className="text-zinc-500">Total incidents</dt>
              <dd className="text-zinc-200">{metrics?.total_incidents ?? "—"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-zinc-500">Feedback (up / down)</dt>
              <dd className="text-zinc-200">
                {metrics ? `${metrics.feedback_up} / ${metrics.feedback_down}` : "—"}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-zinc-500">Indexed log files</dt>
              <dd className="text-zinc-200">{metrics?.log_files_indexed ?? "—"}</dd>
            </div>
            {metrics?.langfuse?.configured ? (
              <>
                <div className="flex justify-between border-t border-zinc-800 pt-2">
                  <dt className="text-zinc-500">LangFuse traces (total)</dt>
                  <dd className="text-zinc-200">
                    {metrics.langfuse.total_traces ?? "—"}
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-zinc-500">LangFuse traces (7d)</dt>
                  <dd className="text-zinc-200">
                    {metrics.langfuse.traces_last_7_days ?? "—"}
                  </dd>
                </div>
              </>
            ) : null}
            {metrics?.langfuse?.error ? (
              <p className="text-xs text-amber-500/90">{metrics.langfuse.error}</p>
            ) : null}
          </dl>
        </div>

        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6 lg:col-span-1">
          <h2 className="text-sm font-medium text-zinc-400">Live API latency</h2>
          <p className="mt-1 text-xs text-zinc-600">
            Round-trip to <code className="text-zinc-500">/health</code> every 3s from your browser.
          </p>
          <p className="mt-4 text-4xl font-semibold tabular-nums text-emerald-400">
            {apiLatencyMs != null ? `${apiLatencyMs}` : "—"}
            <span className="ml-1 text-lg font-normal text-zinc-500">ms</span>
          </p>
          {metrics?.langfuse?.configured &&
          metrics.langfuse.avg_generation_latency_ms != null ? (
            <p className="mt-4 text-xs text-zinc-500">
              Langfuse avg generation latency (observations, trailing year):{" "}
              <span className="font-medium text-zinc-300">
                {Math.round(metrics.langfuse.avg_generation_latency_ms)} ms
              </span>
            </p>
          ) : null}
        </div>

        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6 lg:col-span-1">
          <h2 className="text-sm font-medium text-zinc-400">Langfuse LLM spend</h2>
          <p className="mt-1 text-xs text-zinc-600">
            Total observation cost (USD) from Langfuse Metrics API (last 365 days).
          </p>
          {!metrics?.langfuse?.configured ? (
            <p className="mt-4 text-sm text-zinc-500">
              Langfuse keys not configured; cost is unavailable.
            </p>
          ) : (
            <>
              <p className="mt-4 text-3xl font-semibold tabular-nums text-white">
                {costFormatted ?? "—"}
              </p>
              {metrics.langfuse.usage_metrics_error ? (
                <p className="mt-2 text-xs text-amber-500/90">
                  {metrics.langfuse.usage_metrics_error}
                </p>
              ) : costFormatted == null ? (
                <p className="mt-2 text-xs text-zinc-500">
                  No cost data yet, or your Langfuse deployment does not expose the v2 metrics
                  endpoint.
                </p>
              ) : null}
            </>
          )}
        </div>
      </div>

      <div className="mt-8 space-y-8">
        <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
          <h2 className="text-lg font-semibold text-white">Incidents per day</h2>
          <p className="mt-1 text-sm text-zinc-500">Last 30 days (from stored incident history).</p>
          <div className="mt-6 h-[300px] w-full min-w-0">
            {metrics?.incidents_per_day?.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={metrics.incidents_per_day} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                  <CartesianGrid stroke="#27272a" vertical={false} />
                  <XAxis
                    dataKey="day"
                    tick={{ fill: "#71717a", fontSize: 11 }}
                    tickLine={false}
                    axisLine={{ stroke: "#3f3f46" }}
                    tickFormatter={formatDayLabel}
                    minTickGap={24}
                  />
                  <YAxis
                    tick={{ fill: "#71717a", fontSize: 11 }}
                    tickLine={false}
                    axisLine={{ stroke: "#3f3f46" }}
                    allowDecimals={false}
                    width={36}
                  />
                  <Tooltip {...chartTooltip} labelFormatter={(v) => formatDayLabel(String(v))} />
                  <Line
                    type="monotone"
                    dataKey="count"
                    name="Incidents"
                    stroke="#34d399"
                    strokeWidth={2}
                    dot={{ r: 3, fill: "#34d399", strokeWidth: 0 }}
                    activeDot={{ r: 5 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <p className="flex h-full items-center justify-center text-sm text-zinc-500">
                No incident history yet.
              </p>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
          <h2 className="text-lg font-semibold text-white">Most common error types</h2>
          <p className="mt-1 text-sm text-zinc-500">
            Heuristic labels from incident log text and root-cause summaries.
          </p>
          <div className="mt-6 h-[320px] w-full min-w-0">
            {metrics?.error_types?.some((e) => e.count > 0) ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={metrics.error_types.filter((e) => e.count > 0)}
                  layout="vertical"
                  margin={{ top: 8, right: 24, left: 8, bottom: 8 }}
                >
                  <CartesianGrid stroke="#27272a" horizontal={false} />
                  <XAxis
                    type="number"
                    tick={{ fill: "#71717a", fontSize: 11 }}
                    tickLine={false}
                    axisLine={{ stroke: "#3f3f46" }}
                    allowDecimals={false}
                  />
                  <YAxis
                    type="category"
                    dataKey="name"
                    width={120}
                    tick={{ fill: "#a1a1aa", fontSize: 11 }}
                    tickLine={false}
                    axisLine={{ stroke: "#3f3f46" }}
                  />
                  <Tooltip {...chartTooltip} />
                  <Bar dataKey="count" name="Incidents" fill="#10b981" radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <p className="flex h-full items-center justify-center text-sm text-zinc-500">
                No classified incidents yet.
              </p>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
