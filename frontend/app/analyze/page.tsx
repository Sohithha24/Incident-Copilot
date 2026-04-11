"use client";

import { useEffect, useMemo, useState, type DragEvent } from "react";
import { analyzeLog, type AnalyzeResponse } from "@/lib/api";
import jsPDF from "jspdf";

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

type ProgressStep = {
  id: number;
  label: string;
};

const STEPS: ProgressStep[] = [
  { id: 1, label: "Running triage agent..." },
  { id: 2, label: "Analyzing root cause..." },
  { id: 3, label: "Generating fix recommendations..." },
  { id: 4, label: "Writing postmortem..." },
];

export default function AnalyzePage() {
  const [logText, setLogText] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);
  const [activeStep, setActiveStep] = useState<number>(1);
  const [dragOver, setDragOver] = useState(false);
  const [largeFileNotice, setLargeFileNotice] = useState(false);
  const [startedAtMs, setStartedAtMs] = useState<number | null>(null);
  const [stepStartedAtMs, setStepStartedAtMs] = useState<number | null>(null);
  const [nowMs, setNowMs] = useState<number>(Date.now());

  async function onAnalyze() {
    setError(null);
    setResult(null);
    if (!logText.trim()) {
      setError("Paste or type log text first.");
      return;
    }
    setLoading(true);
    setActiveStep(1);
    const started = Date.now();
    setStartedAtMs(started);
    setStepStartedAtMs(started);
    let stopped = false;
    const timer = window.setInterval(() => {
      setActiveStep((prev) => {
        if (stopped) return prev;
        if (prev < STEPS.length) {
          setStepStartedAtMs(Date.now());
          return prev + 1;
        }
        return prev;
      });
    }, 2200);
    try {
      const data = await analyzeLog(logText);
      stopped = true;
      setActiveStep(STEPS.length);
      setResult(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      window.clearInterval(timer);
      setLoading(false);
    }
  }

  const progress = useMemo(
    () =>
      STEPS.map((step) => ({
        ...step,
        done: loading ? step.id < activeStep : result ? true : false,
        active: loading && step.id === activeStep,
      })),
    [activeStep, loading, result],
  );

  useEffect(() => {
    if (!loading) return;
    const t = window.setInterval(() => setNowMs(Date.now()), 250);
    return () => window.clearInterval(t);
  }, [loading]);

  const totalElapsedSeconds = startedAtMs ? Math.max(0, (nowMs - startedAtMs) / 1000) : 0;
  const stepElapsedSeconds = stepStartedAtMs ? Math.max(0, (nowMs - stepStartedAtMs) / 1000) : 0;

  async function handleSelectedFile(file: File) {
    const name = file.name.toLowerCase();
    if (!(name.endsWith(".log") || name.endsWith(".txt"))) {
      setError("Only .log and .txt files are supported.");
      return;
    }
    try {
      const text = await file.text();
      const trimmed = text.trim();
      const lines = trimmed.split("\n");
      if (lines.length > 100) {
        setLogText(lines.slice(0, 100).join("\n"));
        setLargeFileNotice(true);
      } else {
        setLogText(trimmed);
        setLargeFileNotice(false);
      }
      setError(null);
    } catch {
      setError("Could not read file contents.");
    }
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (!file) return;
    void handleSelectedFile(file);
  }

  function downloadPostmortemPdf() {
    if (!result) return;
    const doc = new jsPDF({ unit: "pt", format: "a4" });
    const left = 40;
    const pageWidth = doc.internal.pageSize.getWidth();
    const maxWidth = pageWidth - left * 2;
    let y = 48;

    const addHeading = (text: string) => {
      if (y > 760) {
        doc.addPage();
        y = 48;
      }
      doc.setFont("helvetica", "bold");
      doc.setFontSize(12);
      doc.text(text, left, y);
      y += 18;
    };
    const addBody = (text: string) => {
      const body = text?.trim() || "—";
      doc.setFont("helvetica", "normal");
      doc.setFontSize(10);
      const lines = doc.splitTextToSize(body, maxWidth);
      if (y + lines.length * 13 > 790) {
        doc.addPage();
        y = 48;
      }
      doc.text(lines, left, y);
      y += lines.length * 13 + 10;
    };
    const addList = (items?: string[]) => {
      if (!items?.length) {
        addBody("—");
        return;
      }
      addBody(items.map((x) => `• ${x}`).join("\n"));
    };

    doc.setFont("helvetica", "bold");
    doc.setFontSize(18);
    doc.text("Incident Copilot - Postmortem Report", left, y);
    y += 28;
    addBody(`Incident ID: ${result.incident_id}\nTimestamp: ${result.timestamp ?? new Date().toISOString()}`);
    addBody(`Triage severity: ${result.triage?.severity ?? "P2"}`);

    addHeading("Original Log");
    addBody(logText);

    addHeading("Root Cause");
    addBody(`${result.root_cause?.summary ?? ""}\n\nHypothesis: ${result.root_cause?.hypothesis ?? ""}`);

    addHeading("Fix Recommendations - Immediate");
    addList(result.fix_steps?.immediate);
    addHeading("Fix Recommendations - Short Term");
    addList(result.fix_steps?.short_term);
    addHeading("Fix Recommendations - Long Term");
    addList(result.fix_steps?.long_term);

    addHeading("Postmortem");
    addBody(
      `${result.postmortem?.summary ?? ""}\n\nImpact: ${result.postmortem?.impact ?? "—"}\n\nDetection gaps:\n${
        (result.postmortem?.detection_gaps ?? []).map((x) => `- ${x}`).join("\n") || "—"
      }\n\nPrevention actions:\n${
        (result.postmortem?.prevention_actions ?? []).map((x) => `- ${x}`).join("\n") || "—"
      }`,
    );

    addHeading("RAG Matches");
    addBody(
      result.rag_matches
        .map((m) => `${m.source_path} (score ${m.score}, lines ${m.start_line}-${m.end_line})`)
        .join("\n"),
    );
    doc.save(`incident-postmortem-${result.incident_id.slice(0, 8)}.pdf`);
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
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={onDrop}
          className={`rounded-lg border border-dashed p-3 transition ${
            dragOver ? "border-emerald-500 bg-emerald-500/10" : "border-zinc-700 bg-zinc-950/30"
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-zinc-400">
              Drag and drop a <code>.log</code> or <code>.txt</code> file here, or choose one.
            </p>
            <label className="cursor-pointer rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800">
              Choose file
              <input
                type="file"
                accept=".log,.txt,text/plain"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  void handleSelectedFile(file);
                  e.currentTarget.value = "";
                }}
              />
            </label>
          </div>
        </div>
        {largeFileNotice ? (
          <p className="text-xs text-amber-300/90">
            Large file detected - analyzing first 100 lines for optimal performance
          </p>
        ) : null}
        <textarea
          value={logText}
          onChange={(e) => {
            setLogText(e.target.value);
            const n = e.target.value.split("\n").length;
            if (n <= 100) setLargeFileNotice(false);
          }}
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

      {loading ? (
        <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
          <h3 className="text-sm font-medium text-zinc-300">Analysis progress</h3>
          <div className="mt-2 flex flex-wrap gap-4 text-xs text-zinc-500">
            <p>
              Total elapsed: <span className="font-medium text-zinc-300">{totalElapsedSeconds.toFixed(1)}s</span>
            </p>
            <p>
              Current step: <span className="font-medium text-zinc-300">{stepElapsedSeconds.toFixed(1)}s</span>
            </p>
          </div>
          <ul className="mt-4 space-y-3">
            {progress.map((step) => (
              <li key={step.id} className="flex items-center gap-3 text-sm">
                <span
                  className={`inline-flex h-5 w-5 items-center justify-center rounded-full border ${
                    step.done
                      ? "border-emerald-500 bg-emerald-500/20 text-emerald-400"
                      : step.active
                        ? "border-emerald-500 text-emerald-400"
                        : "border-zinc-700 text-zinc-500"
                  }`}
                >
                  {step.done ? (
                    "✓"
                  ) : step.active ? (
                    <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-emerald-400 border-t-transparent" />
                  ) : (
                    "•"
                  )}
                </span>
                <span className={step.done || step.active ? "text-zinc-200" : "text-zinc-500"}>
                  {step.label}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {error ? (
        <div className="mt-6 rounded-lg border border-red-900/50 bg-red-950/30 px-4 py-3 text-sm text-red-400">
          {error}
        </div>
      ) : null}

      {result ? (
        <div className="mt-10 space-y-8">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-zinc-600">
              Incident ID: {result.incident_id}
              {result.timestamp ? ` · ${result.timestamp}` : ""}
            </p>
            <button
              type="button"
              onClick={downloadPostmortemPdf}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-4 py-2 text-sm font-medium text-zinc-200 hover:bg-zinc-800"
            >
              Download Postmortem
            </button>
          </div>

          <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
            <h2 className="text-sm font-medium text-zinc-400">Analysis stats</h2>
            <dl className="mt-3 grid gap-2 text-sm md:grid-cols-2">
              <div className="flex justify-between">
                <dt className="text-zinc-500">Total tokens</dt>
                <dd className="text-zinc-200">{result.usage?.total_tokens ?? "—"}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-zinc-500">Estimated cost</dt>
                <dd className="text-zinc-200">
                  {result.usage?.estimated_cost_usd != null
                    ? `$${result.usage.estimated_cost_usd.toFixed(6)}`
                    : "—"}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-zinc-500">Analysis time</dt>
                <dd className="text-zinc-200">
                  {result.analysis_time_s != null ? `${result.analysis_time_s}s` : "—"}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-zinc-500">Model</dt>
                <dd className="text-zinc-200">{result.usage?.model ?? "Claude Sonnet"}</dd>
              </div>
            </dl>
          </section>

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
