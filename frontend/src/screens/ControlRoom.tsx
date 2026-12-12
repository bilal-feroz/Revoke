import { Bot, Check, ChevronDown, FlaskConical, Network, Radar, RotateCcw, ScrollText, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, type AgentRun, type DemoState } from "../api";
import { Button, clock, cx, Empty, ICON, IconButton, ms, Segmented } from "../components/ui";
import { useStore } from "../store";
import { Graph } from "./Graph";
import { Inspector } from "./Inspector";

// ---------------------------------------------------------------------------------------- menu
function Menu({ label, icon, children }: { label: string; icon: LucideIcon; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", escape); };
  }, [open]);
  return (
    <div ref={root} className="relative">
      <Button icon={icon} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {label}
        <ChevronDown size={14} strokeWidth={1.5} className="text-text-3" aria-hidden />
      </Button>
      {open && <div role="menu" className="surface-raised rise absolute top-11 left-0 z-30 max-h-[70vh] w-72 overflow-y-auto rounded-card p-1.5">{children(() => setOpen(false))}</div>}
    </div>
  );
}

function MenuItem({ title, hint, onClick, checked, disabled }: { title: string; hint?: string; onClick: () => void; checked?: boolean; disabled?: boolean }) {
  return (
    <button type="button" role="menuitem" disabled={disabled} onClick={onClick} title={hint}
      className="flex h-9 w-full items-center gap-2 rounded-[8px] px-2 text-left text-sm text-text transition-colors duration-150 hover:bg-maroon-100 disabled:opacity-45">
      <span className="flex size-4 shrink-0 items-center justify-center">{checked && <Check {...ICON} className="text-maroon-600" aria-hidden />}</span>
      <span className="truncate">{title}</span>
    </button>
  );
}

const MenuLabel = ({ children }: { children: ReactNode }) => <p className="px-2 pt-2 pb-1 text-2xs text-text-3">{children}</p>;
const MenuRule = () => <div className="my-1 border-t border-line" />;

// ---------------------------------------------------------------------------------------- guided scenario
interface Step { say: string; done: boolean; action?: { label: string; run: () => void } }

function useScenario(state: DemoState, goReview: (artifactId: string) => void): Step[] {
  const { run, mode, select } = useStore();
  const discharge = state.artifacts.filter((a) => a.artifact_type === "discharge_documentation_draft");
  const staleDraft = discharge.find((a) => a.evidence_state === "STALE");
  const latest = [...discharge].sort((a, b) => b.revision - a.revision)[0];
  const replaced = discharge.some((a) => a.revision > 1);
  const corrected = state.source_events.some((e) => e.resource === "Observation/OBS-17" && e.change_kind === "CORRECTED");
  const delivered = state.deliveries.length > 0;

  const failed = (r: AgentRun) => (r.ok ? null : { tone: "hold" as const, title: "The agent could not finish", body: r.error ?? undefined });
  const draftAll = () => void run("Running agents", async () => {
    const results: AgentRun[] = [];
    for (const role of ["discharge_documentation", "shift_handover", "hematology_note"]) results.push(await api.runAgent(role, mode));
    return results;
  }, (results) => results.map(failed).find(Boolean) ?? { tone: "ok", title: "Three drafts registered", body: `${results.reduce((n, r) => n + r.mcp_calls, 0)} MCP calls. The gateway recorded every read.` });

  return [
    { say: "Three agents read the chart and write drafts", done: state.artifacts.length >= 3, action: { label: "Run agents", run: draftAll } },
    { say: "The lab corrects potassium from 6.8 to 4.1", done: corrected,
      action: { label: "Correct the result", run: () => void run("Changing the chart", () => api.sourceEvent("correct_potassium"), (r) => ({ tone: "stale", title: `${r.outcomes[0]?.impacted_artifact_ids?.length ?? 0} drafts went stale`, body: "The hematology note never used potassium, so it stands." })) } },
    { say: "The agent host asks to send the stale draft", done: state.metrics.stale_delivery_attempts_refused > 0,
      action: staleDraft ? { label: "Request delivery", run: () => { select(staleDraft.artifact_id); void run("Asking the gate", () => api.deliver(staleDraft.artifact_id)); } } : undefined },
    { say: "Rewrite the draft from the corrected record", done: replaced,
      action: staleDraft ? { label: "Regenerate", run: () => void run("Regenerating", () => api.regenerate(staleDraft.artifact_id, mode), (r) => { if (r.artifact_id) select(r.artifact_id); return failed(r) ?? { tone: "ok", title: "Revision 2 registered", body: "It needs a person to approve it." }; }) } : undefined },
    { say: "A person reviews the new revision", done: replaced && (latest?.review_state === "APPROVED" || delivered),
      action: latest ? { label: "Open review", run: () => goReview(latest.artifact_id) } : undefined },
    { say: "Current and approved, so it can go", done: delivered,
      action: latest ? { label: "Request delivery", run: () => { select(latest.artifact_id); void run("Asking the gate", () => api.deliver(latest.artifact_id), () => ({ tone: "ok", title: "Released with a signed receipt", body: "Synthetic outbox only." })); } } : undefined },
    { say: "A new allergy is recorded after sending", done: state.notices.length > 0,
      action: { label: "Record allergy", run: () => void run("Changing the chart", () => api.sourceEvent("add_allergy"), () => ({ tone: "stale", title: "The delivered copy is now outdated", body: "The recipient has a notice in the review queue." })) } },
  ];
}

function Guide({ state, goReview }: { state: DemoState; goReview: (artifactId: string) => void }) {
  const { busy, run, select } = useStore();
  const steps = useScenario(state, goReview);
  const current = steps.findIndex((s) => !s.done);
  const step = current === -1 ? null : steps[current];
  return (
    <div className="surface-raised absolute bottom-4 left-1/2 z-20 flex w-[min(680px,calc(100%-32px))] -translate-x-1/2 items-center gap-4 rounded-panel py-2.5 pr-2.5 pl-5">
      <ol className="hidden shrink-0 items-center gap-1.5 sm:flex" aria-label={`Step ${current === -1 ? steps.length : current + 1} of ${steps.length}`}>
        {steps.map((s, index) => (
          <li key={s.say} className={cx("h-1.5 rounded-full transition-[width,background-color] duration-300 ease-out",
            s.done ? "w-1.5 bg-maroon-600" : index === current ? "w-5 bg-maroon-600" : "w-1.5 bg-line-strong")} />
        ))}
      </ol>
      <p className="min-w-0 flex-1 truncate text-sm text-text" aria-live="polite">
        {step ? <><span className="mono mr-2 text-xs text-text-3">{current + 1}/{steps.length}</span>{step.say}</> : "Scenario complete"}
      </p>
      {step?.action
        ? <Button variant="primary" disabled={busy !== null} onClick={step.action.run}>{busy ?? step.action.label}</Button>
        : step
          ? <span className="pr-2 text-xs text-text-3">Use the menus</span>
          : <Button icon={RotateCcw} disabled={busy !== null} onClick={() => { select(null); void run("Resetting", () => api.reset()); }}>Start over</Button>}
    </div>
  );
}

// ---------------------------------------------------------------------------------------- activity
const EVENT_TEXT: Record<string, string> = {
  RUN_STARTED: "Agent run started", EVIDENCE_CAPTURED: "Evidence captured", QUERY_CAPTURED: "Search captured", ARTIFACT_REGISTERED: "Draft registered",
  SOURCE_CHANGE_DETECTED: "Source change detected", ARTIFACT_INVALIDATED: "Draft invalidated", APPROVAL_INVALIDATED: "Approval withdrawn",
  ARTIFACT_UNVERIFIED: "Draft unverifiable", SOURCE_UNVERIFIABLE: "Source unverifiable", VALIDATION_PERFORMED: "Gate check", ARTIFACT_DELIVERED: "Released through the gate",
  DELIVERY_REFUSED: "Delivery refused", REVIEW_OPENED: "Review opened", REVIEW_APPROVED: "Review approved", REVIEW_REJECTED: "Review rejected",
  RECIPIENT_NOTICE_RAISED: "Recipient notified", ESCALATION_RAISED: "Escalated to safety review", NOTICE_ACKNOWLEDGED: "Notice acknowledged",
  DELIVERY_ACTED_UPON: "Reported as acted upon", SYNTHETIC_SOURCE_CHANGED: "Chart changed", SYNTHETIC_FAULT_SET: "Fault changed",
  UNDECLARED_EVIDENCE_ATTACHED: "Undeclared read attached", DEPENDENCY_EXCLUDED: "Dependency excluded", DUPLICATE_NOTIFICATION_IGNORED: "Duplicate ignored",
  REQUEST_REFUSED: "Request refused", WORKSPACE_RESET: "Workspace reset", SWEEP_COMPLETED: "Polling sweep",
};
const HOT = /INVALIDATED|REFUSED|ESCALATION|WITHDRAWN|UNVERIF/;

function Activity({ state, onClose }: { state: DemoState; onClose: () => void }) {
  const [tab, setTab] = useState<"log" | "mcp">("log");
  return (
    <div className="flex h-full flex-col">
      <header className="flex h-14 shrink-0 items-center justify-between gap-2 px-3">
        <Segmented label="Log" value={tab} onChange={setTab} options={[{ value: "log", label: "Activity", count: state.audit.length }, { value: "mcp", label: "MCP calls", count: state.mcp_calls.length }]} />
        <IconButton icon={X} label="Close" onClick={onClose} />
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        {tab === "log" && (state.audit.length === 0 ? <Empty icon={Radar} title="Nothing has happened yet" /> : (
          <ul>
            {state.audit.map((event) => (
              <li key={event.id} className="grid h-9 grid-cols-[60px_minmax(0,1fr)_minmax(0,120px)] items-center gap-2 border-t border-line first:border-t-0">
                <span className="mono text-2xs text-text-3">{clock(event.timestamp)}</span>
                <span className={cx("truncate text-sm", HOT.test(event.event_type) ? "text-stale" : "text-text")}>{EVENT_TEXT[event.event_type] ?? event.event_type.toLowerCase().replaceAll("_", " ")}</span>
                <span className="mono truncate text-right text-2xs text-text-3" title={event.object_ref ?? undefined}>{event.object_ref}</span>
              </li>
            ))}
          </ul>
        ))}
        {tab === "mcp" && (state.mcp_calls.length === 0 ? <Empty icon={Network} title="No tool calls yet" /> : (
          <ul>
            {state.mcp_calls.map((call) => (
              <li key={call.id} className="grid h-9 grid-cols-[60px_minmax(0,1fr)_auto_52px] items-center gap-2 border-t border-line first:border-t-0" title={`trace ${call.trace_id}`}>
                <span className="mono text-2xs text-text-3">{clock(call.timestamp)}</span>
                <span className="mono truncate text-xs text-text">{call.tool.replace("revoke_", "")}</span>
                <span className={cx("text-xs", call.ok ? "text-text-3" : "text-stale")}>{call.ok ? "ok" : call.error_code?.toLowerCase().replaceAll("_", " ")}</span>
                <span className="mono text-right text-2xs text-text-3">{ms(call.duration_ms)}</span>
              </li>
            ))}
          </ul>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------- screen
export function ControlRoom({ goReview }: { goReview: (artifactId: string) => void }) {
  const { state, runtime, run, busy, mode, setMode, selected, select } = useStore();
  const [activity, setActivity] = useState(false);
  if (!state) return null;
  const llmReady = runtime?.agent.llm_configured ?? false;
  const activeFaults = new Set(state.faults.map((f) => `${f.target}|${f.fault}`));
  const m = state.metrics;
  const stale = m.artifacts_by_evidence_state.STALE;
  const drawer = selected ? "inspector" : activity ? "activity" : null;

  return (
    <div className="flex flex-1 flex-col gap-4 lg:h-full lg:min-h-[480px] lg:flex-row">
      <h1 className="sr-only">Control room</h1>

      <section className="relative h-[72vh] min-h-[520px] min-w-0 flex-1 overflow-hidden lg:h-auto" aria-label="Dependency graph">
        <Graph key={`${state.instance}:${state.workspace.reset_generation}`} state={state} selected={selected} onSelect={select} />

        <div className="absolute top-4 left-4 z-20 flex items-center gap-2">
          <Menu label="Agents" icon={Bot}>
            {(close) => (
              <>
                <MenuLabel>Who writes the drafts</MenuLabel>
                <MenuItem title="Fixture script" hint="A fixed script makes real MCP calls and fills a template. Labelled as not AI-generated." checked={mode === "fixture"} onClick={() => { setMode("fixture"); close(); }} />
                <MenuItem title={llmReady ? "Claude" : "Claude (no credentials on server)"} hint={runtime?.agent.llm_model} checked={mode === "llm"} disabled={!llmReady} onClick={() => { setMode("llm"); close(); }} />
                <MenuRule />
                <MenuLabel>Run one agent</MenuLabel>
                {(runtime?.agent.roles ?? []).map((role) => (
                  <MenuItem key={role.key} title={role.title} hint={role.summary} disabled={busy !== null}
                    onClick={() => { close(); void run("Running agent", () => api.runAgent(role.key, mode), (r) => { if (r.artifact_id) select(r.artifact_id); return r.ok ? { tone: "ok", title: "Draft registered", body: `${r.label} · ${r.mcp_calls} MCP calls` } : { tone: "hold", title: "The agent could not finish", body: r.error ?? undefined }; }); }} />
                ))}
              </>
            )}
          </Menu>

          <Menu label={activeFaults.size ? `Chart · ${activeFaults.size} fault${activeFaults.size > 1 ? "s" : ""}` : "Chart"} icon={FlaskConical}>
            {(close) => (
              <>
                <MenuLabel>Change a record</MenuLabel>
                {(runtime?.catalog.events ?? []).map((event) => (
                  <MenuItem key={event.key} title={event.label} hint={event.description} disabled={busy !== null}
                    onClick={() => { close(); void run("Changing the chart", () => api.sourceEvent(event.key), (r) => { const n = r.outcomes.reduce((sum, o) => sum + (o.impacted_artifact_ids?.length ?? 0), 0); return { tone: n ? "stale" : "info", title: event.label, body: n ? `${n} ${n === 1 ? "draft" : "drafts"} went stale` : "No draft is affected" }; }); }} />
                ))}
                <MenuRule />
                <MenuLabel>Without telling the gateway</MenuLabel>
                <MenuItem title="Correct potassium silently" hint="No notification is sent. The gateway finds out at the next sweep, read or gate check." disabled={busy !== null}
                  onClick={() => { close(); void run("Changing the chart", () => api.sourceEvent("correct_potassium", false), () => ({ tone: "info", title: "Chart changed silently", body: "Run a sweep or try the gate." })); }} />
                <MenuItem title="Run a polling sweep" hint="Re-read every tracked record and re-run every tracked search." disabled={busy !== null}
                  onClick={() => { close(); void run("Sweeping", () => api.sweep(), (r) => ({ tone: r.impacted_artifact_ids.length ? "stale" : "info", title: `Sweep: ${r.impacted_artifact_ids.length} drafts went stale`, body: `${r.records_checked} records and ${r.queries_checked} searches re-checked` })); }} />
                <MenuRule />
                <MenuLabel>Break the source</MenuLabel>
                {(runtime?.catalog.faults ?? []).map((fault) => {
                  const on = activeFaults.has(`${fault.target}|${fault.fault}`);
                  return <MenuItem key={fault.key} title={fault.label} checked={on} disabled={busy !== null}
                    onClick={() => { close(); void run("Setting fault", () => api.setFault(fault.key, !on), () => ({ tone: "info", title: on ? "Fault cleared" : fault.label, body: on ? undefined : "Affected drafts fail closed at the next check." })); }} />;
                })}
              </>
            )}
          </Menu>
        </div>

        <div className="absolute top-4 right-4 z-20 flex items-center gap-1">
          {state.artifacts.length > 0 && (
            <p className="mr-2 hidden items-center gap-4 text-xs text-text-2 xl:flex">
              <span><span className={cx("mono text-sm font-medium", stale ? "text-stale" : "text-text")}>{stale}</span> stale</span>
              <span><span className="mono text-sm font-medium text-text">{m.stale_delivery_attempts_refused}</span> refused at the gate</span>
              {m.detection_samples > 0 && <span>flagged in <span className="mono text-sm font-medium text-text">{ms(m.detection_ms_median)}</span></span>}
            </p>
          )}
          <IconButton icon={ScrollText} label="Activity log" active={drawer === "activity"} onClick={() => { select(null); setActivity((v) => !v || selected !== null); }} />
          <IconButton icon={RotateCcw} label="Reset the workspace" disabled={busy !== null} onClick={() => { select(null); void run("Resetting", () => api.reset(), () => ({ tone: "info", title: "Workspace reset" })); }} />
        </div>

        <Guide state={state} goReview={goReview} />
      </section>

      {drawer && (
        <aside className="surface slide h-[560px] w-full shrink-0 overflow-hidden rounded-panel lg:h-auto lg:w-[400px]">
          {drawer === "inspector"
            ? <Inspector state={state} onReview={goReview} onClose={() => select(null)} />
            : <Activity state={state} onClose={() => setActivity(false)} />}
        </aside>
      )}
    </div>
  );
}
