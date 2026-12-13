import { ArrowUpRight, Check, Radio, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { api, type OracleCheck } from "../api";
import { Button, clock, CopyButton, cx, ms, Segmented } from "../components/ui";
import { useStore } from "../store";

function Status({ ok, children }: { ok: boolean | null; children: ReactNode }) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap", ok === null ? "text-text-3" : ok ? "text-fresh" : "text-hold")}>
      {ok === null ? null : ok ? <Check size={14} strokeWidth={1.75} aria-hidden /> : <X size={14} strokeWidth={1.75} aria-hidden />}
      {children}
    </span>
  );
}

function Card({ title, status, children, delay = 0 }: { title: string; status?: ReactNode; children: ReactNode; delay?: number }) {
  return (
    <section className="surface rise rounded-panel px-5 pt-4 pb-5" style={{ animationDelay: `${delay}ms` }}>
      <header className="mb-3 flex min-h-8 items-center justify-between gap-3">
        <h2 className="text-base font-medium text-text">{title}</h2>
        <div className="flex items-center gap-3">{status}</div>
      </header>
      {children}
    </section>
  );
}

interface WellknownView { claimed: boolean; status: string; reason: string; ok: number; total: number; p50: number | null; tools: number; hidden: string }

/** Read straight from Wellknown's public API in the browser, so the card shows their answer, not ours. */
function WellknownCard({ delay }: { delay: number }) {
  const { runtime } = useStore();
  const [view, setView] = useState<WellknownView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const api = runtime?.wellknown.api;

  useEffect(() => {
    if (!api) return;
    let live = true;
    Promise.all([fetch(api).then((r) => r.json()), fetch(`${api}/status`).then((r) => r.json())])
      .then(([record, status]) => {
        if (!live) return;
        const checks = status.reliability?.checks ?? {};
        setView({
          claimed: record.verification?.claimed === true,
          status: status.status ?? "unknown",
          reason: status.statusReason ?? "",
          ok: checks.ok ?? 0,
          total: checks.total ?? 0,
          p50: status.reliability?.p50Ms ?? null,
          tools: status.toolSurface?.toolCount ?? 0,
          hidden: status.toolSurface?.hiddenText?.level ?? "unknown",
        });
      })
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "Wellknown did not answer"));
    return () => { live = false; };
  }, [api]);

  return (
    <Card title="Wellknown" delay={delay} status={error ? <Status ok={false}>Not reachable</Status> : <Status ok={view ? view.claimed : null}>{view ? (view.claimed ? "Verified owner" : "Not claimed") : "Checking"}</Status>}>
      {error && <p className="text-sm text-hold">{error}</p>}
      {view && (
        <ul className="text-sm text-text-2">
          <li className="border-t border-line py-2 first:border-t-0 first:pt-0" title={view.reason}>Observed <span className="font-medium text-text">{view.status}</span> · <span className="mono text-xs">{view.ok}/{view.total}</span> checks ok{view.p50 !== null && <> · p50 <span className="mono text-xs">{ms(view.p50)}</span></>}</li>
          <li className="border-t border-line py-2">{view.tools} tools seen over MCP · hidden text: {view.hidden}</li>
          <li className="border-t border-line py-2 pb-0">Receipts use its v1 format · key <span className="mono text-xs">{runtime?.receipts.key_id}</span></li>
        </ul>
      )}
      {runtime && (
        <a href={runtime.wellknown.record_url} target="_blank" rel="noreferrer" className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-maroon-600 hover:text-maroon-500">
          Open the record <ArrowUpRight size={14} strokeWidth={1.75} aria-hidden />
        </a>
      )}
    </Card>
  );
}

const LAYERS: { layer: string; does: string; here: string }[] = [
  { layer: "Clinical data", does: "FHIR R4 reads and searches", here: "Synthetic FHIR simulator" },
  { layer: "Change detection", does: "The hospital's event feed, plus a polling sweep", here: "POST /api/ingest/notifications" },
  { layer: "Invalidation", does: "Deterministic dependency engine. No model decides what is stale", here: "In this process" },
  { layer: "Agent interface", does: "MCP tools: read evidence, register a draft, ask the gate", here: "/mcp over HTTP, and stdio" },
  { layer: "Enforcement", does: "The agent host must route delivery through the gate. MCP alone cannot stop a bypass", here: "Receipts: HMAC for the sink, Ed25519 for anyone else" },
];

export function Integrations() {
  const { runtime, run, busy } = useStore();
  const [oracle, setOracle] = useState<OracleCheck | null>(null);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const [transport, setTransport] = useState<"http" | "stdio">("http");

  useEffect(() => {
    api.integrations().then((r) => {
      if (r.oracle.last_check) { setOracle(r.oracle.last_check.detail); setCheckedAt(r.oracle.last_check.checked_at); }
    }).catch(() => undefined);
  }, []);

  const mcpUrl = runtime?.mcp.url ?? `${window.location.origin}/mcp`;
  const config = transport === "http"
    ? JSON.stringify({ mcpServers: { revoke: { type: "http", url: mcpUrl } } }, null, 2)
    : JSON.stringify({ mcpServers: { revoke: { command: "python", args: ["-m", "app.mcp.stdio"], cwd: "<path to this repository>/backend" } } }, null, 2);
  const check = () => void run("Checking", () => api.oracleCheck(), (r) => ({ tone: r.ok ? "ok" : "hold", title: r.ok ? "Sandbox answered" : "Sandbox check failed", body: r.ok ? "Read-only requests. Nothing was written." : r.steps.find((s) => !s.ok)?.error }))
    .then((r) => { if (r) { setOracle(r); setCheckedAt(new Date().toISOString()); } });

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <h1 className="sr-only">Integrations</h1>

      <div className="flex flex-col gap-4">
        <Card title="How it fits">
          <ol>
            {LAYERS.map((row, index) => (
              <li key={row.layer} className="grid grid-cols-[24px_1fr] gap-x-3 border-t border-line py-3 first:border-t-0 first:pt-0 last:pb-0">
                <span className="mono pt-0.5 text-xs text-maroon-600">{index + 1}</span>
                <div className="min-w-0">
                  <p className="text-sm font-medium text-text">{row.layer}</p>
                  <p className="text-sm text-text-2">{row.does}</p>
                  <p className="mono mt-0.5 text-2xs text-text-3">{row.here}</p>
                </div>
              </li>
            ))}
          </ol>
        </Card>

        <Card title="Claude" delay={120} status={<Status ok={runtime ? runtime.agent.llm_configured : null}>{runtime?.agent.llm_configured ? "Credentials present" : "Not configured"}</Status>}>
          <p className="text-sm text-text-2">
            {runtime?.agent.llm_configured
              ? <>Agents can be driven by <span className="mono text-xs">{runtime.agent.llm_model}</span> over MCP.</>
              : <>Agents run as a fixed script that makes the same real MCP calls. Its drafts are labelled as not AI-generated. Set <span className="mono text-xs">ANTHROPIC_API_KEY</span> to let <span className="mono text-xs">{runtime?.agent.llm_model}</span> drive.</>}
          </p>
        </Card>
      </div>

      <div className="flex flex-col gap-4">
        <Card title="MCP endpoint" delay={60} status={<Status ok={runtime ? true : null}>{runtime ? "Serving" : "Unknown"}</Status>}>
          <div className="overflow-hidden rounded-card border border-line bg-card">
            <div className="flex h-11 items-center justify-between border-b border-line pr-1 pl-1.5">
              <Segmented label="Transport" value={transport} onChange={setTransport} options={[{ value: "http", label: "HTTP" }, { value: "stdio", label: "stdio" }]} />
              <CopyButton text={config} />
            </div>
            <pre className="mono overflow-x-auto p-3 text-xs leading-relaxed text-text-2">{config}</pre>
          </div>
          <p className="mono mt-3 flex flex-wrap gap-x-3 gap-y-1 text-2xs text-text-3">{(runtime?.mcp.tools ?? []).map((tool) => <span key={tool}>{tool.replace("revoke_", "")}</span>)}</p>
          <p className="mt-3 text-xs text-text-3">Approval is not a tool. Only a person in this console can decide.</p>
          {runtime?.hosting.mode === "serverless" && (
            <p className="mt-2 text-xs text-text-3">Hosted: each MCP request stands alone, and the demo agents reach this server in-process, not over HTTP. {runtime.hosting.note}</p>
          )}
        </Card>

        <WellknownCard delay={90} />

        <Card title="Oracle Health sandbox" delay={120} status={<>
          {oracle && <Status ok={oracle.ok}>{oracle.ok ? "Reachable" : "Check failed"}</Status>}
          <Button size="sm" icon={Radio} disabled={busy !== null} onClick={check}>{busy === "Checking" ? busy : "Check now"}</Button>
        </>}>
          {!oracle && <p className="text-sm text-text-3">Not checked since this server started. The check only reads.</p>}
          {oracle && (
            <>
              <ul>
                {oracle.steps.map((step) => (
                  <li key={step.name} className="grid grid-cols-[20px_minmax(0,1fr)_48px_64px] items-center gap-2 border-t border-line py-2 first:border-t-0 first:pt-0" title={`${step.method} ${step.path}`}>
                    {step.ok ? <Check size={14} strokeWidth={1.75} className="text-fresh" aria-label="ok" /> : <X size={14} strokeWidth={1.75} className="text-hold" aria-label="failed" />}
                    <span className="min-w-0">
                      <span className="block truncate text-sm text-text">{step.name}</span>
                      {step.error && <span className="block text-xs text-hold">{step.error}</span>}
                    </span>
                    <span className="mono text-right text-xs text-text-2">{step.http_status ?? "–"}</span>
                    <span className="mono text-right text-xs text-text-3">{ms(step.elapsed_ms)}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-3 text-xs text-text-3" title={oracle.caveat}>Public sandbox, read-only. Checked at <span className="mono">{clock(checkedAt)}</span>, writes performed: <span className="mono">{oracle.writes_performed}</span></p>
            </>
          )}
        </Card>

        <Card title="Sandcovery" delay={180} status={<Status ok={runtime ? runtime.sandcovery.configured : null}>{runtime?.sandcovery.configured ? "Key present" : "Sandcovery not connected"}</Status>}>
          <p className="text-sm text-text-2">{runtime?.sandcovery.message}</p>
          <p className="mt-2 text-xs text-text-3" title={runtime?.sandcovery.fixed_command}>The remote runner is limited to one fixed test command. It has not been exercised against the live service.</p>
        </Card>
      </div>
    </div>
  );
}
