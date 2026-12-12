import { Check, CircleAlert, Gauge, Play, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, type BenchCase, type BenchResults, type BenchRun, type Pair, type StrategySummary } from "../api";
import { Button, clock, cx, Empty, ms, Segmented } from "../components/ui";
import { useStore } from "../store";

type Key = "revoke" | "refetch" | "cached";
const ORDER: Key[] = ["revoke", "refetch", "cached"];
const SHORT: Record<Key, string> = { revoke: "REVOKE", refetch: "Re-fetch at delivery", cached: "Cached" };
// One accent for the thing being judged, neutral steps for the two baselines.
const FILL: Record<Key, string> = { revoke: "bg-maroon-600", refetch: "bg-[rgb(74_20_30/0.36)]", cached: "bg-[rgb(74_20_30/0.18)]" };

const OUTCOMES: { key: keyof StrategySummary; label: string; note: string }[] = [
  { key: "stale_deliveries_prevented", label: "Stale deliveries prevented", note: "Of the delivery attempts that would have handed over outdated content" },
  { key: "stale_outputs_detected", label: "Stale outputs detected", note: "Of the outputs whose evidence really changed" },
  { key: "delivered_copies_followed_up", label: "Delivered copies followed up", note: "Of the copies that had already left when their evidence changed" },
  { key: "acted_upon_copies_escalated", label: "Acted-upon copies escalated", note: "Of the copies reported as acted upon before the change" },
  { key: "unverifiable_deliveries_held", label: "Unverifiable deliveries held", note: "Of the attempts made while the source could not be checked" },
  { key: "safe_deliveries_released", label: "Safe deliveries released", note: "Of the attempts where releasing was correct" },
  { key: "unaffected_outputs_flagged", label: "Unaffected outputs flagged", note: "Of the outputs whose evidence did not change. Lower is better" },
];

const pairText = (pair: Pair): string => (pair.of === 0 ? "N/A" : `${pair.count} of ${pair.of}`);

function Outcomes({ results }: { results: BenchResults }) {
  return (
    <div className="grid grid-cols-1 gap-x-12 px-6 pb-4 xl:grid-cols-2">
      {OUTCOMES.map((metric, index) => (
        <div key={metric.key} className={cx("rise border-t border-line py-4", index === 0 && "border-t-0", index === 1 && "xl:border-t-0")} style={{ animationDelay: `${index * 50}ms` }} title={metric.note}>
          <p className="mb-2 flex items-baseline justify-between gap-3 text-sm font-medium text-text">
            {metric.label}
            {metric.key === "unaffected_outputs_flagged" && <span className="text-2xs font-normal text-text-3">lower is better</span>}
          </p>
          <div className="flex flex-col gap-2">
            {ORDER.map((key) => {
              const pair = results.summary[key][metric.key] as Pair;
              const width = pair.rate === null ? 0 : Math.max(pair.rate * 100, pair.count > 0 ? 1.5 : 0);
              return (
                <div key={key} className="grid grid-cols-[136px_1fr_64px] items-center gap-3">
                  <span className={cx("text-xs", key === "revoke" ? "font-medium text-text" : "text-text-3")}>{SHORT[key]}</span>
                  <span className="h-2 overflow-hidden rounded-full bg-wash-2" role="img" aria-label={`${SHORT[key]}: ${pairText(pair)}`}>
                    <span className={cx("block h-full rounded-full", FILL[key])} style={{ width: `${width}%` }} />
                  </span>
                  <span className={cx("mono text-right text-xs", key === "revoke" ? "font-medium text-text" : "text-text-2")}>{pairText(pair)}</span>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function Num({ children, strong = false }: { children: ReactNode; strong?: boolean }) {
  return <td className={cx("mono px-3 text-right text-sm", strong ? "font-medium text-text" : "text-text-2")}>{children}</td>;
}
const HEAD = "px-3 text-right text-xs font-normal text-text-3";
const name = (key: Key) => <td className={cx("px-6 text-sm", key === "revoke" ? "font-medium text-text" : "text-text-2")}>{SHORT[key]}</td>;

function Costs({ results }: { results: BenchResults }) {
  const points: [string, string][] = [["on_change_notification", "Notification"], ["on_polling_sweep", "Sweep"], ["at_delivery_gate", "At the gate"], ["never", "Never"]];
  return (
    <div className="overflow-x-auto pb-2">
      <table className="w-full min-w-[760px] border-collapse">
        <thead>
          <tr className="h-9">
            <th className="px-6 text-left text-xs font-normal text-text-3">Source requests</th>
            <th className={HEAD}>Generation</th><th className={HEAD}>Approval</th><th className={HEAD}>Change handling</th><th className={HEAD}>Delivery gate</th><th className={HEAD}>Total</th><th className={cx(HEAD, "pr-6")}>Added vs cached</th>
          </tr>
        </thead>
        <tbody>
          {ORDER.map((key) => {
            const r = results.summary[key].ehr_requests;
            return (
              <tr key={key} className="h-10 border-t border-line">
                {name(key)}
                <Num>{r.generation}</Num><Num>{r.approval}</Num><Num>{r.change_handling}</Num><Num>{r.delivery_gate}</Num><Num strong>{r.total}</Num>
                <td className="mono px-3 pr-6 text-right text-sm text-text-2">{r.added_vs_cached > 0 ? `+${r.added_vs_cached}` : r.added_vs_cached}</td>
              </tr>
            );
          })}
        </tbody>
        <thead>
          <tr className="h-12 align-bottom">
            <th className="px-6 pb-2 text-left text-xs font-normal text-text-3">Time and review work</th>
            <th className={cx(HEAD, "pb-2")}>Change to flag</th><th className={cx(HEAD, "pb-2")}>Gate check</th><th className={cx(HEAD, "pb-2")}>Gate check, max</th><th className={cx(HEAD, "pb-2")}>Reviews opened</th><th className={cx(HEAD, "pb-2")}>Notices</th><th className={cx(HEAD, "pr-6 pb-2")}>Escalations</th>
          </tr>
        </thead>
        <tbody>
          {ORDER.map((key) => {
            const s = results.summary[key];
            return (
              <tr key={key} className="h-10 border-t border-line">
                {name(key)}
                <Num>{s.change_to_flag.samples ? `${ms(s.change_to_flag.median_ms)} (n=${s.change_to_flag.samples})` : "N/A"}</Num>
                <Num>{s.gate_check.samples ? `${ms(s.gate_check.median_ms)} (n=${s.gate_check.samples})` : "N/A"}</Num>
                <Num>{s.gate_check.samples ? ms(s.gate_check.max_ms) : "N/A"}</Num>
                <Num>{s.review_workload.reviews_opened_by_changes}</Num><Num>{s.review_workload.recipient_notices}</Num>
                <td className="mono px-3 pr-6 text-right text-sm text-text-2">{s.review_workload.escalations}</td>
              </tr>
            );
          })}
        </tbody>
        <thead>
          <tr className="h-12 align-bottom">
            <th className="px-6 pb-2 text-left text-xs font-normal text-text-3">Stale output first noticed</th>
            {points.map(([point, label]) => <th key={point} className={cx(HEAD, "pb-2")}>{label}</th>)}
            <th colSpan={2} />
          </tr>
        </thead>
        <tbody>
          {ORDER.map((key) => (
            <tr key={key} className="h-10 border-t border-line">
              {name(key)}
              {points.map(([point]) => {
                const n = results.summary[key].first_detection_point[point] ?? 0;
                return <td key={point} className={cx("mono px-3 text-right text-sm", point === "never" && n > 0 ? "font-medium text-stale" : n > 0 ? "text-text" : "text-text-3")}>{n}</td>;
              })}
              <td colSpan={2} />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function verdict(row: BenchCase, key: Key): { text: string; tone: "fresh" | "hold" | "stale" } {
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
  return { text: "Correct", tone: "fresh" };
}

function Cases({ results }: { results: BenchResults }) {
  const icon = { fresh: Check, hold: CircleAlert, stale: TriangleAlert };
  const colour = { fresh: "text-fresh", hold: "text-hold", stale: "text-stale" };
  return (
    <div className="overflow-x-auto pb-2">
      <table className="w-full min-w-[820px] border-collapse">
        <thead>
          <tr className="h-9">
            <th className="px-6 text-left text-xs font-normal text-text-3">Case</th>
            {ORDER.map((key) => <th key={key} className="w-44 px-3 text-left text-xs font-normal text-text-3">{SHORT[key]}</th>)}
            <th className="w-32 px-6 text-right text-xs font-normal text-text-3" title="Gateway / re-fetch / cached">Requests</th>
          </tr>
        </thead>
        <tbody>
          {results.cases.map((row) => (
            <tr key={row.id} className="h-10 border-t border-line" title={row.tests}>
              <td className="px-6 text-sm text-text">{row.title}</td>
              {ORDER.map((key) => {
                const v = verdict(row, key);
                const Icon = icon[v.tone];
                return (
                  <td key={key} className="px-3">
                    <span className={cx("inline-flex items-center gap-1.5 text-xs whitespace-nowrap", colour[v.tone], key === "revoke" && "font-medium")}><Icon size={14} strokeWidth={1.75} aria-hidden />{v.text}</span>
                  </td>
                );
              })}
              <td className="mono px-6 text-right text-xs whitespace-nowrap text-text-3">{ORDER.map((key) => row.results[key].ehr_requests.total).join(" / ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type View = "outcomes" | "cost" | "cases";

export function Benchmarks() {
  const { runtime, run, busy } = useStore();
  const [runs, setRuns] = useState<BenchRun[]>([]);
  const [shown, setShown] = useState<BenchRun | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [view, setView] = useState<View>("outcomes");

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

  const start = (runner: "local" | "sandcovery") => void run("Running the suite", () => api.runBenchmark(runner), (result) =>
    result.status === "COMPLETED"
      ? { tone: "ok", title: "Benchmark finished", body: `${result.results?.case_count ?? 0} cases through three workflows` }
      : { tone: "hold", title: "Benchmark did not complete", body: result.error ?? undefined },
  ).then((result) => load(result?.status === "COMPLETED" ? result.run_id : undefined));

  const results = shown?.status === "COMPLETED" ? shown.results : undefined;
  const sandcovery = runtime?.sandcovery;
  const failed = runs.find((r) => r.status === "FAILED" && (!shown || (r.started_at ?? "") > (shown.started_at ?? "")));
  const revoke = results?.summary.revoke;

  return (
    <section className="surface rise flex flex-col rounded-panel">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-3 px-6 pt-5 pb-4">
        <div className="mr-auto min-w-0">
          <h1 className="text-xl font-medium text-text">Benchmarks</h1>
          <p className="text-xs text-text-3">
            {results
              ? <>{results.case_count} scripted cases, three workflows, {(results.wall_ms / 1000).toFixed(1)} s on this machine. Run <span className="mono">{shown?.run_id}</span> at <span className="mono">{clock(shown?.started_at)}</span></>
              : "The same scripted cases through three workflows"}
          </p>
        </div>
        {results && <Segmented label="View" value={view} onChange={setView} options={[{ value: "outcomes", label: "Outcomes" }, { value: "cost", label: "Cost" }, { value: "cases", label: "Cases", count: results.case_count }]} />}
        <Button icon={Play} disabled={busy !== null || !sandcovery?.configured} title={sandcovery?.configured ? undefined : sandcovery?.message ?? "Sandcovery not connected"} onClick={() => start("sandcovery")}>
          {sandcovery?.configured ? "Run in Sandcovery" : "Sandcovery not connected"}
        </Button>
        <Button variant="primary" icon={Play} disabled={busy !== null} onClick={() => start("local")}>{busy === "Running the suite" ? busy : runtime?.hosting.mode === "serverless" ? "Run on the server" : "Run on this machine"}</Button>
      </header>

      {failed && (
        <p className="mx-6 mb-4 flex items-start gap-2 rounded-card border border-line bg-card px-3 py-2 text-xs text-text-2">
          <CircleAlert size={14} strokeWidth={1.75} className="mt-0.5 shrink-0 text-hold" aria-hidden />
          <span>The {failed.runner} run at <span className="mono">{clock(failed.finished_at)}</span> failed: {failed.error}</span>
        </p>
      )}

      {!results && loaded && <div className="h-72 border-t border-line"><Empty icon={Gauge} title="No run has completed on this server">Nothing is shown until a run has produced it. The suite takes a few seconds.</Empty></div>}

      {results && revoke && (
        <div className="border-t border-line pt-2">
          {view === "outcomes" && (
            <>
              <p className="flex flex-wrap items-center gap-x-5 gap-y-1 px-6 pt-3 text-xs text-text-3">
                {ORDER.map((key) => <span key={key} className="flex items-center gap-1.5"><span className={cx("h-2 w-4 rounded-full", FILL[key])} />{SHORT[key]}</span>)}
                <span className="ml-auto">Count of opportunities. Ground truth is written by hand for each case</span>
              </p>
              <Outcomes results={results} />
            </>
          )}
          {view === "cost" && (
            <>
              <Costs results={results} />
              <p className="border-t border-line px-6 py-3 text-xs text-text-2">
                The gateway made <span className="mono font-medium text-text">{revoke.ehr_requests.total}</span> source requests where the cached workflow made <span className="mono font-medium text-text">{results.summary.cached.ehr_requests.total}</span>. That is the price of re-reading evidence at approval and at the gate.
              </p>
            </>
          )}
          {view === "cases" && <Cases results={results} />}
          <p className="border-t border-line px-6 py-3 text-2xs text-text-3" title={`${results.environment.source}; ${results.environment.storage}; Python ${results.environment.python}. ${results.environment.note}`}>
            Scripted by the gateway's authors against a synthetic source. It shows which mechanism catches which kind of change, not how often such changes happen. Not a clinical outcome claim.
          </p>
        </div>
      )}
    </section>
  );
}
