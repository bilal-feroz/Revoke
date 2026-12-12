import { BellRing, Check, Inbox, RotateCcw, Siren, Stamp, UserCheck, X } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, type DemoState, type Notice, type Review, type ReviewPacket } from "../api";
import { Button, clock, cx, draftTitle, Empty, fieldValue, ICON, reason, Seal, searchTitle, State } from "../components/ui";
import { useStore } from "../store";
import { Changes } from "./Inspector";

const KIND: Record<string, { label: string; say: string }> = {
  DRAFT_APPROVAL: { label: "New draft", say: "Approval covers this revision and the evidence under it now" },
  IMPACT_REVIEW: { label: "Evidence changed", say: "Approval cannot make stale evidence current. Regenerate, then review the new revision" },
  REPLACEMENT_APPROVAL: { label: "Regenerated", say: "Written from fresh evidence. Nobody has approved it yet" },
};

function titleOf(state: DemoState, artifactId: string): string {
  const artifact = state.artifacts.find((a) => a.artifact_id === artifactId);
  return artifact ? `${draftTitle(artifact.artifact_type)} · rev ${artifact.revision}` : artifactId;
}

function Group({ title, count, children }: { title: string; count: number; children: ReactNode }) {
  return (
    <section className="border-t border-line px-2 pt-3 pb-2 first:border-t-0">
      <h2 className="flex items-baseline gap-2 px-2 pb-1 text-xs font-medium text-text-2">{title}<span className="mono text-2xs font-normal text-text-3">{count}</span></h2>
      {children}
    </section>
  );
}

function ReviewRow({ review, state, active, onOpen }: { review: Review; state: DemoState; active: boolean; onOpen: () => void }) {
  const artifact = state.artifacts.find((a) => a.artifact_id === review.artifact_id);
  return (
    <li>
      <button type="button" onClick={onOpen} aria-current={active ? "true" : undefined}
        className={cx("flex w-full flex-col gap-0.5 rounded-control px-2 py-2 text-left transition-colors duration-150", active ? "bg-maroon-100" : "hover:bg-wash-2")}>
        <span className="flex items-baseline justify-between gap-2">
          <span className="truncate text-sm font-medium text-text">{titleOf(state, review.artifact_id)}</span>
          <span className="mono shrink-0 text-2xs text-text-3">{clock(review.reviewed_at ?? review.created_at)}</span>
        </span>
        <span className="flex items-center justify-between gap-2">
          <span className="text-xs text-text-3">{review.disposition ? review.disposition.toLowerCase().replaceAll("_", " ") : KIND[review.kind]?.label ?? review.kind}</span>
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
  const open = notice.state === "OPEN";
  return (
    <li className="rounded-card border border-line bg-card p-3">
      <div className="flex items-start gap-2.5">
        <Icon {...ICON} className={cx("mt-0.5 shrink-0", open ? (escalation ? "text-stale" : "text-hold") : "text-text-3")} aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-text">{escalation ? "Acted upon, then changed" : "Delivered copy is outdated"}</p>
          <button type="button" onClick={onOpen} className="text-left text-xs font-medium text-maroon-600 hover:text-maroon-500">{titleOf(state, notice.artifact_id)}</button>
          <p className="text-xs text-text-3">
            {delivery && <>Sent to {delivery.recipient_role} at <span className="mono">{clock(delivery.delivered_at)}</span>. </>}
            {escalation ? "Escalated to clinical safety review. The gateway cannot undo a clinical action." : `Routed to ${notice.assigned_role}.`}
          </p>
          {open ? (
            <div className="mt-2 flex items-center gap-2">
              <Button size="sm" disabled={busy !== null || !reviewer} onClick={() => void run("Recording", () => api.acknowledge(notice.notice_id, "Seen in the review queue"), () => ({ tone: "ok", title: "Acknowledgement recorded" }))}>Acknowledge</Button>
              {!reviewer && <span className="text-2xs text-text-3">Reviewer only</span>}
            </div>
          ) : (
            <p className="mt-1 text-xs text-fresh"><Check size={14} strokeWidth={1.75} className="mr-1 inline align-[-2px]" aria-hidden />Acknowledged by {notice.acknowledged_by} at <span className="mono">{clock(notice.acknowledged_at)}</span></p>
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
  const live = "text-fresh";

  const decide = (decision: "approve" | "reject") => {
    if (!review) return;
    void run(decision === "approve" ? "Approving" : "Rejecting", () => api.decide(review.review_id, decision, note), () => ({
      tone: decision === "approve" ? "ok" : "info",
      title: decision === "approve" ? "Revision approved" : "Revision rejected",
      body: decision === "approve" ? "Bound to this content fingerprint and its evidence." : undefined,
    })).then(() => { setNote(""); onDecided(); });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <header className="px-6 pt-5 pb-4">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h2 className="text-xl font-medium text-text">{draftTitle(artifact.artifact_type)}</h2>
            <span className="mono text-xs text-text-3">rev {artifact.revision}</span>
            <Seal hash={artifact.content_sha256} />
          </div>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-2">
            <State kind="evidence" value={artifact.evidence_state} />
            <State kind="review" value={artifact.review_state} />
            <State kind="delivery" value={artifact.delivery_state} />
          </div>
          {kind && open && !packet.approve_blocked_reason && <p className="mt-2 text-sm text-text-2">{kind.say}</p>}
        </header>

        {packet.approve_blocked_reason && (
          <div className="mx-6 mb-4 rounded-card border border-stale/30 bg-stale/5 px-4 py-3">
            <p className="text-sm font-medium text-text">{packet.approve_blocked_reason}</p>
            {packet.reason_codes.map((code) => <p key={code} className="text-sm text-text-2">{reason(code)}</p>)}
            {!packet.replacement && artifact.evidence_state !== "SUPERSEDED" && (
              <Button size="sm" variant="primary" icon={RotateCcw} className="mt-3" disabled={busy !== null}
                onClick={() => void run("Regenerating", () => api.regenerate(artifact.artifact_id, mode), (r) => r.ok ? { tone: "ok", title: "New revision registered", body: "It is in the queue for review." } : { tone: "hold", title: "The agent could not finish", body: r.error ?? undefined }).then(onDecided)}>
                Regenerate
              </Button>
            )}
            {packet.replacement && <p className="mt-2 text-xs text-text-2">Revision {packet.replacement.revision} replaces it and is in the queue.</p>}
          </div>
        )}

        <div className="grid grid-cols-1 border-t border-line 2xl:grid-cols-2">
          <section className="px-6 py-4">
            <h3 className="mb-2 flex items-baseline justify-between gap-3 text-xs font-medium text-text-2">
              Draft text
              <span className="font-normal text-text-3">{artifact.generator === "fixture" ? "fixture script, not AI-generated" : artifact.generator === "llm" ? "written by Claude" : artifact.generator}</span>
            </h3>
            <pre className={cx("mono max-h-[440px] overflow-auto rounded-card border border-line bg-card p-4 text-xs leading-relaxed whitespace-pre-wrap", artifact.evidence_state === "CURRENT" ? "text-text" : "text-text-3")}>{artifact.content}</pre>
            {artifact.evidence_state !== "CURRENT" && <p className="mt-2 text-2xs text-text-3">Kept as history. Written from the records as they were.</p>}
          </section>

          <section className="border-t border-line px-6 py-4 2xl:border-t-0 2xl:border-l">
            <h3 className="mb-1 text-xs font-medium text-text-2">Rests on</h3>
            <table className="w-full border-collapse">
              <tbody>
                {packet.evidence.map((e) => (
                  <tr key={e.evidence_id} className="h-9 border-t border-line first:border-t-0">
                    <td className="pr-2 text-sm text-text">{e.fields.display ?? e.source_identity.resource_id}</td>
                    <td className={cx("mono pr-2 text-sm whitespace-nowrap", e.status === "CURRENT" ? "text-text" : "text-text-3 line-through decoration-stale")}>{fieldValue(e.fields)}</td>
                    <td className={cx("pr-2 text-xs whitespace-nowrap", e.status === "CURRENT" ? live : "text-stale")}>{e.status === "CURRENT" ? "current" : e.status.toLowerCase()}</td>
                    <td className="text-right"><Seal hash={e.projection_hash} /></td>
                  </tr>
                ))}
                {packet.queries.map((q) => (
                  <tr key={q.query_id} className="h-9 border-t border-line first:border-t-0">
                    <td className="pr-2 text-sm text-text">{searchTitle(q.resource_type)}</td>
                    <td className="mono pr-2 text-sm whitespace-nowrap text-text">{q.result_count} {q.result_count === 1 ? "record" : "records"}</td>
                    <td className={cx("pr-2 text-xs whitespace-nowrap", q.status === "CURRENT" ? live : "text-stale")}>{q.status === "CURRENT" ? "current" : "set changed"}</td>
                    <td className="text-right"><Seal hash={q.result_set_hash} /></td>
                  </tr>
                ))}
                {packet.upstream_artifacts.map((u) => (
                  <tr key={u.artifact_id} className="h-9 border-t border-line first:border-t-0">
                    <td className="pr-2 text-sm text-text" colSpan={2}>{draftTitle(u.artifact_type)} rev {u.revision}</td>
                    <td className="pr-2"><State kind="evidence" value={u.evidence_state} /></td>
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

      <footer className="shrink-0 border-t border-line bg-card px-6 py-3">
        {!review ? <p className="text-sm text-text-3">Nothing to decide for this revision</p>
          : !open ? (
            <p className="text-sm text-text-2">
              <span className="font-medium text-text">{review.disposition?.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase())}</span>
              {review.reviewer_id && <> by {review.reviewer_id}</>} at <span className="mono">{clock(review.reviewed_at)}</span>
              {review.note && <span className="text-text-3"> · “{review.note}”</span>}
            </p>
          ) : (
            <div className="flex flex-col gap-3 md:flex-row md:items-center">
              <label className="min-w-0 flex-1">
                <span className="sr-only">Note for the record</span>
                <input value={note} onChange={(event) => setNote(event.target.value)} maxLength={400} placeholder="Note (optional)"
                  className="h-9 w-full rounded-control border border-line-strong bg-card px-3 text-sm text-text placeholder:text-text-3" />
              </label>
              {reviewer ? (
                <div className="flex items-center gap-2">
                  <Button icon={X} disabled={busy !== null} onClick={() => decide("reject")}>Reject</Button>
                  <Button variant="primary" icon={Check} disabled={busy !== null || !packet.can_approve} title={packet.can_approve ? undefined : "Evidence is not current"} onClick={() => decide("approve")}>Approve</Button>
                </div>
              ) : (
                <Button variant="primary" icon={UserCheck} disabled={busy !== null} title="Only a person can approve. Agents have no tool for it." onClick={() => void setReviewer(true)}>Act as reviewer</Button>
              )}
            </div>
          )}
      </footer>
    </div>
  );
}

export function ReviewQueue({ focus }: { focus: string | null }) {
  const { state, notify } = useStore();
  const [artifactId, setArtifactId] = useState<string | null>(focus);
  const [packet, setPacket] = useState<ReviewPacket | null>(null);

  const open = state?.reviews.filter((r) => r.state === "OPEN") ?? [];
  const decided = state?.reviews.filter((r) => r.state !== "OPEN").slice(0, 6) ?? [];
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
  // One row is marked as open in the packet: the waiting review if the draft has one, otherwise its last decision.
  const shown = open.find((r) => r.artifact_id === artifactId) ?? decided.find((r) => r.artifact_id === artifactId);
  const row = (r: Review) => <ReviewRow key={r.review_id} review={r} state={state} active={r === shown} onOpen={() => setArtifactId(r.artifact_id)} />;
  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
      <h1 className="sr-only">Review queue</h1>

      <aside className="surface rise min-h-0 overflow-y-auto rounded-panel">
        <Group title="Waiting for a person" count={open.length}>
          {open.length === 0 ? <p className="px-2 pb-2 text-sm text-text-3">Nothing is waiting</p> : <ul className="flex flex-col gap-0.5">{open.map(row)}</ul>}
        </Group>
        <Group title="Delivered copies" count={notices.filter((n) => n.state === "OPEN").length}>
          {notices.length === 0
            ? <p className="px-2 pb-2 text-sm text-text-3">No delivered copy has gone out of date</p>
            : <ul className="flex flex-col gap-2 px-1 pb-1">{notices.map((n) => <NoticeRow key={n.notice_id} notice={n} state={state} onOpen={() => setArtifactId(n.artifact_id)} />)}</ul>}
        </Group>
        {decided.length > 0 && <Group title="Decided" count={decided.length}><ul className="flex flex-col gap-0.5">{decided.map(row)}</ul></Group>}
      </aside>

      <section className="surface rise flex min-h-[520px] flex-col overflow-hidden rounded-panel lg:min-h-0" style={{ animationDelay: "60ms" }}>
        {packet && packet.artifact.artifact_id === artifactId
          ? <Packet key={`${packet.artifact.artifact_id}-${packet.review?.review_id}`} packet={packet} onDecided={load} />
          : <Empty icon={artifactId ? Stamp : Inbox} title={artifactId ? "Opening the review" : "Pick a draft to review"} />}
      </section>
    </div>
  );
}
