import { Gauge, Network, Plug, Stamp, TriangleAlert, UserCheck, X, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button, cx, ICON } from "./components/ui";
import { Benchmarks } from "./screens/Benchmarks";
import { ControlRoom } from "./screens/ControlRoom";
import { Integrations } from "./screens/Integrations";
import { ReviewQueue } from "./screens/ReviewQueue";
import { useStore } from "./store";

type Route = "control" | "reviews" | "benchmarks" | "integrations";
const ROUTES: { key: Route; label: string; icon: LucideIcon }[] = [
  { key: "control", label: "Control room", icon: Network },
  { key: "reviews", label: "Review queue", icon: Stamp },
  { key: "benchmarks", label: "Benchmarks", icon: Gauge },
  { key: "integrations", label: "Integrations", icon: Plug },
];

function readHash(): { route: Route; artifact: string | null } {
  const [path, query] = window.location.hash.replace(/^#\/?/, "").split("?");
  const route = ROUTES.find((r) => r.key === path)?.key ?? "control";
  return { route, artifact: new URLSearchParams(query ?? "").get("artifact") };
}

function Mark() {
  return (
    <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden>
      <rect width="32" height="32" rx="8" fill="#211215" stroke="rgba(255,232,234,0.16)" />
      <path d="M9 23V9h8.2a4.6 4.6 0 0 1 1.3 9L23 23h-3.6l-4-4.6H12V23H9Zm3-7.4h5a1.9 1.9 0 0 0 0-3.8h-5v3.8Z" fill="#f3e9e8" />
      <path d="M6 27 26 5" stroke="#b02a41" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
  );
}

function StatusRow({ label, value, tone }: { label: string; value: string; tone?: "current" | "hold" }) {
  return (
    <div className="flex h-7 items-center justify-between gap-3">
      <dt className="text-xs text-text-3">{label}</dt>
      <dd className={cx("truncate text-xs", tone === "current" ? "text-current" : tone === "hold" ? "text-hold" : "text-text-2")}>{value}</dd>
    </div>
  );
}

const TOAST_EDGE = { ok: "border-l-current", hold: "border-l-hold", stale: "border-l-stale", info: "border-l-line-strong" } as const;

export function App() {
  const { state, runtime, offline, mode, reviewer, setReviewer, busy, toasts, dismiss } = useStore();
  const [{ route, artifact }, setLocation] = useState(readHash);

  useEffect(() => {
    const onHash = () => setLocation(readHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const go = useCallback((next: Route, artifactId?: string) => {
    window.location.hash = artifactId ? `/${next}?artifact=${artifactId}` : `/${next}`;
  }, []);
  const goReview = useCallback((artifactId: string) => go("reviews", artifactId), [go]);

  const openItems = (state?.metrics.open_reviews ?? 0) + (state?.metrics.open_notices ?? 0);
  const counts: Partial<Record<Route, number>> = { control: state?.artifacts.length, reviews: openItems };

  return (
    <>
      <div className="backdrop" aria-hidden />
      <div className="flex h-full flex-col lg:flex-row">
        <aside className="glass flex shrink-0 flex-col border-0 border-b border-line lg:w-64 lg:border-r lg:border-b-0">
          <div className="flex h-16 items-center gap-3 px-4">
            <Mark />
            <div className="leading-tight">
              <p className="text-base font-medium tracking-[0.08em] text-text">REVOKE</p>
              <p className="text-2xs text-text-3">Evidence integrity gateway</p>
            </div>
          </div>

          <nav aria-label="Sections" className="flex gap-1 overflow-x-auto px-2 pb-2 lg:flex-col lg:gap-0.5 lg:overflow-visible lg:pb-0">
            {ROUTES.map(({ key, label, icon: Icon }) => {
              const active = route === key;
              const count = counts[key];
              return (
                <a key={key} href={`#/${key}`} aria-current={active ? "page" : undefined}
                  className={cx("flex h-9 shrink-0 items-center gap-2.5 rounded-control px-2.5 text-sm transition-colors duration-150",
                    active ? "bg-[rgb(255_236_238/0.09)] text-text" : "text-text-2 hover:bg-[rgb(255_236_238/0.05)] hover:text-text")}>
                  <Icon {...ICON} className={active ? "text-maroon-300" : "text-text-3"} aria-hidden />
                  <span className="flex-1 whitespace-nowrap">{label}</span>
                  {count ? <span className={cx("mono text-2xs", key === "reviews" ? "text-hold" : "text-text-3")}>{count}</span> : null}
                </a>
              );
            })}
          </nav>

          <div className="mt-auto hidden flex-col gap-4 p-4 lg:flex">
            <dl className="border-t border-line pt-3">
              <StatusRow label="Gateway" value={offline ? "Unreachable" : "Connected"} tone={offline ? "hold" : "current"} />
              <StatusRow label="Chart source" value="Synthetic simulator" />
              <StatusRow label="Agent runner" value={mode === "llm" ? "Claude" : "Fixture script"} />
              <StatusRow label="MCP tools" value={runtime ? String(runtime.mcp.tools.length) : "–"} />
            </dl>
            <div className="glass-inset rounded-card p-3">
              <p className="text-xs text-text-3">Acting as</p>
              <p className="mb-2 text-sm text-text">{reviewer ? "Simulated reviewer" : "Console operator"}</p>
              <Button size="sm" icon={UserCheck} className="w-full" disabled={busy !== null} onClick={() => void setReviewer(!reviewer)}>
                {reviewer ? "Leave reviewer role" : "Act as reviewer"}
              </Button>
              <p className="mt-2 text-2xs text-text-3">A demo role switch, not real sign-in. Only this role can approve or acknowledge.</p>
            </div>
            <p className="text-2xs text-text-3">Synthetic records only. Not a medical device and not connected to any hospital.</p>
          </div>
        </aside>

        <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">
          <div className={cx("mx-auto flex max-w-[1600px] flex-col p-4 lg:p-6", route === "control" ? "min-h-full xl:h-full" : "min-h-full")}>
            {offline && (
              <div role="alert" className="glass mb-4 flex items-center gap-3 rounded-card border-hold/40 px-4 py-3">
                <TriangleAlert {...ICON} className="shrink-0 text-hold" aria-hidden />
                <p className="text-sm text-text">{offline} <span className="text-text-3">Start it with <span className="mono">scripts/run-demo</span> and this page reconnects on its own.</span></p>
              </div>
            )}
            {!state && !offline && <p className="p-8 text-sm text-text-3">Loading the workspace</p>}
            {state && route === "control" && <ControlRoom goReview={goReview} />}
            {state && route === "reviews" && <ReviewQueue focus={artifact} />}
            {route === "benchmarks" && <Benchmarks />}
            {route === "integrations" && <Integrations />}
          </div>
        </main>
      </div>

      <div className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-[360px] max-w-[calc(100vw-32px)] flex-col gap-2" aria-live="polite">
        {toasts.map((toast) => (
          <div key={toast.id} className={cx("glass-raised rise pointer-events-auto flex items-start gap-3 rounded-card border-l-2 bg-[rgb(33_18_21/0.94)] py-3 pr-2 pl-4", TOAST_EDGE[toast.tone])}>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-text">{toast.title}</p>
              {toast.body && <p className="text-xs break-words text-text-2">{toast.body}</p>}
            </div>
            <button type="button" aria-label="Dismiss" onClick={() => dismiss(toast.id)} className="flex size-7 shrink-0 items-center justify-center rounded-control text-text-3 transition-colors duration-150 hover:bg-[rgb(255_236_238/0.08)] hover:text-text">
              <X {...ICON} aria-hidden />
            </button>
          </div>
        ))}
      </div>
    </>
  );
}
