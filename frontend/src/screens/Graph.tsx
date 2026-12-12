import { Controls, getBezierPath, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge as FlowEdge, type EdgeProps, type Node as FlowNode } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Search } from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { Artifact, DemoState, Evidence, Query, Source } from "../api";
import { cx, draftTitle, EVIDENCE, fieldValue, Seal, searchTitle, State } from "../components/ui";

// Colours used inside SVG, where Tailwind classes do not reach.
const INK = { line: "rgba(74,20,30,0.3)", faint: "rgba(74,20,30,0.14)", stale: "#c2371a", hold: "#8f5c0c" };

// Layout, in graph units. Every node has a fixed size, so framing never waits on measurement.
const RECORD = { w: 304, one: 46, head: 30, row: 38, pad: 6, gap: 10 };
const DRAFT = { w: 252, h: 92, gap: 18, x0: RECORD.w + 88, step: 252 + 72 };

type Held = { id: string; evidence: Evidence } | { id: string; query: Query };
interface Timed { delay: number }
type NodeData = Timed & (
  | { kind: "record"; title: string; ref: string; source: Source | null; isSearch: boolean; compact: boolean; dim: boolean; active: boolean }
  | { kind: "snapshot"; evidence: Evidence; title?: string; down?: boolean; dim: boolean; active: boolean }
  | { kind: "result"; query: Query; title?: string; dim: boolean; active: boolean }
  | { kind: "unread"; source: Source; title?: string; dim: boolean; active: boolean }
  | { kind: "draft"; artifact: Artifact; dim: boolean; active: boolean }
  | { kind: "ghost" }
  | { kind: "label"; text: string; count: number }
);
type Of<K extends NodeData["kind"]> = Extract<NodeData, { kind: K }>;

const Ports = () => (
  <>
    <Handle type="target" position={Position.Left} />
    <Handle type="source" position={Position.Right} />
  </>
);
const timed = (delay: number) => ({ animationDelay: `${delay}ms` });
const CARD = "bg-card shadow-[0_1px_2px_rgb(60_20_26/0.05),0_6px_16px_rgb(60_20_26/0.06)] outline outline-1";

/** The chart record: a ledger card. With one snapshot it is a single line; with more, the snapshots stack inside it. */
const RecordNode = memo(({ data }: { data: Of<"record"> }) => {
  const down = data.source?.availability && data.source.availability !== "OK";
  return (
    <div style={timed(data.delay)} className={cx("enter h-full w-full rounded-card transition-[opacity,outline-color] duration-200 ease-out", CARD,
      data.active ? "outline-2 outline-maroon-600" : "outline-line", data.dim && "opacity-40")}>
      {!data.compact && (
        <div className="flex items-center justify-between gap-2 px-3" style={{ height: RECORD.head }}>
          <Name text={data.title} search={data.isSearch} />
          {down ? <span className="text-2xs font-medium text-hold">unreachable</span> : <span className="mono shrink-0 text-2xs text-text-3">{data.ref}</span>}
        </div>
      )}
    </div>
  );
});

const Name = ({ text, search = false }: { text?: string; search?: boolean }) => (text ? (
  <span className="flex min-w-0 flex-1 items-center gap-1.5 text-sm font-medium text-text">
    {search && <Search size={13} strokeWidth={1.75} className="shrink-0 text-text-3" aria-hidden />}
    <span className="truncate">{text}</span>
  </span>
) : null);

const row = (dim: boolean, active: boolean, single: boolean) =>
  cx("enter flex h-full w-full items-center gap-2 border transition-[opacity,border-color,background-color] duration-200 ease-out",
    single ? "rounded-card px-3" : "rounded-[8px] px-2.5",
    active ? "border-maroon-600 bg-maroon-100" : single ? "border-transparent hover:bg-wash" : "border-transparent bg-wash hover:bg-wash-2",
    dim && "opacity-40");
const VALUE = (current: boolean, single: boolean) =>
  cx("mono text-sm", single ? "shrink-0" : "truncate", current ? "font-medium text-text" : "text-text-3 line-through decoration-stale");

const SnapshotNode = memo(({ data }: { data: Of<"snapshot"> }) => {
  const { evidence } = data;
  const current = evidence.status === "CURRENT";
  const single = data.title !== undefined;
  return (
    <div style={timed(data.delay)} className={row(data.dim, data.active, single)}>
      <Ports />
      <Name text={data.title} />
      <span className={VALUE(current, single)}>{fieldValue(evidence.fields) || "recorded"}</span>
      {(!single || !current) && (
        <span className={cx("shrink-0 text-2xs", current ? "text-fresh" : evidence.status === "WITHDRAWN" ? "text-stale" : "text-text-3")}>
          v{evidence.source_version} {current ? "current" : evidence.status === "WITHDRAWN" ? "withdrawn" : "replaced"}
        </span>
      )}
      {data.down
        ? <span className={cx("shrink-0 text-2xs font-medium text-hold", !single && "ml-auto")}>unreachable</span>
        : <span className={cx("shrink-0", !single && "ml-auto")}><Seal hash={evidence.projection_hash} /></span>}
    </div>
  );
});

const ResultNode = memo(({ data }: { data: Of<"result"> }) => {
  const { query } = data;
  const current = query.status === "CURRENT";
  const single = data.title !== undefined;
  return (
    <div style={timed(data.delay)} className={row(data.dim, data.active, single)}>
      <Ports />
      <Name text={data.title} search />
      <span className={VALUE(current, single)}>{query.result_count} {query.result_count === 1 ? "record" : "records"}</span>
      {!single && <span className={cx("shrink-0 text-2xs", current ? "text-fresh" : "text-text-3")}>{current ? "current" : "replaced"}</span>}
      <span className={cx("shrink-0", !single && "ml-auto")}><Seal hash={query.result_set_hash} /></span>
    </div>
  );
});

/** A record on the chart that no agent has read through the gateway. */
const UnreadNode = memo(({ data }: { data: Of<"unread"> }) => (
  <div style={timed(data.delay)} className={row(data.dim, data.active, true)}>
    <Name text={data.title} />
    <span className="mono shrink-0 text-sm text-text-3">{fieldValue(data.source.fields) || "recorded"}</span>
    <span className="shrink-0 text-2xs text-text-3">not read</span>
  </div>
));

const BAR: Record<string, string> = { CURRENT: "bg-fresh", STALE: "bg-stale", UNVERIFIED: "bg-hold", SUPERSEDED: "bg-line-strong" };

const DraftNode = memo(({ data }: { data: Of<"draft"> }) => {
  const { artifact } = data;
  return (
    <div style={timed(data.delay)} aria-label={`${draftTitle(artifact.artifact_type)} revision ${artifact.revision}, evidence ${EVIDENCE[artifact.evidence_state].label}`}
      className={cx("enter relative flex h-full w-full flex-col justify-center gap-1.5 rounded-card pr-3.5 pl-5 transition-[opacity,outline-color] duration-200 ease-out", CARD,
        data.active ? "outline-2 outline-maroon-600" : "outline-line hover:outline-line-strong", data.dim && "opacity-40", artifact.evidence_state === "SUPERSEDED" && "bg-panel shadow-none")}>
      <Ports />
      <span className={cx("absolute top-3.5 bottom-3.5 left-2 w-[3px] rounded-full transition-colors duration-300 ease-out", BAR[artifact.evidence_state])} aria-hidden />
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate text-base font-medium text-text">{draftTitle(artifact.artifact_type)}</span>
        <span className="mono shrink-0 text-2xs text-text-3">rev {artifact.revision}</span>
      </div>
      <div className="flex items-center justify-between gap-2">
        <State kind="evidence" value={artifact.evidence_state} />
        <Seal hash={artifact.content_sha256} />
      </div>
      <div className="flex items-center gap-3">
        <State kind="review" value={artifact.review_state} quiet />
        {artifact.delivery_state !== "NOT_DELIVERED" && <State kind="delivery" value={artifact.delivery_state} quiet />}
      </div>
    </div>
  );
});

const GhostNode = memo(({ data }: { data: Of<"ghost"> }) => (
  <div style={timed(data.delay)} className="enter flex h-full w-full flex-col items-center justify-center rounded-card border border-dashed border-line-strong text-center">
    <span className="text-sm text-text-2">No drafts yet</span>
    <span className="text-xs text-text-3">They appear here as agents register them</span>
  </div>
));

const LabelNode = memo(({ data }: { data: Of<"label"> }) => (
  <div style={timed(data.delay)} className="enter flex items-baseline gap-2 whitespace-nowrap">
    <span className="text-xs font-medium text-text-2">{data.text}</span>
    <span className="mono text-2xs text-text-3">{data.count}</span>
  </div>
));

const nodeTypes = { record: RecordNode, snapshot: SnapshotNode, result: ResultNode, unread: UnreadNode, draft: DraftNode, ghost: GhostNode, label: LabelNode };

// ---------------------------------------------------------------------------------------- wires
interface Draw { at: number; delay: number }
interface WireData extends Record<string, unknown> { stroke: string; dash?: string; stale: boolean; faded: boolean; depth: number; draw: Draw; breaks: Draw | null }

/** Decided once per mount: a line that has already been drawn is not drawn again if it remounts. */
function useDraw({ at, delay }: Draw) {
  const [plan] = useState(() => {
    const left = at + delay - performance.now();
    return { settled: left < -700, delay: Math.max(0, left) };
  });
  const [arrived, setArrived] = useState(plan.settled);
  useEffect(() => {
    if (plan.settled) return;
    const timer = window.setTimeout(() => setArrived(true), plan.delay + 520);
    return () => window.clearTimeout(timer);
  }, [plan]);
  return { arrived, className: (kind: string) => (plan.settled ? undefined : kind), style: plan.settled ? undefined : timed(plan.delay) };
}

/** The line is drawn from the record to the draft. When a change breaks it, vermilion runs along it once. */
function Wire({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, markerEnd }: EdgeProps) {
  const wire = data as unknown as WireData;
  const [path] = getBezierPath({ sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition, curvature: 0.32 });
  const draw = useDraw(wire.draw);
  const broken = wire.stale && !wire.dash && wire.breaks;
  return (
    <g style={{ opacity: wire.faded ? 0.14 : 1, transition: "opacity 200ms cubic-bezier(0.22, 1, 0.36, 1)" }}>
      {wire.dash
        ? <path d={path} fill="none" stroke={wire.stroke} strokeWidth={1.4} strokeDasharray={wire.dash} className={draw.className("wire-fade")} style={draw.style} markerEnd={draw.arrived ? markerEnd : undefined} />
        : <path d={path} fill="none" stroke={broken ? INK.line : wire.stroke} strokeWidth={1.4} pathLength={1} className={draw.className("wire-draw")} style={draw.style} markerEnd={draw.arrived && !broken ? markerEnd : undefined} />}
      {broken && <Break path={path} draw={wire.breaks!} markerEnd={markerEnd} />}
    </g>
  );
}

function Break({ path, draw, markerEnd }: { path: string; draw: Draw; markerEnd?: string }) {
  const run = useDraw(draw);
  return <path d={path} fill="none" stroke={INK.stale} strokeWidth={2} pathLength={1} className={run.className("wire-draw")} style={run.style} markerEnd={run.arrived ? markerEnd : undefined} />;
}

const edgeTypes = { wire: Wire };

// ---------------------------------------------------------------------------------------- layout
const recordKey = (item: Held): string =>
  "evidence" in item
    ? `${item.evidence.source_identity.resource_type}/${item.evidence.source_identity.resource_id}`
    : `search:${item.query.resource_type}?${Object.entries(item.query.params).map(([k, v]) => `${k}=${v}`).join("&")}`;

interface Built { nodes: FlowNode[]; edges: FlowEdge[]; stage: Map<string, number> }

/** Two layers, left to right: the chart records and what the gateway holds of them, then the drafts resting on that. */
function build(state: DemoState, selected: string | null): Built {
  const artifacts = state.artifacts;
  const artifactById = new Map(artifacts.map((a) => [a.artifact_id, a]));
  const evidenceById = new Map(state.evidence.map((e) => [e.evidence_id, e]));
  const queryById = new Map(state.queries.map((q) => [q.query_id, q]));
  const chart = state.sources.filter((s) => s.patient_id === state.workspace.patient_id);
  const sourceByRef = new Map(chart.map((s) => [s.ref, s]));

  // A draft built on another draft sits one column further right.
  const depth = new Map<string, number>();
  const depthOf = (id: string, seen: Set<string> = new Set()): number => {
    if (depth.has(id)) return depth.get(id)!;
    if (seen.has(id)) return 0;
    seen.add(id);
    const ups = (artifactById.get(id)?.dependencies ?? []).filter((d) => d.type === "ARTIFACT" && artifactById.has(d.ref));
    const value = ups.length ? Math.min(3, 1 + Math.max(...ups.map((u) => depthOf(u.ref, seen)))) : 0;
    depth.set(id, value);
    return value;
  };
  artifacts.forEach((a) => depthOf(a.artifact_id));

  // Shown: every snapshot a draft rests on, plus the current snapshot of any record that has one shown.
  const firstUse = new Map<string, number>();
  artifacts.forEach((a, index) => a.dependencies.forEach((d) => { if (d.type !== "ARTIFACT" && !firstUse.has(d.ref)) firstUse.set(d.ref, index); }));
  const all: Held[] = [...state.evidence.map((e) => ({ id: e.evidence_id, evidence: e })), ...state.queries.map((q) => ({ id: q.query_id, query: q }))];
  const usedRecords = new Set(all.filter((item) => firstUse.has(item.id)).map(recordKey));
  const isCurrent = (item: Held) => ("evidence" in item ? item.evidence.status : item.query.status) === "CURRENT";
  const shown = all.filter((item) => firstUse.has(item.id) || (isCurrent(item) && usedRecords.has(recordKey(item))));

  const groups = new Map<string, Held[]>();
  shown.forEach((item) => groups.set(recordKey(item), [...(groups.get(recordKey(item)) ?? []), item]));
  const rank = (key: string) => Math.min(...groups.get(key)!.map((item) => firstUse.get(item.id) ?? 999));
  const held = [...groups.keys()].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  const unread = chart.filter((s) => !groups.has(s.ref)).map((s) => s.ref);
  const ordered = [...held, ...unread];

  // Selection lights the path through the selected node and dims the rest.
  const lit = new Set<string>();
  if (selected) {
    const forward = new Map<string, string[]>();
    const backward = new Map<string, string[]>();
    state.edges.forEach((e) => {
      forward.set(e.from, [...(forward.get(e.from) ?? []), e.to]);
      backward.set(e.to, [...(backward.get(e.to) ?? []), e.from]);
    });
    const walk = (graph: Map<string, string[]>) => {
      const stack = [selected];
      const seen = new Set<string>();
      while (stack.length) {
        const id = stack.pop()!;
        if (seen.has(id)) continue;
        seen.add(id);
        lit.add(id);
        (graph.get(id) ?? []).forEach((next) => stack.push(next));
      }
    };
    walk(forward);
    walk(backward);
  }
  const focused = selected !== null && lit.size > 1;
  const dim = (id: string) => focused && !lit.has(id);

  // `stage` is the order the graph builds itself in when it first appears.
  const stage = new Map<string, number>();
  const nodes: FlowNode[] = [];
  let y = 0;
  ordered.forEach((key, index) => {
    const items = groups.get(key) ?? [];
    const isSearch = key.startsWith("search:");
    const source = sourceByRef.get(key) ?? null;
    const compact = items.length <= 1;
    const height = compact ? RECORD.one : RECORD.head + items.length * RECORD.row + RECORD.pad;
    const down = !!source?.availability && source.availability !== "OK";
    const first = items[0];
    const title = first && "query" in first ? searchTitle(first.query.resource_type)
      : first && "evidence" in first ? first.evidence.fields.display ?? first.evidence.source_identity.resource_id
      : source?.fields.display ?? key;
    const ref = first && "query" in first ? Object.entries(first.query.params).map(([k, v]) => `${k}=${v}`).join(" ") || "whole patient"
      : key.split("/")[1] ?? key;
    stage.set(key, 80 + index * 70);
    nodes.push({
      id: key, type: "record", position: { x: 0, y }, width: RECORD.w, height, zIndex: 0,
      data: { kind: "record", isSearch, source, title, ref, compact, active: selected === key, dim: focused && !lit.has(key) && items.every((item) => !lit.has(item.id)) } as never,
    });
    const place = (rowIndex: number) => (compact ? { x: 0, y } : { x: RECORD.pad, y: y + RECORD.head + rowIndex * RECORD.row + 2 });
    const size = compact ? { width: RECORD.w, height: RECORD.one } : { width: RECORD.w - RECORD.pad * 2, height: RECORD.row - 4 };
    const name = compact ? title : undefined;
    items.forEach((item, rowIndex) => {
      stage.set(item.id, 140 + index * 70);
      nodes.push({ id: item.id, type: "evidence" in item ? "snapshot" : "result", zIndex: 1, position: place(rowIndex), ...size,
        data: ("evidence" in item ? { kind: "snapshot", evidence: item.evidence, title: name, down: compact && down } : { kind: "result", query: item.query, title: name }) as never });
    });
    if (!items.length && source) {
      stage.set(`unread:${key}`, 140 + index * 70);
      nodes.push({ id: `unread:${key}`, type: "unread", zIndex: 1, position: place(0), ...size, data: { kind: "unread", source, title, dim: focused, active: selected === key } as never });
    }
    y += height + RECORD.gap;
  });
  const heldHeight = Math.max(0, y - RECORD.gap);
  const wiresAt = 180 + ordered.length * 70;

  // Drafts: one column per depth, in the order they were written, centred against the records.
  const perColumn = new Map<number, number>();
  artifacts.forEach((a) => perColumn.set(depth.get(a.artifact_id)!, (perColumn.get(depth.get(a.artifact_id)!) ?? 0) + 1));
  const columnY = new Map<number, number>();
  const placed = new Map<number, number>();
  artifacts.forEach((artifact) => {
    const d = depth.get(artifact.artifact_id)!;
    const total = perColumn.get(d)! * (DRAFT.h + DRAFT.gap) - DRAFT.gap;
    const top = columnY.get(d) ?? Math.max(0, (heldHeight - total) / 2);
    columnY.set(d, top + DRAFT.h + DRAFT.gap);
    const index = placed.get(d) ?? 0;
    placed.set(d, index + 1);
    stage.set(artifact.artifact_id, wiresAt + 320 + d * 560 + index * 90);
    nodes.push({ id: artifact.artifact_id, type: "draft", zIndex: 1, position: { x: DRAFT.x0 + d * DRAFT.step, y: top }, width: DRAFT.w, height: DRAFT.h, data: { kind: "draft", artifact } as never });
  });
  if (!artifacts.length) {
    stage.set("ghost", wiresAt);
    nodes.push({ id: "ghost", type: "ghost", position: { x: DRAFT.x0, y: Math.max(0, (heldHeight - 120) / 2) }, width: DRAFT.w, height: 120, data: { kind: "ghost" } as never, selectable: false, focusable: false });
  }

  nodes.forEach((node) => {
    if (node.type === "record" || node.type === "unread" || node.type === "ghost") return;
    (node.data as { dim: boolean; active: boolean }).dim = dim(node.id);
    (node.data as { active: boolean }).active = node.id === selected;
  });

  const label = (id: string, x: number, text: string, count: number): FlowNode => ({ id, type: "label", position: { x, y: -30 }, width: 200, height: 18, data: { kind: "label", text, count } as never, selectable: false, focusable: false, draggable: false });
  stage.set("label-chart", 0);
  stage.set("label-draft", 60);
  nodes.push(label("label-chart", 4, "Chart records", ordered.length), label("label-draft", DRAFT.x0 + 4, "AI drafts", artifacts.length));

  nodes.forEach((node) => {
    const width = node.width ?? 0, height = node.height ?? 0;
    node.measured = { width, height };
    if (node.type === "snapshot" || node.type === "result" || node.type === "draft") {
      node.handles = [
        { type: "target", position: Position.Left, x: 0, y: height / 2, width: 1, height: 1 },
        { type: "source", position: Position.Right, x: width, y: height / 2, width: 1, height: 1 },
      ];
    }
  });

  const present = new Set(nodes.map((n) => n.id));
  const edges: FlowEdge[] = [];
  const wired = new Map<number, number>();
  state.edges.forEach((edge) => {
    if (edge.kind === "SNAPSHOT_OF" || !present.has(edge.from) || !present.has(edge.to)) return;
    const target = artifactById.get(edge.to);
    if (!target) return;
    const from = evidenceById.get(edge.from) ?? queryById.get(edge.from) ?? artifactById.get(edge.from);
    const upstreamGone = from && "status" in from ? from.status !== "CURRENT" : (from as Artifact | undefined)?.evidence_state !== "CURRENT";
    const d = depth.get(target.artifact_id) ?? 0;
    let stroke = INK.line;
    let dash: string | undefined;
    const stale = target.evidence_state === "STALE" && upstreamGone;
    if (target.evidence_state === "SUPERSEDED") { stroke = INK.faint; dash = "4 5"; }
    else if (target.evidence_state === "UNVERIFIED") { stroke = INK.hold; dash = "2 5"; }
    else if (edge.kind === "QUERY" && !stale) dash = "7 5";
    const index = wired.get(d) ?? 0;
    wired.set(d, index + 1);
    stage.set(edge.id, wiresAt + d * 560 + index * 35);
    edges.push({
      id: edge.id, source: edge.from, target: edge.to, type: "wire", focusable: false, zIndex: 0,
      data: { stroke, dash, stale, depth: d, faded: focused && !(lit.has(edge.from) && lit.has(edge.to)), draw: { at: 0, delay: 0 }, breaks: null } satisfies WireData,
      markerEnd: { type: MarkerType.ArrowClosed, color: stale ? INK.stale : stroke, width: 14, height: 14 },
    });
  });
  return { nodes, edges, stage };
}

interface Bounds { x: number; y: number; width: number; height: number }

function boundsOf(nodes: FlowNode[]): Bounds {
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
  nodes.forEach((node) => {
    left = Math.min(left, node.position.x); top = Math.min(top, node.position.y);
    right = Math.max(right, node.position.x + (node.width ?? 0)); bottom = Math.max(bottom, node.position.y + (node.height ?? 0));
  });
  return { x: left, y: top, width: right - left, height: bottom - top };
}

/** Frames the whole graph whenever its shape or the pane changes, leaving room for the controls laid over it. */
function Frame({ bounds, signature, paneWidth, paneHeight }: { bounds: Bounds; signature: string; paneWidth: number; paneHeight: number }) {
  const flow = useReactFlow();
  const first = useRef(true);
  useEffect(() => {
    if (!paneWidth || !paneHeight || !Number.isFinite(bounds.width)) return;
    const inset = { top: 68, bottom: 96, side: 32 };
    const width = paneWidth - inset.side * 2;
    const height = paneHeight - inset.top - inset.bottom;
    const zoom = Math.max(0.45, Math.min(1.3, width / bounds.width, height / bounds.height));
    const viewport = {
      x: inset.side + width / 2 - (bounds.x + bounds.width / 2) * zoom,
      y: inset.top + height / 2 - (bounds.y + bounds.height / 2) * zoom,
      zoom,
    };
    void flow.setViewport(viewport, { duration: first.current ? 0 : 320 });
    first.current = false;
    // Re-frame only when the node set or the pane size changes, not on every state refresh.
  }, [flow, paneWidth, paneHeight, signature]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

export function Graph({ state, selected, onSelect }: { state: DemoState; selected: string | null; onSelect: (id: string | null) => void }) {
  // When each node and wire first appeared. The first build is staged; later arrivals come in quickly.
  const seen = useRef(new Map<string, Draw>());
  const primed = useRef(false);
  const { nodes, edges } = useMemo(() => {
    const built = build(state, selected);
    const known = seen.current;
    const now = performance.now();
    let fresh = 0;
    const mark = (id: string, isWire: boolean): Draw => {
      if (!known.has(id)) known.set(id, { at: now, delay: primed.current ? (isWire ? 260 : 0) + fresh++ * 70 : built.stage.get(id) ?? 0 });
      return known.get(id)!;
    };
    built.nodes.forEach((node) => { (node.data as unknown as Timed).delay = mark(node.id, false).delay; });
    built.edges.forEach((edge) => {
      const wire = edge.data as WireData;
      const isNew = !known.has(edge.id);
      wire.draw = mark(edge.id, true);
      if (wire.stale) {
        const key = `${edge.id}:broken`;
        // A break that arrives with the line waits for the line; otherwise it runs outward by depth.
        if (!known.has(key)) known.set(key, { at: now, delay: (isNew ? wire.draw.delay + 460 : 0) + wire.depth * 380 });
        wire.breaks = known.get(key)!;
      }
    });
    primed.current = true;
    return built;
  }, [state, selected]);

  const signature = nodes.map((n) => `${n.id}:${n.height}`).join("|");
  const bounds = useMemo(() => boundsOf(nodes), [nodes]);
  const pane = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    if (!pane.current) return;
    const observer = new ResizeObserver(([entry]) => setSize({ width: Math.round(entry.contentRect.width), height: Math.round(entry.contentRect.height) }));
    observer.observe(pane.current);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={pane} className="h-full w-full">
      <ReactFlowProvider>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes as never}
          edgeTypes={edgeTypes as never}
          onNodeClick={(_, node) => {
            if (node.type === "label" || node.type === "ghost" || node.id.startsWith("search:")) return;
            onSelect(node.id.startsWith("unread:") ? node.id.slice(7) : node.id);
          }}
          onPaneClick={() => onSelect(null)}
          nodesDraggable={false}
          nodesConnectable={false}
          edgesFocusable={false}
          minZoom={0.4}
          maxZoom={1.6}
          proOptions={{ hideAttribution: true }}
          aria-label="Dependency graph from the chart records to the AI drafts resting on them"
        >
          <Controls showInteractive={false} showFitView={false} position="bottom-right" />
          <Frame bounds={bounds} signature={signature} paneWidth={size.width} paneHeight={size.height} />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}
