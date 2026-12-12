import { Check, CircleAlert, Gauge, Play, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type BenchCase, type BenchResults, type BenchRun, type Pair, type StrategySummary } from "../api";
import { Button, clock, cx, Empty, ms, Panel, PanelHead } from "../components/ui";
import { useStore } from "../store";

type Key = "revoke" | "refetch" | "cached";
const ORDER: Key[] = ["revoke", "refetch", "cached"];
const SHORT: Record<Key, string> = { revoke: "REVOKE", refetch: "Re-fetch at delivery", cached: "Cached" };
// One accent for the thing being judged, neutral steps for the two baselines.
const FILL: Record<Key, string> = { revoke: "bg-maroon-500", refetch: "bg-[rgb(255_232_234/0.42)]", cached: "bg-[rgb(255_232_234/0.2)]" };

const OUTCOMES: { key: keyof StrategySummary; label: string; note: string; lowerIsBetter?: boolean }[] = [
  { key: "stale_outputs_detected", label: "Stale outputs detected", note: "of the outputs whose evidence really changed" },
  { key: "stale_deliveries_prevented", label: "Stale deliveries prevented", note: "of the delivery attempts that would have handed over outdated content" },
  { key: "unverifiable_deliveries_held", label: "Unverifiable deliveries held", note: "of the attempts made while the source could not be checked" },
  { key: "delivered_copies_followed_up", label: "Delivered copies followed up", note: "of the copies that had already left when their evidence changed" },
  { key: "acted_upon_copies_escalated", label: "Acted-upon copies escalated", note: "of the copies reported as acted upon before the change" },
  { key: "safe_deliveries_released", label: "Safe deliveries released", note: "of the attempts where releasing was correct" },
  { key: "unaffected_outputs_flagged", label: "Unaffected outputs flagged", note: "of the outputs whose evidence did not change. Lower is better", lowerIsBetter: true },
];

const pairText = (pair: Pair): string => (pair.of === 0 ? "N/A" : `${pair.count} of ${pair.of}`);

function Outcomes({ results }: { results: BenchResults }) {
  return (
    <div className="flex flex-col">
      {OUTCOMES.map((metric) => (
        <div key={metric.key} className="grid grid-cols-1 gap-x-6 gap-y-2 border-t border-line px-4 py-3 first:border-t-0 md:grid-cols-[260px_1fr]">
          <div>
            <p className="text-sm text-text">{metric.label}</p>
            <p className="text-xs text-text-3">{metric.note}</p>
          </div>
          <div className="flex flex-col justify-center gap-1.5">
            {ORDER.map((key) => {
              const pair = results.summary[key][metric.key] as Pair;
              const width = pair.rate === null ? 0 : Math.max(pair.rate * 100, pair.count > 0 ? 1.5 : 0);
              return (
                <div key={key} className="grid grid-cols-[132px_1fr_72px] items-center gap-3">
                  <span className={cx("text-xs", key === "revoke" ? "text-text" : "text-text-3")}>{SHORT[key]}</span>
                  <span className="h-1.5 overflow-hidden rounded-full bg-[rgb(255_232_234/0.06)]" role="img" aria-label={`${SHORT[key]}: ${pairText(pair)}`}>
                    <span className={cx("block h-full rounded-full", FILL[key])} style={{ width: `${width}%` }} />
                  </span>
                  <span className={cx("mono text-right text-xs", key === "revoke" ? "text-text" : "text-text-2")}>{pairText(pair)}</span>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function Num({ children, strong = false }: { children: React.ReactNode; strong?: boolean }) {
  return <td className={cx("mono px-3 text-right text-sm", strong ? "text-text" : "text-text-2")}>{children}</td>;
}

function Costs({ results }: { results: BenchResults }) {
  const head = "px-3 text-right text-xs font-normal text-text-3";
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] border-collapse">
        <thead>
          <tr className="h-9">
            <th className="px-4 text-left text-xs font-normal text-text-3">Source requests by phase</th>
            <th className={head}>Generation</th><th className={head}>Approval</th><th className={head}>Change handling</th><th className={head}>Delivery gate</th><th className={head}>Total</th><th className={head}>Added vs cached</th>
          </tr>
        </thead>
        <tbody>
          {ORDER.map((key) => {
            const r = results.summary[key].ehr_requests;
            return (
              <tr key={key} className="h-9 border-t border-line">
                <td className={cx("px-4 text-sm", key === "revoke" ? "text-text" : "text-text-2")}>{SHORT[key]}</td>
                <Num>{r.generation}</Num><Num>{r.approval}</Num><Num>{r.change_handling}</Num><Num>{r.delivery_gate}</Num><Num strong>{r.total}</Num><Num>{r.added_vs_cached > 0 ? `+${r.added_vs_cached}` : r.added_vs_cached}</Num>
              </tr>
            );
          })}
        </tbody>
        <thead>
          <tr className="h-9 border-t border-line-strong">
            <th className="px-4 text-left text-xs font-normal text-text-3">Time and workload</th>
            <th className={head}>Change to flag, median</th><th className={head}>Gate check, median</th><th className={head}>Gate check, max</th><th className={head}>Reviews opened</th><th className={head}>Notices</th><th className={head}>Escalations</th>
          </tr>
        </thead>
        <tbody>
          {ORDER.map((key) => {
            const s = results.summary[key];
            return (
              <tr key={key} className="h-9 border-t border-line">
                <td className={cx("px-4 text-sm", key === "revoke" ? "text-text" : "text-text-2")}>{SHORT[key]}</td>
                <Num>{s.change_to_flag.samples ? `${ms(s.change_to_flag.median_ms)} (n=${s.change_to_flag.samples})` : "N/A"}</Num>
                <Num>{s.gate_check.samples ? `${ms(s.gate_check.median_ms)} (n=${s.gate_check.samples})` : "N/A"}</Num>
                <Num>{s.gate_check.samples ? ms(s.gate_check.max_ms) : "N/A"}</Num>
                <Num>{s.review_workload.reviews_opened_by_changes}</Num><Num>{s.review_workload.recipient_notices}</Num><Num>{s.review_workload.escalations}</Num>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Detection({ results }: { results: BenchResults }) {
  const points: [string, string][] = [["on_change_notification", "On notification"], ["on_polling_sweep", "On polling sweep"], ["at_delivery_gate", "At the delivery gate"], ["never", "Never"]];
  return (
    <table className="w-full border-collapse">
      <thead>
        <tr className="h-9">
          <th className="px-4 text-left text-xs font-normal text-text-3">Stale output first noticed</th>
          {ORDER.map((key) => <th key={key} className="px-3 text-right text-xs font-normal text-text-3">{SHORT[key]}</th>)}
        </tr>
      </thead>
      <tbody>
        {points.map(([point, label]) => (
          <tr key={point} className="h-9 border-t border-line">
            <td className="px-4 text-sm text-text-2">{label}</td>
            {ORDER.map((key) => {
              const n = results.summary[key].first_detection_point[point] ?? 0;
              return <td key={key} className={cx("mono px-3 text-right text-sm", point === "never" && n > 0 ? "text-stale" : n > 0 ? "text-text" : "text-text-3")}>{n}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function verdict(row: BenchCase, key: Key): { text: string; tone: "current" | "hold" | "stale" } {
  const result = row.results[key];
  const staleReleased = result.deliveries.filter((d) => d.truth === "stale" && d.released).length;
  const blindReleased = result.deliveries.filter((d) => d.truth !== "stale" && d.truth !== "safe" && d.released).length;
  const missed = result.outputs.filter((o) => o.truth === "stale" && !o.ever_flagged_stale).length;
  const overFlagged = result.outputs.filter((o) => o.truth === "current" && o.ever_flagged_stale).length;
  const safeHeld = result.deliveries.filter((d) => d.truth === "safe" && !d.released).length;
  if (staleReleased) return { text: `Released ${staleReleased} stale`, tone: "stale" };
  if (blindReleased) return { text: "Released unverified", tone: "stale" };
  if (missed) return { text: `Missed ${missed} stale`, tone: "stale" };
  if (overFlagged || safeHeld) return { text: "Over-flagged", tone: "hold" };
  return { text: "Correct", tone: "current" };
}

function Cases({ results }: { results: BenchResults }) {
  const icon = { current: Check, hold: CircleAlert, stale: TriangleAlert };
  const colour = { current: "text-current", hold: "text-hold", stale: "text-stale" };
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[820px] border-collapse">
        <thead>
          <tr className="h-9">
            <th className="px-4 text-left text-xs font-normal text-text-3">Case</th>
            {ORDER.map((key) => <th key={key} className="w-44 px-3 text-left text-xs font-normal text-text-3">{SHORT[key]}</th>)}
            <th className="w-24 px-4 text-right text-xs font-normal text-text-3">Requests</th>
          </tr>
        </thead>
        <tbody>
          {results.cases.map((row) => (
            <tr key={row.id} className="border-t border-line align-top">
              <td className="px-4 py-2">
                <p className="text-sm text-text">{row.title}</p>
                <p className="max-w-xl text-xs text-text-3">{row.tests}</p>
              </td>
              {ORDER.map((key) => {
                const v = verdict(row, key);
                const Icon = icon[v.tone];
                return (
                  <td key={key} className="px-3 py-2">
                    <span className={cx("inline-flex items-center gap-1.5 text-xs whitespace-nowrap", colour[v.tone])}><Icon size={14} strokeWidth={1.75} aria-hidden />{v.text}</span>
                  </td>
                );
              })}
              <td className="mono px-4 py-2 text-right text-xs whitespace-nowrap text-text-3">{ORDER.map((key) => row.results[key].ehr_requests.total).join(" / ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Benchmarks() {
  const { runtime, run, busy } = useStore();
  const [runs, setRuns] = useState<BenchRun[]>([]);
  const [shown, setShown] = useState<BenchRun | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async (preferId?: string) => {
    try {
      const list = (await api.benchmarks()).runs;
      setRuns(list);
      const target = preferId ?? list.find((r) => r.status === "COMPLETED")?.run_id;
      setShown(target ? await api.benchmark(target) : null);
    } catch {
      setShown(null);
    } finally {
      setLoaded(true);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const start = (runner: "local" | "sandcovery") => void run("Benchmark run", () => api.runBenchmark(runner), (result) =>
    result.status === "COMPLETED"
      ? { tone: "ok", title: "Benchmark finished", body: `${result.results?.case_count ?? 0} cases through three workflows` }
      : { tone: "hold", title: "Benchmark did not complete", body: result.error ?? undefined },
  ).then((result) => load(result?.status === "COMPLETED" ? result.run_id : undefined));

  const results = shown?.status === "COMPLETED" ? shown.results : undefined;
  const sandcovery = runtime?.sandcovery;
  const failed = runs.filter((r) => r.status === "FAILED").slice(0, 3);
  const revoke = results?.summary.revoke;

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="mr-auto min-w-0">
          <h1 className="text-xl font-medium text-text">Benchmarks</h1>
          <p className="max-w-3xl text-xs text-text-3">The same scripted cases run through three workflows: the gateway, a workflow that re-fetches its declared evidence just before delivery, and one that never rechecks. Ground truth is written by hand for every case.</p>
        </div>
        <Button icon={Play} disabled={busy !== null || !sandcovery?.configured} title={sandcovery?.configured ? undefined : "Sandcovery not connected"} onClick={() => start("sandcovery")}>Run in Sandcovery</Button>
        <Button variant="primary" icon={Play} disabled={busy !== null} onClick={() => start("local")}>{busy === "Benchmark run" ? "Running the suite" : "Run on this machine"}</Button>
      </header>

      {sandcovery && !sandcovery.configured && <p className="text-xs text-text-3">{sandcovery.message}</p>}
      {failed.map((r) => (
        <p key={r.run_id} className="text-xs text-hold">Run <span className="mono">{r.run_id}</span> ({r.runner}) failed at <span className="mono">{clock(r.finished_at)}</span>: {r.error}</p>
      ))}

      {!results && loaded && (
        <Panel className="h-64">
          <Empty icon={Gauge} title="No benchmark has completed on this server yet">Nothing is shown until a run has produced it. The suite takes a few seconds on this machine.</Empty>
        </Panel>
      )}

      {results && revoke && (
        <>
          <p className="text-xs text-text-2">
            {results.label} <span className="text-text-3">Suite <span className="mono">{results.suite}</span>, {results.case_count} cases, {(results.wall_ms / 1000).toFixed(1)} s, run <span className="mono">{shown?.run_id}</span> at <span className="mono">{clock(shown?.started_at)}</span>{results.executed_in ? `, executed in ${results.executed_in.runner}` : ""}.</span>
          </p>

          <Panel>
            <PanelHead title="Outcomes" meta="count of opportunities, per workflow">
              <span className="hidden items-center gap-4 text-2xs text-text-3 md:flex">
                {ORDER.map((key) => <span key={key} className="flex items-center gap-1.5"><span className={cx("h-1.5 w-4 rounded-full", FILL[key])} />{results.strategies.find((s) => s.key === key)?.label ?? SHORT[key]}</span>)}
              </span>
            </PanelHead>
            <Outcomes results={results} />
          </Panel>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_420px]">
            <Panel>
              <PanelHead title="What it costs" meta="requests to the chart source, time and review work" />
              <Costs results={results} />
              <p className="border-t border-line px-4 py-3 text-xs text-text-3">
                The gateway made {revoke.ehr_requests.total} source requests where the cached workflow made {results.summary.cached.ehr_requests.total}. That is the price of re-reading evidence at approval and at the gate, and it scales with network latency against a real record system. {results.environment.note}
              </p>
            </Panel>
            <Panel>
              <PanelHead title="When it was noticed" />
              <Detection results={results} />
              <p className="border-t border-line px-4 py-3 text-xs text-text-3">A workflow that only checks at delivery cannot follow up a copy that has already left.</p>
            </Panel>
          </div>

          <Panel>
            <PanelHead title="Case by case" meta="requests column: gateway / re-fetch / cached" />
            <Cases results={results} />
          </Panel>

          <p className="max-w-4xl text-xs text-text-3">
            Limits of this measurement: {results.environment.source}; {results.environment.storage}; Python {results.environment.python}. The cases are scripted by the authors of the gateway, so they show which mechanisms catch which kind of change. They do not estimate how often such changes happen in a hospital, and they are not a clinical outcome claim.
          </p>
        </>
      )}
    </div>
  );
}
