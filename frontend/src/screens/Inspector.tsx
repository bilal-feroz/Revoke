import { ArrowRight, MousePointerClick, RotateCcw, ScrollText, Send, ShieldCheck, Stamp } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Artifact, type DemoState, type Evidence, type FieldDiff, type ImpactView, type Query, type Source, type Validation } from "../api";
import { Button, clock, cx, DiffRow, draftTitle, Empty, EVIDENCE, Field, fieldValue, Id, ms, reason, Seal, State } from "../components/ui";
import { useStore } from "../store";

function Section({ title, meta, children }: { title: string; meta?: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-line px-4 py-4 first:border-t-0">
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <h3 className="text-xs font-medium text-text-2">{title}</h3>
        {meta && <span className="mono text-2xs text-text-3">{meta}</span>}
      </div>
      {children}
    </section>
  );
}

export function Changes({ impacts }: { impacts: ImpactView[] }) {
  return (
    <div className="flex flex-col gap-3">
      {impacts.map((impact) => (
        <div key={impact.impact_id} className="glass-inset rounded-card px-3 py-2">
          <div className="flex items-baseline justify-between gap-3 pb-1">
            <span className="text-sm text-text">{reason(impact.reason_code)}</span>
            <span className="mono text-2xs text-text-3">{clock(impact.created_at)}</span>
          </div>
          <div className="mono flex flex-wrap items-center gap-1 pb-2 text-2xs text-text-3">
            {impact.dependency_path.map((hop, index) => (
              <span key={`${hop}-${index}`} className="flex items-center gap-1">
                {index > 0 && <ArrowRight size={10} strokeWidth={1.5} aria-hidden />}
                {hop}
              </span>
            ))}
          </div>
          {impact.diff.map((d) => <DiffRow key={d.path} label={d.label} before={d.old} after={d.new} />)}
          {impact.query_change && (
            <div className="border-t border-line pt-2 text-sm">
              <span className="mono text-text-3">{impact.query_change.old_count} → {impact.query_change.new_count} records</span>
              {impact.query_change.added.map((m) => <p key={m.resource_id} className="text-text">Added: {m.fields.display ?? m.resource_id} <Id>{m.resource_id}</Id></p>)}
              {impact.query_change.removed.map((m) => <p key={m.resource_id} className="text-text">Removed: {m.fields.display ?? m.resource_id} <Id>{m.resource_id}</Id></p>)}
              {impact.query_change.modified.map((m) => <p key={m.resource_id} className="text-text">Changed: {m.fields.display ?? m.resource_id} <Id>{m.resource_id}</Id></p>)}
            </div>
          )}
          {impact.source && (
            <p className="pt-2 text-2xs text-text-3">
              Found by {impact.source.cause.replace("_", " ")}{impact.source.detection_ms !== null && <> in <span className="mono">{ms(impact.source.detection_ms)}</span></>}
            </p>
          )}
        </div>
      ))}
    </div>
  );
}

function DraftInspector({ artifact, state, onReview }: { artifact: Artifact; state: DemoState; onReview: (artifactId: string) => void }) {
  const { run, busy, mode, select } = useStore();
  const [impacts, setImpacts] = useState<ImpactView[]>([]);
  const [verdict, setVerdict] = useState<Validation | null>(null);
  const impactCount = state.impacts.filter((i) => i.artifact_id === artifact.artifact_id).length;
  const delivery = state.deliveries.find((d) => d.artifact_id === artifact.artifact_id);
  const replacement = state.artifacts.find((a) => a.supersedes_artifact_id === artifact.artifact_id);
  const spec = EVIDENCE[artifact.evidence_state];

  useEffect(() => {
    let live = true;
    setVerdict(null);
    api.impacts(artifact.artifact_id).then((r) => live && setImpacts(r.impacts)).catch(() => live && setImpacts([]));
    return () => { live = false; };
  }, [artifact.artifact_id, artifact.evidence_state, impactCount]);

  const canRegenerate = artifact.evidence_state === "STALE" || artifact.evidence_state === "UNVERIFIED" || artifact.review_state === "REJECTED";
  return (
    <>
      <header className="px-4 pt-4 pb-3">
        <div className="flex items-baseline justify-between gap-3">
          <h2 className="text-lg font-medium text-text">{draftTitle(artifact.artifact_type)}</h2>
          <span className="mono text-xs text-text-3">rev {artifact.revision}</span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
          <Id>{artifact.artifact_id}</Id>
          <Seal hash={artifact.content_sha256} />
        </div>
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2">
          <State kind="evidence" value={artifact.evidence_state} />
          <State kind="review" value={artifact.review_state} />
          <State kind="delivery" value={artifact.delivery_state} />
        </div>
        <p className="mt-2 text-xs text-text-3">{spec.meaning}</p>
      </header>

      <Section title="Gate">
        <div className="flex flex-wrap gap-2">
          <Button size="sm" icon={ShieldCheck} disabled={busy !== null} onClick={() => void run("Gate check", () => api.validate(artifact.artifact_id, "export")).then((v) => v && setVerdict(v))}>
            Check gate
          </Button>
          <Button size="sm" icon={Send} disabled={busy !== null} onClick={() => void run("Delivery request", () => api.deliver(artifact.artifact_id), () => ({ tone: "ok", title: "Released through the gate", body: "Synthetic outbox only. A signed receipt was issued." }))}>
            Request delivery
          </Button>
          {canRegenerate && !replacement && (
            <Button size="sm" icon={RotateCcw} disabled={busy !== null} onClick={() => void run("Regeneration", () => api.regenerate(artifact.artifact_id, mode), (r) => { if (r.ok && r.artifact_id) select(r.artifact_id); return r.ok ? { tone: "ok", title: "New revision registered", body: `${r.label}. It needs human review before it can go out.` } : { tone: "hold", title: "The agent could not finish", body: r.error ?? undefined }; })}>
              Regenerate
            </Button>
          )}
          {artifact.evidence_state !== "SUPERSEDED" && artifact.review_state !== "APPROVED" && (
            <Button size="sm" icon={Stamp} disabled={busy !== null} onClick={() => onReview(artifact.artifact_id)}>Review</Button>
          )}
        </div>
        {verdict && (
          <div className={cx("glass-inset rise mt-3 rounded-card px-3 py-2", verdict.permitted ? "border-current/40" : "border-stale/40")}>
            <p className={cx("text-sm font-medium", verdict.permitted ? "text-current" : "text-stale")}>{verdict.permitted ? "Export permitted" : "Export refused"}</p>
            {verdict.reason_codes.map((code) => <p key={code} className="text-sm text-text-2">{reason(code)} <Id>{code}</Id></p>)}
            <p className="mono pt-1 text-2xs text-text-3">{verdict.source_requests} source requests · {ms(verdict.duration_ms)}</p>
          </div>
        )}
        {replacement && (
          <button type="button" className="mt-3 flex items-center gap-2 text-sm text-maroon-300 hover:text-text" onClick={() => select(replacement.artifact_id)}>
            Replaced by revision {replacement.revision}
            <ArrowRight size={14} strokeWidth={1.5} aria-hidden />
          </button>
        )}
      </Section>

      {artifact.reason_codes.length > 0 && (
        <Section title="Why it is held">
          <ul className="flex flex-col gap-1">
            {artifact.reason_codes.map((code) => <li key={code} className="text-sm text-text">{reason(code)} <Id>{code}</Id></li>)}
          </ul>
        </Section>
      )}

      {impacts.length > 0 && <Section title="What changed" meta={`${impacts.length}`}><Changes impacts={impacts} /></Section>}

      {delivery && (
        <Section title="Delivered copy" meta={clock(delivery.delivered_at)}>
          <dl>
            <Field label="Channel"><span className="mono text-xs">{delivery.channel}</span> to {delivery.recipient_role}</Field>
            <Field label="Receipt"><span className="mono text-xs break-all text-text-2">{delivery.receipt.slice(0, 22)}…</span></Field>
            <Field label="Acted upon">{delivery.acted_upon_at ? clock(delivery.acted_upon_at) : "Not reported"}</Field>
          </dl>
          {!delivery.acted_upon_at && (
            <Button size="sm" className="mt-2" disabled={busy !== null} onClick={() => void run("Acted-upon report", () => api.actedUpon(delivery.delivery_id), () => ({ tone: "info", title: "Recorded as acted upon", body: "A later change to its evidence now escalates instead of notifying." }))}>
              Report as acted upon
            </Button>
          )}
          <p className="mt-2 text-2xs text-text-3">Simulated receiving system. Nothing left this machine.</p>
        </Section>
      )}

      <Section title="Rests on" meta={`${artifact.dependencies.length}`}>
        <ul className="flex flex-col">
          {artifact.dependencies.map((dep) => {
            const evidence = state.evidence.find((e) => e.evidence_id === dep.ref);
            const query = state.queries.find((q) => q.query_id === dep.ref);
            const upstream = state.artifacts.find((a) => a.artifact_id === dep.ref);
            const gone = evidence ? evidence.status !== "CURRENT" : query ? query.status !== "CURRENT" : upstream ? upstream.evidence_state !== "CURRENT" : false;
            return (
              <li key={`${dep.type}-${dep.ref}`}>
                <button type="button" onClick={() => select(dep.ref)} className="flex h-9 w-full items-center gap-2 rounded-control px-2 text-left transition-colors duration-150 hover:bg-[rgb(255_236_238/0.06)]">
                  <span className={cx("size-1.5 shrink-0 rounded-full", gone ? "bg-stale" : "bg-current")} aria-hidden />
                  <span className="min-w-0 flex-1 truncate text-sm text-text">
                    {evidence ? `${evidence.fields.display ?? evidence.source_identity.resource_id} · ${fieldValue(evidence.fields)}` : query ? `${query.resource_type} search · ${query.result_count}` : upstream ? `${draftTitle(upstream.artifact_type)} rev ${upstream.revision}` : dep.ref}
                  </span>
                  <span className="text-2xs text-text-3">{dep.origin === "AUTO_CAPTURED" ? "captured" : "declared"}</span>
                </button>
              </li>
            );
          })}
        </ul>
        <p className="mt-2 text-2xs text-text-3">Captured means the gateway recorded the read itself. It does not depend on the agent declaring it.</p>
      </Section>

      <Section title="Draft text" meta={artifact.generator === "fixture" ? "fixture runner, not AI-generated" : artifact.generator === "llm" ? "written by Claude" : artifact.generator}>
        <pre className={cx("glass-inset mono max-h-72 overflow-auto rounded-card p-3 text-xs leading-relaxed whitespace-pre-wrap", artifact.evidence_state === "CURRENT" ? "text-text-2" : "text-text-3")}>{artifact.content}</pre>
        {artifact.evidence_state !== "CURRENT" && <p className="mt-2 text-2xs text-text-3">Shown as history. This text reflects records as they were when it was written.</p>}
      </Section>
    </>
  );
}

function EvidenceInspector({ evidence }: { evidence: Evidence }) {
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
      <header className="px-4 pt-4 pb-3">
        <h2 className="text-lg font-medium text-text">{f.display ?? evidence.source_identity.resource_id}</h2>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1"><Id>{evidence.evidence_id}</Id><Seal hash={evidence.projection_hash} /></div>
        <p className={cx("mt-3 text-xs font-medium", evidence.status === "CURRENT" ? "text-current" : evidence.status === "WITHDRAWN" ? "text-stale" : "text-text-3")}>
          {evidence.status === "CURRENT" ? "Current snapshot" : evidence.status === "WITHDRAWN" ? "Withdrawn at the source" : "Superseded snapshot, kept for the record"}
        </p>
      </header>
      {diff && diff.length > 0 && (
        <Section title="Against the current version">
          <div className="glass-inset rounded-card px-3">{diff.map((d) => <DiffRow key={d.path} label={d.label} before={d.old} after={d.new} />)}</div>
        </Section>
      )}
      <Section title="Snapshot">
        <dl>
          {f.value !== undefined && f.value !== null && <Field label="Value"><span className="mono">{fieldValue(f)}</span></Field>}
          {f.conclusion && <Field label="Conclusion">{f.conclusion}</Field>}
          {f.clinical_status && <Field label="Clinical status">{f.clinical_status}</Field>}
          {f.criticality && <Field label="Criticality">{f.criticality}</Field>}
          <Field label="Source status">{f.source_status ?? "–"}</Field>
          <Field label="Effective"><span className="mono text-xs">{f.effective ?? f.recorded ?? "–"}</span></Field>
          <Field label="Source version"><span className="mono">v{evidence.source_version}</span></Field>
          <Field label="Retrieved"><span className="mono text-xs">{clock(evidence.fetched_at)}</span></Field>
          <Field label="Locator"><span className="mono text-xs break-all text-text-2">{evidence.source_locator}</span></Field>
        </dl>
        <p className="mt-2 text-2xs text-text-3">The fingerprint covers clinical fields only. A new source version with the same clinical content keeps the same fingerprint.</p>
      </Section>
    </>
  );
}

function QueryInspector({ query, state }: { query: Query; state: DemoState }) {
  const { select } = useStore();
  return (
    <>
      <header className="px-4 pt-4 pb-3">
        <h2 className="text-lg font-medium text-text">{query.resource_type} search</h2>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1"><Id>{query.query_id}</Id><Seal hash={query.result_set_hash} /></div>
        <p className={cx("mt-3 text-xs font-medium", query.status === "CURRENT" ? "text-current" : "text-text-3")}>{query.status === "CURRENT" ? "Current result set" : "Superseded: the search now returns a different set"}</p>
      </header>
      <Section title="Result set" meta={`${query.result_count}`}>
        <ul className="flex flex-col">
          {query.members.map((member) => {
            const evidence = state.evidence.find((e) => e.evidence_id === member.evidence_id);
            return (
              <li key={member.evidence_id}>
                <button type="button" onClick={() => select(member.evidence_id)} className="flex h-9 w-full items-center gap-2 rounded-control px-2 text-left transition-colors duration-150 hover:bg-[rgb(255_236_238/0.06)]">
                  <span className="min-w-0 flex-1 truncate text-sm text-text">{evidence?.fields.display ?? member.resource_id}</span>
                  <Id>{member.resource_id}</Id>
                </button>
              </li>
            );
          })}
          {query.members.length === 0 && <li className="text-sm text-text-3">No records returned</li>}
        </ul>
      </Section>
      <Section title="Search">
        <dl>
          <Field label="Scope">Patient and encounter of the run, set by the gateway</Field>
          <Field label="Parameters"><span className="mono text-xs">{Object.entries(query.params).map(([k, v]) => `${k}=${v}`).join(" ") || "none"}</span></Field>
          <Field label="Last checked"><span className="mono text-xs">{clock(query.last_checked_at)}</span></Field>
        </dl>
        <p className="mt-2 text-2xs text-text-3">Tracked so that a record added or removed later invalidates drafts built from this list, even when no record they read has changed.</p>
      </Section>
    </>
  );
}

function SourceInspector({ source }: { source: Source }) {
  const f = source.fields;
  return (
    <>
      <header className="px-4 pt-4 pb-3">
        <h2 className="text-lg font-medium text-text">{f.display ?? source.resource_id}</h2>
        <Id>{source.ref}</Id>
        <p className={cx("mt-3 text-xs font-medium", source.availability && source.availability !== "OK" ? "text-hold" : "text-text-2")}>
          {source.availability && source.availability !== "OK" ? reason(source.availability) : "Chart record in the synthetic hospital"}
        </p>
      </header>
      <Section title="As the source has it now">
        <dl>
          {f.value !== undefined && f.value !== null && <Field label="Value"><span className="mono">{fieldValue(f)}</span></Field>}
          {f.conclusion && <Field label="Conclusion">{f.conclusion}</Field>}
          {f.clinical_status && <Field label="Clinical status">{f.clinical_status}</Field>}
          <Field label="Source status">{f.source_status ?? "–"}</Field>
          <Field label="Version"><span className="mono">v{source.version}</span> <span className="text-text-3">of {source.versions}</span></Field>
          <Field label="Last updated"><span className="mono text-xs">{clock(source.last_updated)}</span></Field>
          <Field label="Last checked"><span className="mono text-xs">{clock(source.last_checked_at)}</span></Field>
        </dl>
      </Section>
    </>
  );
}

function Overview({ state }: { state: DemoState }) {
  const m = state.metrics;
  const rows: [string, string][] = [
    ["Drafts registered", String(m.artifacts_total)],
    ["Stale", String(m.artifacts_by_evidence_state.STALE)],
    ["Unverified", String(m.artifacts_by_evidence_state.UNVERIFIED)],
    ["Gate checks", String(m.gate_checks)],
    ["Stale delivery attempts refused", m.stale_delivery_attempts ? `${m.stale_delivery_attempts_refused} of ${m.stale_delivery_attempts}` : "N/A"],
    ["Deliveries released", String(m.deliveries)],
    ["Source requests", String(m.source_requests)],
    ["Change to flag, median", m.detection_samples ? ms(m.detection_ms_median) : "N/A"],
  ];
  return (
    <>
      <header className="px-4 pt-4 pb-3">
        <h2 className="text-lg font-medium text-text">This workspace</h2>
        <p className="mt-1 text-xs text-text-3">{state.workspace.hospital_name}. Patient <span className="mono">{state.workspace.patient_id}</span>, encounter <span className="mono">{state.workspace.encounter_id}</span>. Synthetic records only.</p>
      </header>
      <Section title="Counted since the last reset">
        <dl>
          {rows.map(([label, value]) => (
            <div key={label} className="flex h-8 items-center justify-between border-t border-line first:border-t-0">
              <dt className="text-sm text-text-2">{label}</dt>
              <dd className="mono text-sm text-text">{value}</dd>
            </div>
          ))}
        </dl>
      </Section>
      <Section title="Reading the graph">
        <Empty icon={MousePointerClick} title="Select a record, a snapshot or a draft">It opens here with its fingerprint, what it rests on and what changed.</Empty>
      </Section>
    </>
  );
}

export function Inspector({ state, onReview }: { state: DemoState; onReview: (artifactId: string) => void }) {
  const { selected } = useStore();
  const artifact = state.artifacts.find((a) => a.artifact_id === selected);
  const evidence = state.evidence.find((e) => e.evidence_id === selected);
  const query = state.queries.find((q) => q.query_id === selected);
  const source = state.sources.find((s) => s.ref === selected);
  return (
    <div className="h-full overflow-y-auto" key={selected ?? "overview"}>
      {artifact ? <DraftInspector artifact={artifact} state={state} onReview={onReview} />
        : evidence ? <EvidenceInspector evidence={evidence} />
        : query ? <QueryInspector query={query} state={state} />
        : source ? <SourceInspector source={source} />
        : <Overview state={state} />}
      {!artifact && !evidence && !query && !source && selected && <Empty icon={ScrollText} title="That item is no longer in this workspace" />}
    </div>
  );
}
