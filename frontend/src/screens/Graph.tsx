import { Background, BackgroundVariant, Controls, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge as FlowEdge, type Node as FlowNode } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Search } from "lucide-react";
import { memo, useEffect, useMemo } from "react";
import type { Artifact, DemoState, Evidence, Query, Source } from "../api";
import { cx, draftTitle, EVIDENCE, fieldValue, Seal, State } from "../components/ui";

// Colours used inside SVG, where Tailwind classes do not reach.
const INK = { line: "rgba(255,232,234,0.22)", faint: "rgba(255,232,234,0.1)", stale: "#f0704f", hold: "#dba64e", current: "#7cc4a1", accent: "#e29aa6" };

const COL = { source: 0, evidence: 288, draft: 592, step: 304 };
const SIZE = { source: { w: 212, h: 60 }, evidence: { w: 224, h: 76 }, draft: { w: 256, h: 96 } };
const GAP = 16;

type NodeData =
  | { kind: "source"; source: Source; dim: boolean; active: boolean }
  | { kind: "evidence"; evidence: Evidence; dim: boolean; active: boolean }
  | { kind: "query"; query: Query; dim: boolean; active: boolean }
  | { kind: "draft"; artifact: Artifact; dim: boolean; active: boolean }
  | { kind: "label"; text: string; count: number };

const shell = (dim: boolean, active: boolean, extra?: string) =>
  cx(
    "relative h-full w-full rounded-card border bg-[rgb(26_13_16/0.92)] px-3 text-left",
    "transition-[opacity,border-color,background-color] duration-200 ease-out",
    active ? "border-maroon-300 bg-[rgb(45_26_30/0.96)]" : "border-line-strong hover:border-[rgb(255_232_234/0.28)]",
    dim && "opacity-35",
    extra,
  );

const Ports = () => (
  <>
    <Handle type="target" position={Position.Left} />
    <Handle type="source" position={Position.Right} />
  </>
);

const SourceNode = memo(({ data }: { data: Extract<NodeData, { kind: "source" }> }) => {
  const { source } = data;
  const down = source.availability && source.availability !== "OK";
  return (
    <div className={shell(data.dim, data.active, "flex flex-col justify-center")}>
      <Ports />
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-sm text-text">{source.fields.display ?? source.resource_id}</span>
        <span className="mono text-2xs text-text-3">v{source.version}</span>
      </div>
      <div className="flex items-center justify-between gap-2">
        <span className="mono truncate text-2xs text-text-3">{source.resource_type}/{source.resource_id}</span>
        {down ? <span className="text-2xs text-hold">unreachable</span> : <span className="mono text-2xs text-text-2">{fieldValue(source.fields)}</span>}
      </div>
    </div>
  );
});

const EvidenceNode = memo(({ data }: { data: Extract<NodeData, { kind: "evidence" }> }) => {
  const { evidence } = data;
  const old = evidence.status !== "CURRENT";
  return (
    <div className={shell(data.dim, data.active, "flex flex-col justify-center gap-1")}>
      <Ports />
      <div className="flex items-center justify-between gap-2">
        <span className={cx("mono text-sm", old ? "text-text-3 line-through decoration-stale/60" : "text-text")}>{fieldValue(evidence.fields) || evidence.fields.display}</span>
        <Seal hash={evidence.projection_hash} />
      </div>
      <div className="flex items-center justify-between gap-2 text-2xs">
        <span className="truncate text-text-3">{evidence.fields.display} · v{evidence.source_version}</span>
        <span className={evidence.status === "CURRENT" ? "text-current" : evidence.status === "WITHDRAWN" ? "text-stale" : "text-text-3"}>
          {evidence.status === "CURRENT" ? "current" : evidence.status === "WITHDRAWN" ? "withdrawn" : "superseded"}
        </span>
      </div>
    </div>
  );
});

const QueryNode = memo(({ data }: { data: Extract<NodeData, { kind: "query" }> }) => {
  const { query } = data;
  const params = Object.entries(query.params).map(([k, v]) => `${k}=${v}`).join(" ");
  return (
    <div className={shell(data.dim, data.active, "flex flex-col justify-center gap-1 border-dashed")}>
      <Ports />
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-sm text-text">
          <Search size={14} strokeWidth={1.5} className="text-text-3" aria-hidden />
          {query.resource_type} search
        </span>
        <Seal hash={query.result_set_hash} />
      </div>
      <div className="flex items-center justify-between gap-2 text-2xs">
        <span className="mono truncate text-text-3">{params || "all for patient"} · {query.result_count} {query.result_count === 1 ? "record" : "records"}</span>
        <span className={query.status === "CURRENT" ? "text-current" : "text-text-3"}>{query.status === "CURRENT" ? "current" : "superseded"}</span>
      </div>
    </div>
  );
});

const BAR: Record<string, string> = { CURRENT: "bg-current", STALE: "bg-stale", UNVERIFIED: "bg-hold", SUPERSEDED: "bg-ink-600" };

const DraftNode = memo(({ data }: { data: Extract<NodeData, { kind: "draft" }> }) => {
  const { artifact } = data;
  return (
    <div className={shell(data.dim, data.active, "flex flex-col justify-center gap-1.5 pl-4")} aria-label={`${draftTitle(artifact.artifact_type)} revision ${artifact.revision}, evidence ${EVIDENCE[artifact.evidence_state].label}`}>
      <Ports />
      <span className={cx("absolute top-3 bottom-3 left-1.5 w-0.5 rounded-full", BAR[artifact.evidence_state])} aria-hidden />
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate text-sm font-medium text-text">{draftTitle(artifact.artifact_type)}</span>
        <span className="mono text-2xs text-text-3">rev {artifact.revision}</span>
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

const LabelNode = memo(({ data }: { data: Extract<NodeData, { kind: "label" }> }) => (
  <div className="flex items-baseline gap-2 whitespace-nowrap">
    <span className="text-xs font-medium text-text-2">{data.text}</span>
    <span className="mono text-2xs text-text-3">{data.count}</span>
  </div>
));

const nodeTypes = { source: SourceNode, evidence: EvidenceNode, query: QueryNode, draft: DraftNode, label: LabelNode };

/** Layered left to right: chart records, what the gateway holds of them, the drafts resting on that. */
function build(state: DemoState, selected: string | null): { nodes: FlowNode[]; edges: FlowEdge[] } {
  const artifacts = state.artifacts;
  const artifactById = new Map(artifacts.map((a) => [a.artifact_id, a]));
  const evidenceById = new Map(state.evidence.map((e) => [e.evidence_id, e]));
  const queryById = new Map(state.queries.map((q) => [q.query_id, q]));

  // Depth: a draft built on another draft sits one column further right.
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

  // What the middle column shows: anything a draft rests on, plus the current view of every tracked record.
  const firstUse = new Map<string, number>();
  artifacts.forEach((a, index) => a.dependencies.forEach((d) => { if (d.type !== "ARTIFACT" && !firstUse.has(d.ref)) firstUse.set(d.ref, index); }));
  const held: ({ id: string; evidence: Evidence } | { id: string; query: Query })[] = [];
  state.evidence.forEach((e) => { if (firstUse.has(e.evidence_id) || e.status === "CURRENT") held.push({ id: e.evidence_id, evidence: e }); });
  state.queries.forEach((q) => { if (firstUse.has(q.query_id) || q.status === "CURRENT") held.push({ id: q.query_id, query: q }); });
  const sourceRef = (item: (typeof held)[number]) => "evidence" in item ? `${item.evidence.source_identity.resource_type}/${item.evidence.source_identity.resource_id}` : `~${item.query.resource_type}`;
  const sourceRank = new Map<string, number>();
  held.forEach((item) => {
    const ref = sourceRef(item);
    const rank = firstUse.get(item.id) ?? 999;
    sourceRank.set(ref, Math.min(sourceRank.get(ref) ?? 999, rank));
  });
  held.sort((a, b) => (sourceRank.get(sourceRef(a))! - sourceRank.get(sourceRef(b))!) || sourceRef(a).localeCompare(sourceRef(b)) || state.evidence.findIndex((e) => e.evidence_id === a.id) - state.evidence.findIndex((e) => e.evidence_id === b.id));

  // Selection: light the path through the selected node, dim the rest.
  const lit = new Set<string>();
  if (selected) {
    const forward = new Map<string, string[]>();
    const backward = new Map<string, string[]>();
    state.edges.forEach((e) => {
      forward.set(e.from, [...(forward.get(e.from) ?? []), e.to]);
      backward.set(e.to, [...(backward.get(e.to) ?? []), e.from]);
    });
    const walk = (start: string, graph: Map<string, string[]>) => {
      const stack = [start];
      while (stack.length) {
        const id = stack.pop()!;
        if (lit.has(id) && id !== start) continue;
        lit.add(id);
        (graph.get(id) ?? []).forEach((next) => { if (!lit.has(next)) stack.push(next); });
      }
    };
    walk(selected, forward);
    walk(selected, backward);
  }
  const dim = (id: string) => selected !== null && lit.size > 0 && !lit.has(id);

  const nodes: FlowNode[] = [];
  const position = new Map<string, number>();
  let y = 0;
  held.forEach((item) => {
    position.set(item.id, y);
    nodes.push({
      id: item.id, type: "evidence" in item ? "evidence" : "query", position: { x: COL.evidence, y },
      width: SIZE.evidence.w, height: SIZE.evidence.h,
      data: ("evidence" in item ? { kind: "evidence", evidence: item.evidence } : { kind: "query", query: item.query }) as never,
    });
    y += SIZE.evidence.h + GAP;
  });
  const heldHeight = y;

  // Records sit level with the middle of what is held of them.
  const sources = state.sources.filter((s) => held.some((h) => "evidence" in h && sourceRef(h) === s.ref));
  const centre = (ref: string) => {
    const ys = held.filter((h) => "evidence" in h && sourceRef(h) === ref).map((h) => position.get(h.id)! + SIZE.evidence.h / 2);
    return ys.reduce((a, b) => a + b, 0) / Math.max(1, ys.length);
  };
  let floor = -Infinity;
  [...sources].sort((a, b) => centre(a.ref) - centre(b.ref)).forEach((source) => {
    const top = Math.max(centre(source.ref) - SIZE.source.h / 2, floor);
    floor = top + SIZE.source.h + GAP;
    nodes.push({ id: source.ref, type: "source", position: { x: COL.source, y: top }, width: SIZE.source.w, height: SIZE.source.h, data: { kind: "source", source } as never });
  });

  // Drafts: one column per depth, in the order they were written.
  const columnY = new Map<number, number>();
  const perColumn = new Map<number, number>();
  artifacts.forEach((a) => perColumn.set(depth.get(a.artifact_id)!, (perColumn.get(depth.get(a.artifact_id)!) ?? 0) + 1));
  artifacts.forEach((artifact) => {
    const d = depth.get(artifact.artifact_id)!;
    const total = perColumn.get(d)! * (SIZE.draft.h + GAP) - GAP;
    const start = Math.max(0, (heldHeight - GAP - total) / 2);
    const top = columnY.get(d) ?? start;
    columnY.set(d, top + SIZE.draft.h + GAP);
    nodes.push({ id: artifact.artifact_id, type: "draft", position: { x: COL.draft + d * COL.step, y: top }, width: SIZE.draft.w, height: SIZE.draft.h, data: { kind: "draft", artifact } as never });
  });

  nodes.forEach((node) => { (node.data as { dim: boolean; active: boolean }).dim = dim(node.id); (node.data as { active: boolean }).active = node.id === selected; });

  const label = (id: string, x: number, text: string, count: number): FlowNode => ({ id, type: "label", position: { x, y: -36 }, data: { kind: "label", text, count } as never, selectable: false, focusable: false, draggable: false });
  nodes.push(label("label-source", COL.source, "Chart records", sources.length), label("label-held", COL.evidence, "Evidence held", held.length), label("label-draft", COL.draft, "Drafts", artifacts.length));

  const present = new Set(nodes.map((n) => n.id));
  const edges: FlowEdge[] = [];
  state.edges.forEach((edge) => {
    if (!present.has(edge.from) || !present.has(edge.to)) return;
    const target = artifactById.get(edge.to);
    const from = evidenceById.get(edge.from) ?? queryById.get(edge.from) ?? artifactById.get(edge.from);
    let stroke = INK.line;
    let dash: string | undefined;
    if (edge.kind === "SNAPSHOT_OF") {
      const snapshot = evidenceById.get(edge.to);
      stroke = snapshot?.status === "CURRENT" ? INK.line : INK.faint;
      dash = snapshot?.status === "CURRENT" ? undefined : "4 4";
    } else if (target) {
      const upstreamGone = "status" in (from ?? {}) ? (from as Evidence | Query).status !== "CURRENT" : (from as Artifact | undefined)?.evidence_state !== "CURRENT";
      if (target.evidence_state === "SUPERSEDED") { stroke = INK.faint; dash = "4 4"; }
      else if (target.evidence_state === "STALE" && upstreamGone) stroke = INK.stale;
      else if (target.evidence_state === "UNVERIFIED") { stroke = INK.hold; dash = "2 4"; }
      else if (edge.kind === "QUERY") dash = "6 4";
    }
    const faded = selected !== null && lit.size > 0 && !(lit.has(edge.from) && lit.has(edge.to));
    edges.push({
      id: edge.id, source: edge.from, target: edge.to, type: "default", focusable: false,
      style: { stroke, strokeWidth: stroke === INK.stale ? 1.75 : 1.25, strokeDasharray: dash, opacity: faded ? 0.18 : 1 },
      markerEnd: edge.kind === "SNAPSHOT_OF" ? undefined : { type: MarkerType.ArrowClosed, color: stroke, width: 14, height: 14 },
    });
  });
  // A search rests on the records it returned.
  held.forEach((item) => {
    if (!("query" in item)) return;
    item.query.members.forEach((member) => {
      const ref = `${item.query.resource_type}/${member.resource_id}`;
      if (!present.has(ref)) return;
      const faded = selected !== null && lit.size > 0 && !lit.has(item.id);
      edges.push({ id: `m-${item.id}-${member.resource_id}`, source: ref, target: item.id, type: "default", focusable: false, style: { stroke: INK.faint, strokeDasharray: "2 4", opacity: faded ? 0.18 : 1 } });
    });
  });
  return { nodes, edges };
}

function Fit({ signature }: { signature: string }) {
  const flow = useReactFlow();
  useEffect(() => {
    const timer = window.setTimeout(() => void flow.fitView({ padding: 0.12, duration: 240, maxZoom: 1 }), 40);
    return () => window.clearTimeout(timer);
  }, [flow, signature]);
  return null;
}

export function Graph({ state, selected, onSelect }: { state: DemoState; selected: string | null; onSelect: (id: string | null) => void }) {
  const { nodes, edges } = useMemo(() => build(state, selected), [state, selected]);
  const signature = nodes.map((n) => n.id).join("|");
  return (
    <ReactFlowProvider>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes as never}
        onNodeClick={(_, node) => node.type !== "label" && onSelect(node.id)}
        onPaneClick={() => onSelect(null)}
        nodesDraggable={false}
        nodesConnectable={false}
        edgesFocusable={false}
        minZoom={0.4}
        maxZoom={1.4}
        fitView
        fitViewOptions={{ padding: 0.12, maxZoom: 1 }}
        proOptions={{ hideAttribution: true }}
        aria-label="Dependency graph from chart records through held evidence to drafts"
      >
        <Background variant={BackgroundVariant.Dots} gap={24} size={1} color="rgba(255,232,234,0.07)" />
        <Controls showInteractive={false} position="bottom-right" />
        <Fit signature={signature} />
      </ReactFlow>
    </ReactFlowProvider>
  );
}
