import { ArrowRight, BadgeCheck, ChevronRight, Globe, RotateCcw, Send, ShieldCheck, Stamp, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { api, type Artifact, type DemoState, type Evidence, type FieldDiff, type ImpactView, type Query, type SignedReceipt, type Source, type Validation } from "../api";
import { Button, clock, CopyButton, cx, DiffRow, draftTitle, Field, fieldValue, IconButton, Id, ms, reason, Seal, searchTitle, State } from "../components/ui";
import { checkInBrowser, checkOnWellknown } from "../receipts";
import { useStore } from "../store";

function Head({ title, meta, onClose, children }: { title: string; meta?: ReactNode; onClose: () => void; children?: ReactNode }) {
  return (
    <header className="px-5 pt-4 pb-4">
      <div className="flex items-start justify-between gap-2">
        <h2 className="pt-1.5 text-lg leading-tight font-medium text-text">{title}</h2>
        <IconButton icon={X} label="Close" onClick={onClose} className="-mr-2" />
      </div>
      {meta && <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">{meta}</div>}
      {children}
    </header>
  );
}

function Section({ title, meta, children }: { title: string; meta?: string; children: ReactNode }) {
  return (
    <section className="border-t border-line px-5 py-4">
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <h3 className="text-xs font-medium text-text-2">{title}</h3>
        {meta && <span className="mono text-2xs text-text-3">{meta}</span>}
      </div>
      {children}
    </section>
  );
}

/** Closed by default: the detail is there for whoever wants it. */
function Fold({ title, meta, children }: { title: string; meta?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="border-t border-line">
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className="flex h-11 w-full items-center gap-2 px-5 text-left transition-colors duration-150 hover:bg-wash">
        <ChevronRight size={14} strokeWidth={1.75} className={cx("text-text-3 transition-transform duration-150", open && "rotate-90")} aria-hidden />
        <span className="text-xs font-medium text-text-2">{title}</span>
        {meta && <span className="ml-auto text-2xs text-text-3">{meta}</span>}
      </button>
      {open && <div className="px-5 pb-4">{children}</div>}
    </section>
  );
}

export function Changes({ impacts }: { impacts: ImpactView[] }) {
  return (
    <div className="flex flex-col gap-2">
      {impacts.map((impact) => (
        <div key={impact.impact_id} className="rounded-card border border-line bg-card px-3 py-2">
          <p className="text-sm font-medium text-text">{reason(impact.reason_code)}</p>
          {impact.diff.map((d) => <DiffRow key={d.path} label={d.label} before={d.old} after={d.new} />)}
          {impact.query_change && (
            <div className="pt-1 text-sm text-text">
              {impact.query_change.added.map((m) => <p key={m.resource_id}>Added: {m.fields.display ?? m.resource_id}</p>)}
              {impact.query_change.removed.map((m) => <p key={m.resource_id}>Removed: {m.fields.display ?? m.resource_id}</p>)}
              {impact.query_change.modified.map((m) => <p key={m.resource_id}>Changed: {m.fields.display ?? m.resource_id}</p>)}
              <p className="mono text-2xs text-text-3">{impact.query_change.old_count} → {impact.query_change.new_count} records</p>
            </div>
          )}
          {impact.source && (
            <p className="pt-1 text-2xs text-text-3">
              Found by {impact.source.cause.toLowerCase().replaceAll("_", " ")}{impact.source.detection_ms !== null && <> in <span className="mono">{ms(impact.source.detection_ms)}</span></>} at <span className="mono">{clock(impact.created_at)}</span>
            </p>
          )}
        </div>
      ))}
    </div>
  );
}

type Line = { tone: "ok" | "info" | "bad"; text: string } | null;

/** The public receipt: checked here in the browser, and by Wellknown against REVOKE's record. */
function ReceiptCheck({ deliveryId }: { deliveryId: string }) {
  const { runtime } = useStore();
  const [receipt, setReceipt] = useState<SignedReceipt | null>(null);
  const [local, setLocal] = useState<Line>(null);
  const [remote, setRemote] = useState<Line>(null);
  const [working, setWorking] = useState<"local" | "remote" | null>(null);

  useEffect(() => {
    let live = true;
    setReceipt(null); setLocal(null); setRemote(null);
    api.signedReceipt(deliveryId).then((r) => live && setReceipt(r)).catch(() => undefined);
    return () => { live = false; };
  }, [deliveryId]);

  if (!receipt) return null;
  const inBrowser = async () => {
    setWorking("local");
    try {
      const r = await checkInBrowser(receipt);
      setLocal({ tone: r.valid ? "ok" : "bad", text: r.valid ? `Signature valid · ${r.keyId}` : r.note ?? "Signature does not match" });
    } catch (error) {
      setLocal({ tone: "bad", text: error instanceof Error ? error.message : "Check failed" });
    } finally { setWorking(null); }
  };
  const onWellknown = async () => {
    setWorking("remote");
    try {
      const r = await checkOnWellknown(receipt, runtime?.receipts.wellknown_verify_url ?? "https://wellknown.network/api/v1/receipts/verify");
      setRemote({ tone: r.verified ? "ok" : r.sameHash && r.keysOnRecord === 0 ? "info" : "bad", text: `Wellknown: ${r.detail}` });
    } catch (error) {
      setRemote({ tone: "bad", text: `Wellknown did not answer: ${error instanceof Error ? error.message : "no answer"}` });
    } finally { setWorking(null); }
  };

  return (
    <div className="mt-3 border-t border-line pt-3">
      <p className="text-xs text-text-3">Public receipt <span className="mono">{receipt.hash.slice(0, 12)}</span></p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button size="sm" icon={BadgeCheck} disabled={working !== null} onClick={() => void inBrowser()}>{working === "local" ? "Checking" : "Check signature"}</Button>
        <Button size="sm" variant="ghost" icon={Globe} disabled={working !== null} onClick={() => void onWellknown()}>{working === "remote" ? "Asking" : "Ask Wellknown"}</Button>
        <CopyButton text={JSON.stringify(receipt, null, 2)} label="Copy" />
      </div>
      {[local, remote].map((line, i) => line && (
        <p key={i} className={cx("rise mt-2 text-xs font-medium", line.tone === "ok" ? "text-fresh" : line.tone === "info" ? "text-text-2" : "text-stale")}>{line.text}</p>
      ))}
    </div>
  );
}

function DraftInspector({ artifact, state, onReview, onClose }: { artifact: Artifact; state: DemoState; onReview: (artifactId: string) => void; onClose: () => void }) {
  const { run, busy, mode, select } = useStore();
  const [impacts, setImpacts] = useState<ImpactView[]>([]);
  const [verdict, setVerdict] = useState<Validation | null>(null);
  const impactCount = state.impacts.filter((i) => i.artifact_id === artifact.artifact_id).length;
  const delivery = state.deliveries.find((d) => d.artifact_id === artifact.artifact_id);
  const replacement = state.artifacts.find((a) => a.supersedes_artifact_id === artifact.artifact_id);

  useEffect(() => {
    let live = true;
    setVerdict(null);
    api.impacts(artifact.artifact_id).then((r) => live && setImpacts(r.impacts)).catch(() => live && setImpacts([]));
    return () => { live = false; };
  }, [artifact.artifact_id, artifact.evidence_state, impactCount]);

  const held = artifact.evidence_state === "STALE" || artifact.evidence_state === "UNVERIFIED" || artifact.review_state === "REJECTED";
  const canRegenerate = held && !replacement;
  const canReview = artifact.evidence_state === "CURRENT" && artifact.review_state !== "APPROVED";
  const canSend = artifact.evidence_state !== "SUPERSEDED" && artifact.delivery_state === "NOT_DELIVERED";
  const regenerate = () => void run("Regenerating", () => api.regenerate(artifact.artifact_id, mode), (r) => { if (r.ok && r.artifact_id) select(r.artifact_id); return r.ok ? { tone: "ok", title: "New revision registered", body: "It needs a person to approve it." } : { tone: "hold", title: "The agent could not finish", body: r.error ?? undefined }; });
  const send = () => void run("Asking the gate", () => api.deliver(artifact.artifact_id), () => ({ tone: "ok", title: "Released with a signed receipt", body: "Synthetic outbox only." }));

  return (
    <>
      <Head title={draftTitle(artifact.artifact_type)} onClose={onClose} meta={<><span className="mono text-xs text-text-3">rev {artifact.revision}</span><Seal hash={artifact.content_sha256} /></>}>
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2">
          <State kind="evidence" value={artifact.evidence_state} />
          <State kind="review" value={artifact.review_state} />
          <State kind="delivery" value={artifact.delivery_state} />
        </div>
        {artifact.reason_codes.length > 0 && <p className="mt-2 text-sm text-text-2">{artifact.reason_codes.map(reason).join(". ")}</p>}

        <div className="mt-4 flex flex-wrap gap-2">
          {canRegenerate && <Button variant="primary" icon={RotateCcw} disabled={busy !== null} onClick={regenerate}>Regenerate</Button>}
          {canReview && <Button variant="primary" icon={Stamp} disabled={busy !== null} onClick={() => onReview(artifact.artifact_id)}>Review</Button>}
          {canSend && <Button variant={!canRegenerate && !canReview ? "primary" : "quiet"} icon={Send} disabled={busy !== null} onClick={send}>Request delivery</Button>}
          <Button variant="ghost" icon={ShieldCheck} disabled={busy !== null} onClick={() => void run("Checking the gate", () => api.validate(artifact.artifact_id, "export")).then((v) => v && setVerdict(v))}>Check gate</Button>
        </div>
        {verdict && (
          <div className={cx("rise mt-3 rounded-card border px-3 py-2", verdict.permitted ? "border-fresh/30 bg-fresh/5" : "border-stale/30 bg-stale/5")}>
            <p className={cx("text-sm font-medium", verdict.permitted ? "text-fresh" : "text-stale")}>{verdict.permitted ? "The gate would release it" : "The gate would refuse it"}</p>
            {verdict.reason_codes.map((code) => <p key={code} className="text-sm text-text-2">{reason(code)}</p>)}
            <p className="mono pt-1 text-2xs text-text-3">{verdict.source_requests} source requests · {ms(verdict.duration_ms)}</p>
          </div>
        )}
        {replacement && (
          <button type="button" className="mt-3 flex items-center gap-1.5 text-sm font-medium text-maroon-600 hover:text-maroon-500" onClick={() => select(replacement.artifact_id)}>
            Replaced by revision {replacement.revision}
            <ArrowRight size={14} strokeWidth={1.75} aria-hidden />
          </button>
        )}
      </Head>

      {impacts.length > 0 && <Section title="What changed"><Changes impacts={impacts} /></Section>}

      {delivery && (
        <Section title="Delivered copy" meta={clock(delivery.delivered_at)}>
          <p className="text-sm text-text">To {delivery.recipient_role} by <span className="mono text-xs">{delivery.channel}</span></p>
          <p className="text-xs text-text-3">{delivery.acted_upon_at ? `Reported as acted upon at ${clock(delivery.acted_upon_at)}` : "Simulated outbox. Nothing left this machine."}</p>
          {!delivery.acted_upon_at && (
            <Button size="sm" className="mt-2" disabled={busy !== null} onClick={() => void run("Recording", () => api.actedUpon(delivery.delivery_id), () => ({ tone: "info", title: "Recorded as acted upon", body: "A later change now escalates instead of notifying." }))}>
              Report as acted upon
            </Button>
          )}
          <ReceiptCheck deliveryId={delivery.delivery_id} />
        </Section>
      )}

      <Section title="Rests on" meta={String(artifact.dependencies.length)}>
        <ul className="-mx-2 flex flex-col">
          {artifact.dependencies.map((dep) => {
            const evidence = state.evidence.find((e) => e.evidence_id === dep.ref);
            const query = state.queries.find((q) => q.query_id === dep.ref);
            const upstream = state.artifacts.find((a) => a.artifact_id === dep.ref);
            const gone = evidence ? evidence.status !== "CURRENT" : query ? query.status !== "CURRENT" : upstream ? upstream.evidence_state !== "CURRENT" : false;
            return (
              <li key={`${dep.type}-${dep.ref}`}>
                <button type="button" onClick={() => select(dep.ref)} className="flex h-9 w-full items-center gap-2 rounded-[8px] px-2 text-left transition-colors duration-150 hover:bg-wash-2">
                  <span className={cx("size-1.5 shrink-0 rounded-full", gone ? "bg-stale" : "bg-fresh")} aria-hidden />
                  <span className={cx("min-w-0 flex-1 truncate text-sm", gone ? "text-text-3 line-through decoration-stale" : "text-text")}>
                    {evidence ? `${evidence.fields.display ?? evidence.source_identity.resource_id} · ${fieldValue(evidence.fields)}` : query ? `${searchTitle(query.resource_type)} · ${query.result_count} ${query.result_count === 1 ? "record" : "records"}` : upstream ? `${draftTitle(upstream.artifact_type)} rev ${upstream.revision}` : dep.ref}
                  </span>
                  <span className="text-2xs text-text-3" title={dep.origin === "AUTO_CAPTURED" ? "The gateway recorded this read itself" : "The agent declared this"}>{dep.origin === "AUTO_CAPTURED" ? "captured" : "declared"}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </Section>

      <Fold title="Draft text" meta={artifact.generator === "fixture" ? "fixture script, not AI-generated" : artifact.generator === "llm" ? "written by Claude" : artifact.generator}>
        <pre className={cx("mono max-h-80 overflow-auto rounded-card border border-line bg-card p-3 text-xs leading-relaxed whitespace-pre-wrap", artifact.evidence_state === "CURRENT" ? "text-text" : "text-text-3")}>{artifact.content}</pre>
        {artifact.evidence_state !== "CURRENT" && <p className="mt-2 text-2xs text-text-3">Kept as history. Written from the records as they were.</p>}
      </Fold>
    </>
  );
}

function Fields({ f }: { f: Evidence["fields"] }) {
  return (
    <>
      {f.value !== undefined && f.value !== null && <Field label="Value"><span className="mono font-medium">{fieldValue(f)}</span></Field>}
      {f.conclusion && <Field label="Conclusion">{f.conclusion}</Field>}
      {f.clinical_status && <Field label="Clinical status">{f.clinical_status}</Field>}
      {f.criticality && <Field label="Criticality">{f.criticality}</Field>}
      <Field label="Source status">{f.source_status ?? "–"}</Field>
    </>
  );
}

function EvidenceInspector({ evidence, onClose }: { evidence: Evidence; onClose: () => void }) {
  const [diff, setDiff] = useState<FieldDiff[] | null>(null);
  useEffect(() => {
    let live = true;
    setDiff(null);
    if (evidence.status !== "CURRENT") api.evidenceDiff(evidence.evidence_id).then((r) => live && setDiff(r.diff)).catch(() => undefined);
    return () => { live = false; };
  }, [evidence.evidence_id, evidence.status]);
  const f = evidence.fields;
  return (
    <>
      <Head title={f.display ?? evidence.source_identity.resource_id} onClose={onClose} meta={<><span className="mono text-xs text-text-3">v{evidence.source_version}</span><Seal hash={evidence.projection_hash} /></>}>
        <p className={cx("mt-3 text-xs font-medium", evidence.status === "CURRENT" ? "text-fresh" : evidence.status === "WITHDRAWN" ? "text-stale" : "text-text-3")}>
          {evidence.status === "CURRENT" ? "Current snapshot" : evidence.status === "WITHDRAWN" ? "Withdrawn at the source" : "Replaced. Kept for the record"}
        </p>
      </Head>
      {diff && diff.length > 0 && (
        <Section title="Against the current version">
          <div className="rounded-card border border-line bg-card px-3">{diff.map((d) => <DiffRow key={d.path} label={d.label} before={d.old} after={d.new} />)}</div>
        </Section>
      )}
      <Section title="Snapshot">
        <dl>
          <Fields f={f} />
          <Field label="Effective"><span className="mono text-xs">{f.effective ?? f.recorded ?? "–"}</span></Field>
          <Field label="Retrieved"><span className="mono text-xs">{clock(evidence.fetched_at)}</span></Field>
        </dl>
      </Section>
      <Fold title="Source"><p className="mono text-xs break-all text-text-2">{evidence.source_locator}</p></Fold>
    </>
  );
}

function QueryInspector({ query, state, onClose }: { query: Query; state: DemoState; onClose: () => void }) {
  const { select } = useStore();
  const params = Object.entries(query.params).map(([k, v]) => `${k}=${v}`).join(" ");
  return (
    <>
      <Head title={searchTitle(query.resource_type)} onClose={onClose} meta={<><span className="mono text-xs text-text-3">{params || "whole patient"}</span><Seal hash={query.result_set_hash} /></>}>
        <p className={cx("mt-3 text-xs font-medium", query.status === "CURRENT" ? "text-fresh" : "text-text-3")}>{query.status === "CURRENT" ? "Current result set" : "Replaced. The search now returns a different set"}</p>
      </Head>
      <Section title="Returned" meta={String(query.result_count)}>
        <ul className="-mx-2 flex flex-col">
          {query.members.map((member) => {
            const evidence = state.evidence.find((e) => e.evidence_id === member.evidence_id);
            return (
              <li key={member.evidence_id}>
                <button type="button" onClick={() => select(member.evidence_id)} className="flex h-9 w-full items-center gap-2 rounded-[8px] px-2 text-left transition-colors duration-150 hover:bg-wash-2">
                  <span className="min-w-0 flex-1 truncate text-sm text-text">{evidence?.fields.display ?? member.resource_id}</span>
                  <Id>{member.resource_id}</Id>
                </button>
              </li>
            );
          })}
          {query.members.length === 0 && <li className="px-2 text-sm text-text-3">No records</li>}
        </ul>
      </Section>
    </>
  );
}

function SourceInspector({ source, onClose }: { source: Source; onClose: () => void }) {
  const down = source.availability && source.availability !== "OK";
  return (
    <>
      <Head title={source.fields.display ?? source.resource_id} onClose={onClose} meta={<Id>{source.ref}</Id>}>
        <p className={cx("mt-3 text-xs font-medium", down ? "text-hold" : "text-text-2")}>{down ? reason(source.availability!) : source.tracked ? "Chart record, tracked by the gateway" : "Chart record. No agent has read it"}</p>
      </Head>
      <Section title="On the chart now">
        <dl>
          <Fields f={source.fields} />
          <Field label="Version"><span className="mono">v{source.version}</span></Field>
          <Field label="Last checked"><span className="mono text-xs">{clock(source.last_checked_at)}</span></Field>
        </dl>
      </Section>
    </>
  );
}

export function Inspector({ state, onReview, onClose }: { state: DemoState; onReview: (artifactId: string) => void; onClose: () => void }) {
  const { selected } = useStore();
  const artifact = state.artifacts.find((a) => a.artifact_id === selected);
  const evidence = state.evidence.find((e) => e.evidence_id === selected);
  const query = state.queries.find((q) => q.query_id === selected);
  const source = state.sources.find((s) => s.ref === selected);
  return (
    <div className="h-full overflow-y-auto" key={selected ?? "none"}>
      {artifact ? <DraftInspector artifact={artifact} state={state} onReview={onReview} onClose={onClose} />
        : evidence ? <EvidenceInspector evidence={evidence} onClose={onClose} />
        : query ? <QueryInspector query={query} state={state} onClose={onClose} />
        : source ? <SourceInspector source={source} onClose={onClose} />
        : <Head title="No longer in this workspace" onClose={onClose} />}
    </div>
  );
}
