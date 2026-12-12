import { BellRing, Check, Inbox, Siren, Stamp, UserCheck, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type DemoState, type Notice, type Review, type ReviewPacket } from "../api";
import { Button, clock, cx, draftTitle, Empty, fieldValue, ICON, Id, Panel, PanelHead, reason, Seal, State } from "../components/ui";
import { useStore } from "../store";
import { Changes } from "./Inspector";

const KIND: Record<string, { label: string; say: string }> = {
  DRAFT_APPROVAL: { label: "Draft approval", say: "A new draft. Approval covers this revision and the evidence it rests on now." },
  IMPACT_REVIEW: { label: "Impact review", say: "Evidence under this draft changed. Approval cannot make stale evidence current: regenerate, then review the new revision." },
  REPLACEMENT_APPROVAL: { label: "Replacement approval", say: "A regenerated revision. It was written from fresh evidence and has not been approved by anyone." },
};

function titleOf(state: DemoState, artifactId: string): string {
  const artifact = state.artifacts.find((a) => a.artifact_id === artifactId);
  return artifact ? `${draftTitle(artifact.artifact_type)} · rev ${artifact.revision}` : artifactId;
}

function ReviewRow({ review, state, active, onOpen }: { review: Review; state: DemoState; active: boolean; onOpen: () => void }) {
  const artifact = state.artifacts.find((a) => a.artifact_id === review.artifact_id);
  return (
    <li>
      <button type="button" onClick={onOpen} aria-current={active ? "true" : undefined}
        className={cx("flex w-full flex-col gap-1 rounded-control px-3 py-2 text-left transition-colors duration-150", active ? "bg-[rgb(255_236_238/0.09)]" : "hover:bg-[rgb(255_236_238/0.05)]")}>
        <span className="flex items-baseline justify-between gap-2">
          <span className="truncate text-sm text-text">{titleOf(state, review.artifact_id)}</span>
          <span className="mono shrink-0 text-2xs text-text-3">{clock(review.reviewed_at ?? review.created_at)}</span>
        </span>
        <span className="flex items-center justify-between gap-2">
          <span className="text-xs text-text-3">{KIND[review.kind]?.label ?? review.kind}{review.disposition ? ` · ${review.disposition.toLowerCase().replaceAll("_", " ")}` : ""}</span>
          {artifact && <State kind="evidence" value={artifact.evidence_state} />}
        </span>
      </button>
    </li>
  );
}

function NoticeRow({ notice, state, onOpen }: { notice: Notice; state: DemoState; onOpen: () => void }) {
  const { run, busy, reviewer } = useStore();
  const delivery = state.deliveries.find((d) => d.delivery_id === notice.delivery_id);
  const escalation = notice.kind === "ESCALATION";
  const Icon = escalation ? Siren : BellRing;
  return (
    <li className="glass-inset rounded-card p-3">
      <div className="flex items-start gap-2.5">
        <Icon {...ICON} className={cx("mt-0.5 shrink-0", notice.state === "OPEN" ? (escalation ? "text-stale" : "text-hold") : "text-text-3")} aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-sm text-text">{escalation ? "Escalation: copy was acted upon" : "Notice: delivered copy is outdated"}</p>
          <button type="button" onClick={onOpen} className="text-left text-xs text-maroon-300 hover:text-text">{titleOf(state, notice.artifact_id)}</button>
          <p className="text-xs text-text-3">
            {delivery ? <>Sent to {delivery.recipient_role} at <span className="mono">{clock(delivery.delivered_at)}</span>. </> : null}
            Routed to {notice.assigned_role}.
          </p>
          {notice.state === "ACKNOWLEDGED"
            ? <p className="mt-1 flex items-center gap-1.5 text-xs text-current"><Check size={14} strokeWidth={1.75} aria-hidden />Acknowledged by {notice.acknowledged_by} at <span className="mono">{clock(notice.acknowledged_at)}</span></p>
            : (
              <div className="mt-2 flex items-center gap-2">
                <Button size="sm" disabled={busy !== null || !reviewer} onClick={() => void run("Acknowledgement", () => api.acknowledge(notice.notice_id, "Seen in the review queue"), () => ({ tone: "ok", title: "Acknowledgement recorded", body: "The gateway keeps who acknowledged and when." }))}>
                  Acknowledge
                </Button>
                {!reviewer && <span className="text-2xs text-text-3">Needs the reviewer role</span>}
              </div>
            )}
        </div>
      </div>
    </li>
  );
}

function Packet({ packet, onDecided }: { packet: ReviewPacket; onDecided: () => void }) {
  const { run, busy, reviewer, setReviewer, mode } = useStore();
  const [note, setNote] = useState("");
  const { artifact, review } = packet;
  const kind = review ? KIND[review.kind] : null;
  const open = review?.state === "OPEN";

  const decide = (decision: "approve" | "reject") => {
    if (!review) return;
    void run(decision === "approve" ? "Approval" : "Rejection", () => api.decide(review.review_id, decision, note), () => ({
      tone: decision === "approve" ? "ok" : "info",
      title: decision === "approve" ? "Revision approved" : "Revision rejected",
      body: decision === "approve" ? "Approval is bound to this revision's content fingerprint and its evidence." : undefined,
    })).then(() => { setNote(""); onDecided(); });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <header className="px-5 pt-5 pb-4">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h2 className="text-lg font-medium text-text">{draftTitle(artifact.artifact_type)}</h2>
            <span className="mono text-xs text-text-3">rev {artifact.revision}</span>
            <Seal hash={artifact.content_sha256} />
          </div>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-2">
            <State kind="evidence" value={artifact.evidence_state} />
            <State kind="review" value={artifact.review_state} />
            <State kind="delivery" value={artifact.delivery_state} />
          </div>
          {kind && <p className="mt-3 max-w-2xl text-sm text-text-2"><span className="text-text">{kind.label}.</span> {kind.say}</p>}
        </header>

        {packet.approve_blocked_reason && (
          <div className="mx-5 mb-4 rounded-card border border-stale/40 bg-[rgb(240_112_79/0.07)] px-4 py-3">
            <p className="text-sm text-text">{packet.approve_blocked_reason}</p>
            {packet.reason_codes.map((code) => <p key={code} className="text-xs text-text-2">{reason(code)} <Id>{code}</Id></p>)}
            {!packet.replacement && artifact.evidence_state !== "SUPERSEDED" && (
              <Button size="sm" className="mt-3" disabled={busy !== null} onClick={() => void run("Regeneration", () => api.regenerate(artifact.artifact_id, mode), (r) => r.ok ? { tone: "ok", title: "New revision registered", body: "It is in the queue for review." } : { tone: "hold", title: "The agent could not finish", body: r.error ?? undefined }).then(onDecided)}>
                Regenerate from fresh evidence
              </Button>
            )}
            {packet.replacement && <p className="mt-2 text-xs text-text-2">Revision {packet.replacement.revision} replaces it and is in the queue.</p>}
          </div>
        )}

        <div className="grid grid-cols-1 gap-x-8 border-t border-line 2xl:grid-cols-2">
          <section className="px-5 py-4">
            <h3 className="mb-2 text-xs font-medium text-text-2">Draft text <span className="font-normal text-text-3">· {artifact.generator === "fixture" ? "fixture runner, not AI-generated" : artifact.generator === "llm" ? "written by Claude" : artifact.generator}</span></h3>
            <pre className={cx("glass-inset mono max-h-[420px] overflow-auto rounded-card p-3 text-xs leading-relaxed whitespace-pre-wrap", artifact.evidence_state === "CURRENT" ? "text-text" : "text-text-3")}>{artifact.content}</pre>
            {artifact.evidence_state !== "CURRENT" && <p className="mt-2 text-2xs text-text-3">Historical content. It reflects records as they were when it was written.</p>}
          </section>

          <section className="border-t border-line px-5 py-4 2xl:border-t-0">
            <h3 className="mb-2 text-xs font-medium text-text-2">Evidence it rests on</h3>
            <table className="w-full border-collapse">
              <tbody>
                {packet.evidence.map((e) => (
                  <tr key={e.evidence_id} className="h-9 border-t border-line first:border-t-0">
                    <td className="pr-2 text-sm text-text">{e.fields.display ?? e.source_identity.resource_id}</td>
                    <td className={cx("mono pr-2 text-sm whitespace-nowrap", e.status === "CURRENT" ? "text-text" : "text-text-3 line-through decoration-stale/60")}>{fieldValue(e.fields)}</td>
                    <td className={cx("pr-2 text-xs whitespace-nowrap", e.status === "CURRENT" ? "text-current" : "text-stale")}>{e.status === "CURRENT" ? "current" : e.status.toLowerCase()}</td>
                    <td className="pr-2 text-2xs whitespace-nowrap text-text-3">{e.origin === "AUTO_CAPTURED" ? "captured" : "declared"}</td>
                    <td className="text-right"><Seal hash={e.projection_hash} /></td>
                  </tr>
                ))}
                {packet.queries.map((q) => (
                  <tr key={q.query_id} className="h-9 border-t border-line first:border-t-0">
                    <td className="pr-2 text-sm text-text">{q.resource_type} search</td>
                    <td className="mono pr-2 text-sm whitespace-nowrap text-text">{q.result_count} {q.result_count === 1 ? "record" : "records"}</td>
                    <td className={cx("pr-2 text-xs whitespace-nowrap", q.status === "CURRENT" ? "text-current" : "text-stale")}>{q.status === "CURRENT" ? "current" : "result set changed"}</td>
                    <td className="pr-2 text-2xs text-text-3">captured</td>
                    <td className="text-right"><Seal hash={q.result_set_hash} /></td>
                  </tr>
                ))}
                {packet.upstream_artifacts.map((u) => (
                  <tr key={u.artifact_id} className="h-9 border-t border-line first:border-t-0">
                    <td className="pr-2 text-sm text-text">{draftTitle(u.artifact_type)} rev {u.revision}</td>
                    <td className="pr-2 text-xs text-text-3">built on</td>
                    <td className="pr-2" colSpan={2}><State kind="evidence" value={u.evidence_state} /></td>
                    <td className="text-right"><Seal hash={u.content_sha256} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
            {packet.impacts.length > 0 && (
              <>
                <h3 className="mt-5 mb-2 text-xs font-medium text-text-2">What changed</h3>
                <Changes impacts={packet.impacts} />
              </>
            )}
          </section>
        </div>
      </div>

      <footer className="shrink-0 border-t border-line px-5 py-4">
        {!review ? <p className="text-sm text-text-3">Nothing to decide for this revision</p>
          : !open ? (
            <p className="text-sm text-text-2">
              Decided: <span className="text-text">{review.disposition?.toLowerCase().replaceAll("_", " ")}</span>
              {review.reviewer_id && <> by {review.reviewer_id}</>} at <span className="mono">{clock(review.reviewed_at)}</span>
              {review.note && <span className="text-text-3"> · “{review.note}”</span>}
            </p>
          ) : (
            <div className="flex flex-col gap-3 md:flex-row md:items-center">
              <label className="min-w-0 flex-1">
                <span className="sr-only">Note for the record</span>
                <input value={note} onChange={(event) => setNote(event.target.value)} maxLength={400} placeholder="Note for the record (optional)"
                  className="h-9 w-full rounded-control border border-line-strong bg-[rgb(13_6_7/0.5)] px-3 text-sm text-text placeholder:text-text-3" />
              </label>
              {reviewer ? (
                <div className="flex items-center gap-2">
                  <Button icon={X} disabled={busy !== null} onClick={() => decide("reject")}>Reject</Button>
                  <Button variant="primary" icon={Check} disabled={busy !== null || !packet.can_approve} title={packet.can_approve ? undefined : "Evidence is not current"} onClick={() => decide("approve")}>Approve this revision</Button>
                </div>
              ) : (
                <Button variant="primary" icon={UserCheck} disabled={busy !== null} onClick={() => void setReviewer(true)}>Act as reviewer to decide</Button>
              )}
            </div>
          )}
        <p className="mt-2 text-2xs text-text-3">{packet.side_effects} Approval is a console action for a human. It is not exposed to agents as a tool.</p>
      </footer>
    </div>
  );
}

export function ReviewQueue({ focus }: { focus: string | null }) {
  const { state, notify } = useStore();
  const [artifactId, setArtifactId] = useState<string | null>(focus);
  const [packet, setPacket] = useState<ReviewPacket | null>(null);

  const open = state?.reviews.filter((r) => r.state === "OPEN") ?? [];
  const decided = state?.reviews.filter((r) => r.state !== "OPEN").slice(0, 8) ?? [];
  const notices = state?.notices ?? [];

  useEffect(() => { if (focus) setArtifactId(focus); }, [focus]);
  useEffect(() => {
    if (!artifactId && open.length) setArtifactId(open[0].artifact_id);
  }, [artifactId, open]);

  const version = state?.artifacts.find((a) => a.artifact_id === artifactId);
  const stamp = `${artifactId}|${version?.evidence_state}|${version?.review_state}|${state?.impacts.length}`;
  const load = useCallback(() => {
    if (!artifactId) { setPacket(null); return; }
    api.openReview(artifactId).then(setPacket).catch((error: Error) => { setPacket(null); notify({ tone: "hold", title: "Could not open the review", body: error.message }); });
  }, [artifactId, notify]);
  useEffect(() => { load(); }, [load, stamp]);

  if (!state) return null;
  return (
    <div className="flex h-full min-h-0 flex-col gap-4">
      <header>
        <h1 className="text-xl font-medium text-text">Review queue</h1>
        <p className="text-xs text-text-3">Where a human decides. Drafts waiting for approval, and delivered copies whose evidence changed afterwards.</p>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 xl:grid-cols-[360px_minmax(0,1fr)]">
        <div className="flex min-h-0 flex-col gap-4 xl:overflow-y-auto">
          <Panel>
            <PanelHead title="Awaiting review" meta={String(open.length)} />
            {open.length === 0
              ? <div className="h-28"><Empty icon={Inbox} title="No drafts are waiting" /></div>
              : <ul className="flex flex-col gap-0.5 p-1.5">{open.map((r) => <ReviewRow key={r.review_id} review={r} state={state} active={r.artifact_id === artifactId} onOpen={() => setArtifactId(r.artifact_id)} />)}</ul>}
          </Panel>

          <Panel>
            <PanelHead title="Delivered copies" meta={`${notices.filter((n) => n.state === "OPEN").length} open`} />
            {notices.length === 0
              ? <div className="px-4 py-5 text-xs text-text-3">Nothing yet. When evidence changes under a copy that already left, the recipient is told here. If the copy was acted upon, it escalates to clinical safety review. The gateway cannot undo a clinical action.</div>
              : <ul className="flex flex-col gap-2 p-3">{notices.map((n) => <NoticeRow key={n.notice_id} notice={n} state={state} onOpen={() => setArtifactId(n.artifact_id)} />)}</ul>}
          </Panel>

          {decided.length > 0 && (
            <Panel>
              <PanelHead title="Decided" meta={String(decided.length)} />
              <ul className="flex flex-col gap-0.5 p-1.5">{decided.map((r) => <ReviewRow key={r.review_id} review={r} state={state} active={r.artifact_id === artifactId} onOpen={() => setArtifactId(r.artifact_id)} />)}</ul>
            </Panel>
          )}
        </div>

        <Panel className="flex min-h-[480px] flex-col overflow-hidden xl:min-h-0">
          {packet && packet.artifact.artifact_id === artifactId
            ? <Packet key={`${packet.artifact.artifact_id}-${packet.review?.review_id}`} packet={packet} onDecided={load} />
            : <Empty icon={Stamp} title={artifactId ? "Opening the review" : "Select a draft to review"}>{artifactId ? undefined : "The packet shows the draft, every record it rests on with its fingerprint, and what changed."}</Empty>}
        </Panel>
      </div>
    </div>
  );
}
