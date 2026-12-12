import { Check, Radio, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type OracleCheck } from "../api";
import { Button, clock, CopyButton, cx, Field, ms, Panel, PanelHead } from "../components/ui";
import { useStore } from "../store";

function Status({ ok, children }: { ok: boolean | null; children: React.ReactNode }) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap", ok === null ? "text-text-3" : ok ? "text-current" : "text-hold")}>
      {ok === null ? null : ok ? <Check size={14} strokeWidth={1.75} aria-hidden /> : <X size={14} strokeWidth={1.75} aria-hidden />}
      {children}
    </span>
  );
}

function Snippet({ title, text }: { title: string; text: string }) {
  return (
    <div className="glass-inset rounded-card">
      <div className="flex h-9 items-center justify-between border-b border-line pr-1 pl-3">
        <span className="text-xs text-text-3">{title}</span>
        <CopyButton text={text} />
      </div>
      <pre className="mono overflow-x-auto p-3 text-xs leading-relaxed text-text-2">{text}</pre>
    </div>
  );
}

const LAYERS: { layer: string; does: string; here: string }[] = [
  { layer: "Clinical data access", does: "FHIR R4 reads and searches against the record system, with version-aware retrieval where the server supports it.", here: "A synthetic FHIR simulator. The Oracle Health public sandbox is probed read-only below." },
  { layer: "Change detection", does: "The hospital's own event infrastructure (an interface engine, FHIR Subscriptions, a message bus) announces changes. A polling sweep covers what is never announced.", here: "Notifications arrive at POST /api/ingest/notifications. No broker is bundled, and none is needed for the demo." },
  { layer: "Invalidation", does: "A deterministic dependency engine: clinical-field fingerprints, result-set hashes and a walk of the dependency graph. No model decides what is stale.", here: "Runs in this process, in one transaction per request." },
  { layer: "Agent interface", does: "MCP exposes the gateway to agents: begin a run, read and search evidence, register a draft, ask the gate.", here: "Streamable HTTP at /mcp and a stdio entry point." },
  { layer: "Enforcement", does: "The agent host routes every delivery through the gate, and the receiving system verifies the signed receipt. MCP alone cannot stop an agent that bypasses it.", here: "Delivery issues a signed receipt. POST /api/gate/check-receipt verifies one and reports later revocation." },
];

export function Integrations() {
  const { runtime, run, busy } = useStore();
  const [oracle, setOracle] = useState<OracleCheck | null>(null);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);

  useEffect(() => {
    api.integrations().then((r) => {
      if (r.oracle.last_check) { setOracle(r.oracle.last_check.detail); setCheckedAt(r.oracle.last_check.checked_at); }
    }).catch(() => undefined);
  }, []);

  const mcpUrl = runtime?.mcp.url ?? `${window.location.origin}/mcp`;
  const httpConfig = JSON.stringify({ mcpServers: { revoke: { type: "http", url: mcpUrl } } }, null, 2);
  const stdioConfig = JSON.stringify({ mcpServers: { revoke: { command: "python", args: ["-m", "app.mcp.stdio"], cwd: "<path to this repository>/backend" } } }, null, 2);

  return (
    <div className="flex flex-col gap-4">
      <header>
        <h1 className="text-xl font-medium text-text">Integrations</h1>
        <p className="max-w-3xl text-xs text-text-3">What the gateway connects to, what each connection is for, and what is actually connected on this server right now.</p>
      </header>

      <Panel>
        <PanelHead title="How the pieces fit" meta="MCP is the interface to agents, not the whole product" />
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] border-collapse">
            <thead>
              <tr className="h-9">
                <th className="w-48 px-4 text-left text-xs font-normal text-text-3">Layer</th>
                <th className="px-3 text-left text-xs font-normal text-text-3">What does the work</th>
                <th className="w-[36%] px-4 text-left text-xs font-normal text-text-3">In this build</th>
              </tr>
            </thead>
            <tbody>
              {LAYERS.map((row) => (
                <tr key={row.layer} className="border-t border-line align-top">
                  <td className="px-4 py-3 text-sm text-text">{row.layer}</td>
                  <td className="px-3 py-3 text-sm text-text-2">{row.does}</td>
                  <td className="px-4 py-3 text-sm text-text-3">{row.here}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Panel>
          <PanelHead title="MCP endpoint"><Status ok={runtime ? true : null}>{runtime ? "Serving" : "Unknown"}</Status></PanelHead>
          <div className="flex flex-col gap-4 p-4">
            <dl>
              <Field label="URL"><span className="mono text-xs break-all">{mcpUrl}</span></Field>
              <Field label="Transport"><span className="mono text-xs">{runtime?.mcp.transport ?? "–"}</span>, and stdio via <span className="mono text-xs">{runtime?.mcp.stdio_command ?? "python -m app.mcp.stdio"}</span></Field>
              <Field label="Tools">
                <span className="mono flex flex-wrap gap-x-3 gap-y-1 text-xs text-text-2">{(runtime?.mcp.tools ?? []).map((tool) => <span key={tool}>{tool}</span>)}</span>
              </Field>
            </dl>
            <Snippet title="Client configuration, HTTP" text={httpConfig} />
            <Snippet title="Client configuration, stdio" text={stdioConfig} />
            <p className="text-xs text-text-3">Approval and acknowledgement are not tools. An agent can ask for a review packet, but only a person in this console can decide. When <span className="mono">REVOKE_MCP_TOKEN</span> is set on the server, clients must send it as a bearer token.</p>
          </div>
        </Panel>

        <div className="flex flex-col gap-4">
          <Panel>
            <PanelHead title="Oracle Health FHIR sandbox" meta="public, read-only">
              {oracle && <Status ok={oracle.ok}>{oracle.ok ? "Reachable" : "Check failed"}</Status>}
              <Button size="sm" icon={Radio} disabled={busy !== null} onClick={() => void run("Sandbox check", () => api.oracleCheck(), (r) => ({ tone: r.ok ? "ok" : "hold", title: r.ok ? "Sandbox answered" : "Sandbox check failed", body: r.ok ? "Three read-only requests. Nothing was written." : r.steps.find((s) => !s.ok)?.error })).then((r) => { if (r) { setOracle(r); setCheckedAt(new Date().toISOString()); } })}>
                {busy === "Sandbox check" ? "Checking" : "Check now"}
              </Button>
            </PanelHead>
            <div className="p-4">
              <p className="mono text-xs break-all text-text-3">{runtime?.oracle.service_root}</p>
              {!oracle && <p className="mt-3 text-sm text-text-3">Not checked since this server started. The check makes three GET requests and never writes.</p>}
              {oracle && (
                <>
                  <table className="mt-3 w-full border-collapse">
                    <tbody>
                      {oracle.steps.map((step) => (
                        <tr key={step.name} className="border-t border-line align-top first:border-t-0">
                          <td className="py-2 pr-3">
                            <p className="text-sm text-text">{step.name}</p>
                            <p className="mono text-2xs break-all text-text-3">{step.method} {step.path}</p>
                            {step.error && <p className="text-xs text-hold">{step.error}</p>}
                          </td>
                          <td className="mono w-16 py-2 text-right text-xs text-text-2">{step.http_status ?? "–"}</td>
                          <td className="mono w-20 py-2 text-right text-xs text-text-3">{ms(step.elapsed_ms)}</td>
                          <td className="w-8 py-2 text-right">{step.ok ? <Check size={14} strokeWidth={1.75} className="ml-auto text-current" aria-label="ok" /> : <X size={14} strokeWidth={1.75} className="ml-auto text-hold" aria-label="failed" />}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="mt-3 text-xs text-text-3">Checked at <span className="mono">{clock(checkedAt)}</span>. Writes performed: <span className="mono">{oracle.writes_performed}</span>. {oracle.caveat}</p>
                </>
              )}
            </div>
          </Panel>

          <Panel>
            <PanelHead title="Claude"><Status ok={runtime ? runtime.agent.llm_configured : null}>{runtime?.agent.llm_configured ? "Credentials present" : "Not configured"}</Status></PanelHead>
            <div className="p-4 text-sm text-text-2">
              {runtime?.agent.llm_configured
                ? <p>Agents can be driven by <span className="mono text-xs">{runtime.agent.llm_model}</span>. It chooses the tool calls over MCP and writes the draft text.</p>
                : <p>No Claude API credentials on this server, so agents run as a fixed script that makes the same real MCP calls and fills a template. Its output is labelled as not AI-generated. Set <span className="mono text-xs">ANTHROPIC_API_KEY</span> and restart to let <span className="mono text-xs">{runtime?.agent.llm_model}</span> drive.</p>}
            </div>
          </Panel>

          <Panel>
            <PanelHead title="Sandcovery" meta="remote sandbox for the benchmark suite"><Status ok={runtime ? runtime.sandcovery.configured : null}>{runtime?.sandcovery.configured ? "Key present" : "Sandcovery not connected"}</Status></PanelHead>
            <div className="p-4">
              <p className="text-sm text-text-2">{runtime?.sandcovery.message}</p>
              <dl className="mt-2">
                <Field label="API"><span className="mono text-xs break-all text-text-2">{runtime?.sandcovery.base_url}</span></Field>
                <Field label="Fixed command"><span className="mono text-xs break-all text-text-2">{runtime?.sandcovery.fixed_command}</span></Field>
              </dl>
              <p className="mt-2 text-xs text-text-3">The remote runner can only execute that one command. It has not been exercised against the live service from this build.</p>
            </div>
          </Panel>
        </div>
      </div>
    </div>
  );
}
