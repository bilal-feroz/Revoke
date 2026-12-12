import { TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { cx, ICON, Segmented } from "./components/ui";
import { Benchmarks } from "./screens/Benchmarks";
import { ControlRoom } from "./screens/ControlRoom";
import { Integrations } from "./screens/Integrations";
import { ReviewQueue } from "./screens/ReviewQueue";
import { useStore } from "./store";

type Route = "control" | "reviews" | "benchmarks" | "integrations";
const ROUTES: { key: Route; label: string }[] = [
  { key: "control", label: "Control room" },
  { key: "reviews", label: "Review queue" },
  { key: "benchmarks", label: "Benchmarks" },
  { key: "integrations", label: "Integrations" },
];

function readHash(): { route: Route; artifact: string | null } {
  const [path, query] = window.location.hash.replace(/^#\/?/, "").split("?");
  const route = ROUTES.find((r) => r.key === path)?.key ?? "control";
  return { route, artifact: new URLSearchParams(query ?? "").get("artifact") };
}

function Mark() {
  return (
    <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden>
      <rect width="32" height="32" rx="9" fill="#7d1a2c" />
      <path d="M9.5 23V9h7.9a4.5 4.5 0 0 1 1.3 8.8L22.8 23h-3.5l-3.8-4.7h-3V23h-3Zm3-7.4h4.7a1.8 1.8 0 0 0 0-3.7h-4.7v3.7Z" fill="#fdf6f1" />
      <path d="M7 26.5 25.5 6" stroke="#7d1a2c" strokeWidth="5" strokeLinecap="round" />
      <path d="M7 26.5 25.5 6" stroke="#fdf6f1" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  );
}

const TOAST_EDGE = { ok: "bg-fresh", hold: "bg-hold", stale: "bg-stale", info: "bg-line-strong" } as const;

export function App() {
  const { state, runtime, offline, reviewer, setReviewer, toasts, dismiss } = useStore();
  const hostingNote = runtime?.hosting.mode === "serverless" ? runtime.hosting.note : null;
  const [{ route, artifact }, setLocation] = useState(readHash);

  useEffect(() => {
    const onHash = () => setLocation(readHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const goReview = useCallback((artifactId: string) => { window.location.hash = `/reviews?artifact=${artifactId}`; }, []);
  const waiting = (state?.metrics.open_reviews ?? 0) + (state?.metrics.open_notices ?? 0);

  return (
    <>
      <div className="flex h-full flex-col">
        <header className="shrink-0 px-4 pt-4 lg:px-6">
          <div className="surface mx-auto flex h-14 max-w-[1680px] items-center gap-2 rounded-panel pr-2.5 pl-3.5">
            <a href="#/control" className="mr-3 flex shrink-0 items-center gap-2.5" aria-label="REVOKE, control room">
              <Mark />
              <span className="hidden text-base font-medium tracking-[0.08em] text-text sm:block">REVOKE</span>
            </a>
            <nav aria-label="Sections" className="flex min-w-0 items-center gap-0.5 overflow-x-auto">
              {ROUTES.map(({ key, label }) => (
                <a key={key} href={`#/${key}`} aria-current={route === key ? "page" : undefined}
                  className={cx("flex h-9 shrink-0 items-center gap-1.5 rounded-control border px-3 text-sm whitespace-nowrap transition-[background-color,color] duration-150 ease-out",
                    route === key ? "glass-button font-medium" : "border-transparent text-text-2 hover:bg-wash-2 hover:text-text")}>
                  {label}
                  {key === "reviews" && waiting > 0 && <span className={cx("mono text-2xs font-medium", route === key ? "opacity-80" : "text-hold")}>{waiting}</span>}
                </a>
              ))}
            </nav>
            <div className="ml-auto flex shrink-0 items-center gap-4">
              <span className="hidden items-center gap-1.5 text-xs text-text-2 md:flex" title={hostingNote ?? undefined}>
                <span className={cx("size-1.5 rounded-full", offline ? "bg-hold" : "bg-fresh")} aria-hidden />
                {offline ? "Gateway unreachable" : hostingNote ? "Synthetic data · hosted demo" : "Synthetic data"}
              </span>
              <span title="A demo role switch, not real sign-in. Only the reviewer can approve or acknowledge.">
                <Segmented label="Acting as" value={reviewer ? "reviewer" : "operator"} onChange={(value) => void setReviewer(value === "reviewer")}
                  options={[{ value: "operator", label: "Operator" }, { value: "reviewer", label: "Reviewer" }]} />
              </span>
            </div>
          </div>
        </header>

        <main className="min-h-0 flex-1 overflow-y-auto px-4 pt-4 pb-4 lg:px-6 lg:pb-6">
          <div className={cx("mx-auto flex min-h-full max-w-[1680px] flex-col", (route === "control" || route === "reviews") && "lg:h-full")}>
            {offline && (
              <div role="alert" className="surface mb-4 flex items-center gap-3 rounded-card px-4 py-3">
                <TriangleAlert {...ICON} className="shrink-0 text-hold" aria-hidden />
                <p className="text-sm text-text">{offline}</p>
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

      <div className="pointer-events-none fixed top-[88px] left-1/2 z-50 flex w-[360px] max-w-[calc(100vw-32px)] -translate-x-1/2 flex-col gap-2" aria-live="polite">
        {toasts.map((toast) => (
          <div key={toast.id} className="surface-raised rise pointer-events-auto flex items-start gap-3 rounded-card py-3 pr-2 pl-3">
            <span className={cx("mt-1 h-8 w-[3px] shrink-0 rounded-full", TOAST_EDGE[toast.tone])} aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-text">{toast.title}</p>
              {toast.body && <p className="text-xs break-words text-text-2">{toast.body}</p>}
            </div>
            <button type="button" aria-label="Dismiss" onClick={() => dismiss(toast.id)} className="flex size-7 shrink-0 items-center justify-center rounded-[8px] text-text-3 transition-colors duration-150 hover:bg-wash-2 hover:text-text">
              <X {...ICON} aria-hidden />
            </button>
          </div>
        ))}
      </div>
    </>
  );
}
