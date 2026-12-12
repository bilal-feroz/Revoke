import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type DemoState, type Runtime } from "./api";
import { reason } from "./components/ui";

export interface Toast { id: number; tone: "ok" | "hold" | "stale" | "info"; title: string; body?: string }
export type Mode = "fixture" | "llm";

interface Store {
  state: DemoState | null;
  runtime: Runtime | null;
  offline: string | null;
  busy: string | null;
  mode: Mode;
  setMode: (mode: Mode) => void;
  reviewer: boolean;
  setReviewer: (on: boolean) => Promise<void>;
  selected: string | null;
  select: (id: string | null) => void;
  refresh: () => Promise<void>;
  /** Run one named action: disables controls while it runs and reports the real outcome. */
  run: <T>(label: string, fn: () => Promise<T>, done?: (result: T) => Omit<Toast, "id"> | null) => Promise<T | null>;
  toasts: Toast[];
  dismiss: (id: number) => void;
  notify: (toast: Omit<Toast, "id">) => void;
}

const Ctx = createContext<Store | null>(null);

export function StoreProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<DemoState | null>(null);
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  const [offline, setOffline] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("fixture");
  const [reviewer, setReviewerFlag] = useState(api.isReviewer());
  const [selected, select] = useState<string | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextToast = useRef(1);

  const dismiss = useCallback((id: number) => setToasts((list) => list.filter((t) => t.id !== id)), []);
  const notify = useCallback((toast: Omit<Toast, "id">) => {
    const id = nextToast.current++;
    setToasts((list) => [...list.slice(-3), { ...toast, id }]);
    window.setTimeout(() => dismiss(id), toast.tone === "info" || toast.tone === "ok" ? 5000 : 9000);
  }, [dismiss]);

  const hosted = runtime?.hosting.mode === "serverless";
  const hostedRef = useRef(false);
  hostedRef.current = hosted;
  const instance = useRef<string | null>(null);
  const lastSwitchNotice = useRef(0);

  const refresh = useCallback(async () => {
    try {
      const next = await api.state();
      // A different instance answered: say so instead of letting the workspace change without a word.
      if (instance.current !== null && next.instance !== instance.current) {
        select(null);
        // On a serverless host this can happen often, so say it at most twice a minute.
        if (Date.now() - lastSwitchNotice.current > 30_000) {
          lastSwitchNotice.current = Date.now();
          notify(hostedRef.current
            ? { tone: "info", title: "Another server instance answered", body: "Each instance keeps its own workspace, so this view may differ from the last one." }
            : { tone: "info", title: "The gateway restarted" });
        }
      }
      instance.current = next.instance;
      setState(next);
      setOffline(null);
    } catch (error) {
      setOffline(error instanceof Error ? error.message : "The gateway did not answer.");
    }
  }, [notify]);

  useEffect(() => {
    void refresh();
    api.runtime().then(setRuntime).catch(() => undefined);
  }, [refresh]);

  // How the console hears about changes. Locally the server pushes the id of its newest log entry over one
  // open stream. A serverless host bills for every second a stream stays open, so there the console asks
  // for that id every two seconds while its tab is visible. Either way a new id means "fetch the state again".
  const live = runtime === null ? "unknown" : hosted ? "poll" : "stream";
  useEffect(() => {
    if (live === "unknown") {
      const timer = window.setInterval(() => { void refresh(); api.runtime().then(setRuntime).catch(() => undefined); }, 3000);
      return () => window.clearInterval(timer);
    }
    if (live === "poll") {
      let seen = "";
      let last = 0;
      const tick = async () => {
        if (document.hidden) return;
        try {
          const head = await api.lastEvent(last);
          last = head.last_id;
          const now = `${head.instance}:${head.last_id}`;
          if (now !== seen) { seen = now; void refresh(); }
        } catch {
          void refresh();
        }
      };
      void tick();
      const timer = window.setInterval(() => void tick(), 2000);
      document.addEventListener("visibilitychange", tick);
      return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
    }
    let source: EventSource | null = null;
    let retry: number | undefined;
    let closed = false;
    const open = () => {
      source = new EventSource("/api/events/stream");
      source.onmessage = () => void refresh();
      source.onerror = () => {
        source?.close();
        if (!closed) retry = window.setTimeout(() => { void refresh(); api.runtime().then(setRuntime).catch(() => undefined); open(); }, 3000);
      };
    };
    open();
    return () => { closed = true; source?.close(); window.clearTimeout(retry); };
  }, [live, refresh]);

  const run = useCallback<Store["run"]>(async (label, fn, done) => {
    setBusy(label);
    try {
      const result = await fn();
      await refresh();
      const toast = done?.(result);
      if (toast) notify(toast);
      return result;
    } catch (error) {
      await refresh();
      if (error instanceof ApiError) {
        const codes = (error.detail.validation as { reason_codes?: string[] } | undefined)?.reason_codes;
        notify({
          tone: error.code === "DELIVERY_DENIED" || error.code === "STALE_EVIDENCE_CANNOT_BE_APPROVED" ? "stale" : "hold",
          title: error.code === "DELIVERY_DENIED" ? "The gate refused delivery" : error.message,
          body: codes?.length ? codes.map(reason).join(". ") : error.remediation ?? undefined,
        });
      } else {
        notify({ tone: "hold", title: `${label} failed`, body: error instanceof Error ? error.message : undefined });
      }
      return null;
    } finally {
      setBusy(null);
    }
  }, [notify, refresh]);

  const setReviewer = useCallback(async (on: boolean) => {
    if (on) {
      await run("Assume reviewer role", () => api.becomeReviewer());
      setReviewerFlag(api.isReviewer());
    } else {
      api.leaveReviewerRole();
      setReviewerFlag(false);
    }
  }, [run]);

  const value = useMemo<Store>(
    () => ({ state, runtime, offline, busy, mode, setMode, reviewer, setReviewer, selected, select, refresh, run, toasts, dismiss, notify }),
    [state, runtime, offline, busy, mode, reviewer, setReviewer, selected, refresh, run, toasts, dismiss, notify],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useStore(): Store {
  const store = useContext(Ctx);
  if (!store) throw new Error("useStore outside StoreProvider");
  return store;
}
