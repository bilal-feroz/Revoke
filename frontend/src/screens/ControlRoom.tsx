import { Bot, Check, ChevronDown, FlaskConical, Network, Radar, RotateCcw, Unplug, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, type AgentRun, type DemoState } from "../api";
import { Button, clock, cx, Empty, ICON, ms, Panel, PanelHead } from "../components/ui";
import { useStore } from "../store";
import { Graph } from "./Graph";
import { Inspector } from "./Inspector";

// ---------------------------------------------------------------------------------------- menu
function Menu({ label, icon, children, align = "left" }: { label: string; icon: LucideIcon; children: (close: () => void) => ReactNode; align?: "left" | "right" }) {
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
      {open && (
        <div role="menu" className={cx("glass-raised rise absolute top-11 z-30 w-80 rounded-card bg-[rgb(33_18_21/0.96)] p-1.5", align === "right" ? "right-0" : "left-0")}>
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

function MenuItem({ title, detail, onClick, checked, disabled }: { title: string; detail?: string; onClick: () => void; checked?: boolean; disabled?: boolean }) {
  return (
    <button type="button" role="menuitem" disabled={disabled} onClick={onClick}
      className="flex w-full items-start gap-2 rounded-control px-2.5 py-2 text-left transition-colors duration-150 hover:bg-[rgb(255_236_238/0.07)] disabled:opacity-45">
      <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center">{checked && <Check {...ICON} className="text-maroon-300" aria-hidden />}</span>
      <span className="min-w-0">
        <span className="block text-sm text-text">{title}</span>
        {detail && <span className="block text-xs text-text-3">{detail}</span>}
      </span>
    </button>
  );
}

// ---------------------------------------------------------------------------------------- guided scenario
interface Step { title: string; done: boolean; say: string; action?: { label: string; run: () => void } }

function useScenario(state: DemoState, goReview: (artifactId: string) => void): Step[] {
  const { run, mode, select } = useStore();
  const discharge = state.artifacts.filter((a) => a.artifact_type === "discharge_documentation_draft");
  const staleDraft = discharge.find((a) => a.evidence_state === "STALE");
  const latest = [...discharge].sort((a, b) => b.revision - a.revision)[0];
  const replaced = discharge.some((a) => a.revision > 1);
  const corrected = state.source_events.some((e) => e.resource === "Observation/OBS-17" && e.change_kind === "CORRECTED");
  const delivered = state.deliveries.length > 0;

  const report = (r: AgentRun) => (r.ok ? null : { tone: "hold" as const, title: "The agent could not finish", body: r.error ?? undefined });
  const draftAll = () => void run("Agent runs", async () => {
    const results: AgentRun[] = [];
    for (const role of ["discharge_documentation", "shift_handover", "hematology_note"]) results.push(await api.runAgent(role, mode));
    return results;
  }, (results) => results.map(report).find(Boolean) ?? { tone: "ok", title: "Three drafts registered over MCP", body: `${results.reduce((n, r) => n + r.mcp_calls, 0)} tool calls. Dependencies were attached from the read ledger.` });

  return [
    { title: "Draft", done: state.artifacts.length >= 3, say: "Three documentation agents read the chart through the gateway and register a draft each. The gateway records what each one read.",
      action: { label: "Run the three agents", run: draftAll } },
    { title: "Chart changes", done: corrected, say: "The laboratory corrects the potassium result from 6.8 to 4.1 mmol/L. Two of the drafts used it. One did not.",
      action: { label: "Issue the corrected result", run: () => void run("Chart change", () => api.sourceEvent("correct_potassium"), (r) => ({ tone: "stale", title: "Potassium corrected at the source", body: `${r.outcomes[0]?.impacted_artifact_ids?.length ?? 0} drafts marked stale. The hematology note is untouched.` })) } },
    { title: "Gate refuses", done: state.metrics.stale_delivery_attempts_refused > 0, say: "The agent host asks the gate to release the stale discharge draft. The gate re-checks every source it rests on.",
      action: staleDraft ? { label: "Request delivery of the stale draft", run: () => { select(staleDraft.artifact_id); void run("Delivery request", () => api.deliver(staleDraft.artifact_id)); } } : undefined },
    { title: "Regenerate", done: replaced, say: "The agent reads the corrected record in a new run and registers a replacement. The old revision is kept and marked superseded.",
      action: staleDraft ? { label: "Regenerate from fresh evidence", run: () => void run("Regeneration", () => api.regenerate(staleDraft.artifact_id, mode), (r) => { if (r.artifact_id) select(r.artifact_id); return report(r) ?? { tone: "ok", title: "Revision 2 registered", body: "A replacement is never approved automatically." }; }) } : undefined },
    { title: "Human review", done: replaced && (latest?.review_state === "APPROVED" || delivered), say: "A reviewer reads the new revision against its evidence and approves it. Agents have no tool for this step.",
      action: latest ? { label: "Open the review", run: () => goReview(latest.artifact_id) } : undefined },
    { title: "Deliver", done: delivered, say: "Evidence is current and a human approved this exact revision, so the gate releases it with a signed receipt.",
      action: latest ? { label: "Request delivery", run: () => { select(latest.artifact_id); void run("Delivery request", () => api.deliver(latest.artifact_id), () => ({ tone: "ok", title: "Released through the gate", body: "Synthetic outbox only. A signed receipt was issued." })); } } : undefined },
    { title: "After delivery", done: state.notices.length > 0, say: "A new allergy is recorded. No record the draft read has changed, but the allergy list it was built from has. The copy already left, so the recipient is told.",
      action: { label: "Record a new allergy", run: () => void run("Chart change", () => api.sourceEvent("add_allergy"), () => ({ tone: "stale", title: "Allergy list changed after delivery", body: "The delivered copy is flagged and a notice is open in the review queue." })) } },
  ];
}

function Guide({ state, goReview }: { state: DemoState; goReview: (artifactId: string) => void }) {
  const { busy } = useStore();
  const steps = useScenario(state, goReview);
  const current = steps.findIndex((s) => !s.done);
  const step = current === -1 ? null : steps[current];
  return (
    <Panel className="flex flex-col gap-3 px-4 py-3 lg:flex-row lg:items-center lg:gap-6">
      <ol className="flex shrink-0 items-center gap-1" aria-label="Scenario steps">
        {steps.map((s, index) => (
          <li key={s.title} className="flex items-center gap-1" aria-current={index === current ? "step" : undefined}>
            <span title={s.title} className={cx("mono flex size-6 items-center justify-center rounded-full border text-2xs",
              s.done ? "border-transparent bg-[rgb(255_236_238/0.1)] text-text-2" : index === current ? "border-maroon-300 text-text" : "border-line text-text-3")}>
              {s.done ? <Check size={12} strokeWidth={2} aria-hidden /> : index + 1}
            </span>
            {index < steps.length - 1 && <span className={cx("h-px w-3", s.done ? "bg-line-strong" : "bg-line")} aria-hidden />}
          </li>
        ))}
      </ol>
      {step ? (
        <>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-text">{current + 1}. {step.title}</p>
            <p className="text-xs text-text-2">{step.say}</p>
          </div>
          {step.action
            ? <Button variant="primary" disabled={busy !== null} onClick={step.action.run}>{busy ?? step.action.label}</Button>
            : <span className="text-xs text-text-3">Use the menus to continue from here</span>}
        </>
      ) : (
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-text">Scenario complete</p>
          <p className="text-xs text-text-2">Every step ran against the live gateway. Reset to run it again, or use the menus to try outages, silent changes and other records.</p>
        </div>
      )}
    </Panel>
  );
}

// ---------------------------------------------------------------------------------------- activity
const EVENT_TEXT: Record<string, string> = {
  RUN_STARTED: "Agent run started", EVIDENCE_CAPTURED: "Evidence captured", QUERY_CAPTURED: "Search captured", ARTIFACT_REGISTERED: "Draft registered",
  SOURCE_CHANGE_DETECTED: "Source change detected", ARTIFACT_INVALIDATED: "Draft invalidated", APPROVAL_INVALIDATED: "Approval withdrawn",
  ARTIFACT_UNVERIFIED: "Draft unverifiable", SOURCE_UNVERIFIABLE: "Source unverifiable", VALIDATION_PERFORMED: "Gate check", ARTIFACT_DELIVERED: "Released through the gate",
  DELIVERY_REFUSED: "Delivery refused", REVIEW_OPENED: "Review opened", REVIEW_APPROVED: "Review approved", REVIEW_REJECTED: "Review rejected",
  RECIPIENT_NOTICE_RAISED: "Recipient notice raised", ESCALATION_RAISED: "Escalated to clinical safety review", NOTICE_ACKNOWLEDGED: "Notice acknowledged",
  DELIVERY_ACTED_UPON: "Reported as acted upon", SYNTHETIC_SOURCE_CHANGED: "Chart changed in the simulator", SYNTHETIC_FAULT_SET: "Simulator fault changed",
  UNDECLARED_EVIDENCE_ATTACHED: "Undeclared evidence attached", DEPENDENCY_EXCLUDED: "Dependency excluded", DUPLICATE_NOTIFICATION_IGNORED: "Duplicate notification ignored",
  REQUEST_REFUSED: "Request refused", WORKSPACE_RESET: "Workspace reset", SWEEP_COMPLETED: "Polling sweep",
};
const HOT = /INVALIDATED|REFUSED|ESCALATION|WITHDRAWN|UNVERIF/;

function Activity({ state }: { state: DemoState }) {
  const [tab, setTab] = useState<"log" | "mcp">("log");
  const tabs = [["log", "Activity", state.audit.length], ["mcp", "MCP calls", state.mcp_calls.length]] as const;
  return (
    <Panel className="flex min-h-0 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-1 border-b border-line px-2">
        <div role="tablist" className="flex items-center gap-1">
          {tabs.map(([key, label, count]) => (
            <button key={key} role="tab" aria-selected={tab === key} type="button" onClick={() => setTab(key)}
              className={cx("flex h-8 items-center gap-2 rounded-control px-3 text-sm transition-colors duration-150", tab === key ? "bg-[rgb(255_236_238/0.08)] text-text" : "text-text-3 hover:text-text-2")}>
              {label}
              <span className="mono text-2xs text-text-3">{count}</span>
            </button>
          ))}
        </div>
        <span className="ml-auto pr-2 text-2xs text-text-3">Newest first. Read from the gateway's own log.</span>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-1">
        {tab === "log" && (state.audit.length === 0 ? <Empty icon={Radar} title="Nothing has happened in this workspace yet" /> : (
          <table className="w-full border-collapse">
            <tbody>
              {state.audit.map((event) => (
                <tr key={event.id} className="h-8 border-t border-line first:border-t-0">
                  <td className="mono w-20 px-2 text-2xs text-text-3">{clock(event.timestamp)}</td>
                  <td className={cx("px-2 text-sm whitespace-nowrap", HOT.test(event.event_type) ? "text-stale" : "text-text")}>{EVENT_TEXT[event.event_type] ?? event.event_type.toLowerCase().replaceAll("_", " ")}</td>
                  <td className="mono max-w-0 truncate px-2 text-2xs text-text-2" style={{ width: "40%" }}>{event.object_ref}{typeof event.meta.reason === "string" && <span className="text-text-3"> · {event.meta.reason}</span>}</td>
                  <td className="w-40 truncate px-2 text-right text-2xs text-text-3">{event.actor_id}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
        {tab === "mcp" && (state.mcp_calls.length === 0 ? <Empty icon={Network} title="No tool calls yet">Calls appear here when an agent connects to the MCP endpoint.</Empty> : (
          <table className="w-full border-collapse">
            <tbody>
              {state.mcp_calls.map((call) => (
                <tr key={call.id} className="h-8 border-t border-line first:border-t-0">
                  <td className="mono w-20 px-2 text-2xs text-text-3">{clock(call.timestamp)}</td>
                  <td className="mono px-2 text-xs whitespace-nowrap text-text">{call.tool}</td>
                  <td className={cx("px-2 text-xs whitespace-nowrap", call.ok ? "text-text-2" : "text-stale")}>{call.ok ? "ok" : `refused · ${call.error_code}`}</td>
                  <td className="mono w-20 px-2 text-right text-2xs text-text-3">{ms(call.duration_ms)}</td>
                  <td className="mono w-24 truncate px-2 text-right text-2xs text-text-3" title={`trace ${call.trace_id}`}>{call.trace_id.slice(0, 8)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </div>
    </Panel>
  );
}

// ---------------------------------------------------------------------------------------- screen
export function ControlRoom({ goReview }: { goReview: (artifactId: string) => void }) {
  const { state, runtime, run, busy, mode, setMode, selected, select } = useStore();
  if (!state) return null;
  const llmReady = runtime?.agent.llm_configured ?? false;
  const activeFaults = new Set(state.faults.map((f) => `${f.target}|${f.fault}`));

  return (
    <div className="flex h-full min-h-0 flex-col gap-4">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="mr-auto min-w-0">
          <h1 className="text-xl font-medium text-text">Control room</h1>
          <p className="truncate text-xs text-text-3">{state.workspace.hospital_name} · patient <span className="mono">{state.workspace.patient_id}</span> · synthetic records only</p>
        </div>

        <Menu label={mode === "llm" ? "Claude" : "Fixture runner"} icon={Bot}>
          {(close) => (
            <>
              <MenuItem title="Fixture runner" detail="A fixed script makes real MCP calls and fills a template. Not AI-generated, and labelled so." checked={mode === "fixture"} onClick={() => { setMode("fixture"); close(); }} />
              <MenuItem title={`Claude${runtime ? ` (${runtime.agent.llm_model})` : ""}`} detail={llmReady ? "Claude chooses the tool calls and writes the draft." : "Not available: no Claude API credentials on the server."} checked={mode === "llm"} disabled={!llmReady} onClick={() => { setMode("llm"); close(); }} />
              <div className="my-1 border-t border-line" />
              {(runtime?.agent.roles ?? []).map((role) => (
                <MenuItem key={role.key} title={`Run: ${role.title}`} detail={role.summary} disabled={busy !== null}
                  onClick={() => { close(); void run("Agent run", () => api.runAgent(role.key, mode), (r) => { if (r.artifact_id) select(r.artifact_id); return r.ok ? { tone: "ok", title: "Draft registered over MCP", body: `${r.label} · ${r.mcp_calls} tool calls` } : { tone: "hold", title: "The agent could not finish", body: r.error ?? undefined }; }); }} />
              ))}
            </>
          )}
        </Menu>

        <Menu label="Change the chart" icon={FlaskConical}>
          {(close) => (
            <>
              {(runtime?.catalog.events ?? []).map((event) => (
                <MenuItem key={event.key} title={event.label} detail={event.description} disabled={busy !== null}
                  onClick={() => { close(); void run("Chart change", () => api.sourceEvent(event.key), (r) => { const n = r.outcomes.reduce((sum, o) => sum + (o.impacted_artifact_ids?.length ?? 0), 0); return { tone: n ? "stale" : "info", title: event.label, body: n ? `${n} ${n === 1 ? "draft" : "drafts"} marked stale` : "No registered draft is affected" }; }); }} />
              ))}
              <div className="my-1 border-t border-line" />
              <MenuItem title="Correct potassium without a notification" detail="The source changes silently. The gateway finds out at the next sweep, read or gate check." disabled={busy !== null}
                onClick={() => { close(); void run("Chart change", () => api.sourceEvent("correct_potassium", false), () => ({ tone: "info", title: "Chart changed silently", body: "Nothing was announced. Run a sweep or try the gate." })); }} />
              <MenuItem title="Run a polling sweep" detail="Re-read every tracked record and re-run every tracked search." disabled={busy !== null}
                onClick={() => { close(); void run("Polling sweep", () => api.sweep(), (r) => ({ tone: r.impacted_artifact_ids.length ? "stale" : "info", title: "Sweep finished", body: `${r.records_checked} records and ${r.queries_checked} searches re-checked with ${r.source_requests} requests. ${r.impacted_artifact_ids.length} drafts invalidated.` })); }} />
            </>
          )}
        </Menu>

        <Menu label={activeFaults.size ? `Faults (${activeFaults.size})` : "Faults"} icon={Unplug} align="right">
          {(close) => (
            <>
              {(runtime?.catalog.faults ?? []).map((fault) => {
                const on = activeFaults.has(`${fault.target}|${fault.fault}`);
                return <MenuItem key={fault.key} title={fault.label} detail={on ? "Active. Select to clear." : `Simulated on ${fault.target === "*" ? "every record" : fault.target}`} checked={on} disabled={busy !== null}
                  onClick={() => { close(); void run("Simulator fault", () => api.setFault(fault.key, !on), () => ({ tone: "info", title: on ? "Fault cleared" : fault.label, body: on ? undefined : "Affected drafts fail closed at the next check." })); }} />;
              })}
            </>
          )}
        </Menu>

        <Button variant="ghost" icon={RotateCcw} disabled={busy !== null} onClick={() => { select(null); void run("Reset", () => api.reset(), () => ({ tone: "info", title: "Workspace reset", body: "Synthetic chart restored to its seed." })); }}>Reset</Button>
      </header>

      <Guide state={state} goReview={goReview} />

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_376px]">
        <div className="grid min-h-0 grid-rows-[minmax(320px,1fr)_232px] gap-4">
          <Panel className="flex min-h-0 flex-col overflow-hidden">
            <PanelHead title="Dependency graph" meta="what each draft rests on, as recorded by the gateway">
              <span className="hidden items-center gap-4 text-2xs text-text-3 md:flex">
                <span className="flex items-center gap-1.5"><span className="h-px w-5 bg-[rgb(255_232_234/0.3)]" />rests on</span>
                <span className="flex items-center gap-1.5"><span className="h-0.5 w-5 bg-stale" />broken by a change</span>
                <span className="flex items-center gap-1.5"><span className="h-px w-5 border-t border-dashed border-[rgb(255_232_234/0.4)]" />search or history</span>
              </span>
            </PanelHead>
            <div className="min-h-0 flex-1">
              {state.artifacts.length === 0
                ? <Empty icon={Network} title="No drafts registered yet">Run the three agents above. Each one reads the synthetic chart through the gateway over MCP, and the graph is drawn from what the gateway captured.</Empty>
                : <Graph state={state} selected={selected} onSelect={select} />}
            </div>
          </Panel>
          <Activity state={state} />
        </div>
        <Panel className="min-h-[420px] overflow-hidden xl:min-h-0"><Inspector state={state} onReview={goReview} /></Panel>
      </div>
    </div>
  );
}
