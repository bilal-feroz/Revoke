// Thin client for the gateway's REST API. Every type mirrors what the server actually returns.

export type EvidenceState = "CURRENT" | "STALE" | "UNVERIFIED" | "SUPERSEDED";
export type ReviewState = "DRAFT" | "REVIEW_REQUIRED" | "APPROVED" | "REJECTED";
export type DeliveryState = "NOT_DELIVERED" | "DELIVERED" | "ACTED_UPON";

export interface Fields {
  resource_type: string;
  resource_id: string;
  display?: string | null;
  source_status?: string | null;
  value?: number | string | null;
  unit?: string | null;
  effective?: string | null;
  conclusion?: string | null;
  clinical_status?: string | null;
  criticality?: string | null;
  recorded?: string | null;
}

export interface Source {
  ref: string;
  resource_type: string;
  resource_id: string;
  patient_id: string | null;
  version: string;
  last_updated: string;
  versions: number;
  fields: Fields;
  tracked: boolean;
  current_evidence_id: string | null;
  availability: string | null;
  last_checked_at: string | null;
}

export interface Evidence {
  evidence_id: string;
  source_identity: { resource_type: string; resource_id: string; source_system: string };
  scope: { patient_id: string; encounter_id: string | null };
  source_version: string;
  source_last_updated: string;
  projection_hash: string;
  fetched_at: string;
  status: "CURRENT" | "SUPERSEDED" | "WITHDRAWN";
  fields: Fields;
  source_locator: string;
}

export interface QueryMember { resource_id: string; evidence_id: string; projection_sha256: string }
export interface Query {
  query_id: string;
  resource_type: string;
  params: Record<string, string>;
  result_count: number;
  members: QueryMember[];
  result_set_hash: string;
  status: "CURRENT" | "SUPERSEDED";
  fetched_at: string;
  last_checked_at: string;
}

export interface DependencyRef { type: "EVIDENCE" | "QUERY" | "ARTIFACT"; ref: string; origin: "AUTO_CAPTURED" | "DECLARED" }
export interface Artifact {
  artifact_id: string;
  logical_artifact_id: string;
  revision: number;
  artifact_type: string;
  evidence_state: EvidenceState;
  review_state: ReviewState;
  delivery_state: DeliveryState;
  supersedes_artifact_id: string | null;
  dependencies: DependencyRef[];
  content_sha256: string;
  created_at: string;
  agent_id: string;
  generator: "llm" | "fixture" | "external";
  run_id: string;
  content: string;
  reason_codes: string[];
}

export interface Edge { id: string; from: string; to: string; kind: "SNAPSHOT_OF" | "EVIDENCE" | "QUERY" | "ARTIFACT"; origin?: string }
export interface SourceEvent {
  event_id: string;
  resource: string;
  change_kind: string;
  cause: string;
  occurred_at: string | null;
  ingested_at: string;
  detection_ms: number | null;
  detail: { impacted_artifact_ids?: string[] };
}
export interface ImpactRow { impact_id: string; artifact_id: string; source_event_id: string | null; reason_code: string; old_ref: string | null; new_ref: string | null; path: string[]; created_at: string }
export interface Review { review_id: string; artifact_id: string; kind: string; assigned_role: string; state: "OPEN" | "CLOSED"; disposition: string | null; reviewer_id: string | null; note: string | null; created_at: string; reviewed_at: string | null }
export interface Notice { notice_id: string; delivery_id: string; artifact_id: string; kind: "RECIPIENT_NOTICE" | "ESCALATION"; assigned_role: string; state: "OPEN" | "ACKNOWLEDGED"; created_at: string; acknowledged_at: string | null; acknowledged_by: string | null; note: string | null }
export interface Delivery { delivery_id: string; artifact_id: string; channel: string; recipient_role: string; delivered_at: string; receipt: string; content_sha256: string; acted_upon_at: string | null }
export interface AuditEvent { id: number; trace_id: string; event_type: string; object_ref: string | null; actor_id: string; timestamp: string; meta: Record<string, unknown> }
export interface McpCall { id: number; trace_id: string; run_id: string | null; tool: string; arguments: Record<string, unknown>; ok: boolean; error_code: string | null; duration_ms: number; timestamp: string }
export interface Fault { target: string; fault: string }

export interface Metrics {
  artifacts_total: number;
  artifacts_by_evidence_state: Record<EvidenceState, number>;
  open_reviews: number;
  open_notices: number;
  deliveries: number;
  source_events: number;
  gate_checks: number;
  stale_delivery_attempts: number;
  stale_delivery_attempts_refused: number;
  mcp_calls: number;
  source_requests: number;
  detection_ms_median: number | null;
  detection_samples: number;
}

export interface DemoState {
  workspace: { id: string; hospital_name: string; source_system: string; patient_id: string; encounter_id: string; reset_generation: number };
  sources: Source[];
  evidence: Evidence[];
  queries: Query[];
  artifacts: Artifact[];
  edges: Edge[];
  source_events: SourceEvent[];
  impacts: ImpactRow[];
  reviews: Review[];
  notices: Notice[];
  deliveries: Delivery[];
  audit: AuditEvent[];
  mcp_calls: McpCall[];
  faults: Fault[];
  metrics: Metrics;
  /** Which server instance answered. It changes when the gateway restarts, or when a host replaces the instance. */
  instance: string;
}

export interface Role { key: string; title: string; agent_id: string; artifact_type: string; summary: string; reads: string[]; searches: string[]; builds_on: string | null }
export interface Runtime {
  workspace_id: string;
  mcp: { transport: string; url: string; tools: string[]; stdio_command: string; sessions: "stateless" | "stateful" };
  hosting: { mode: "local" | "serverless"; instance: string; started_at: string; agent_transport: string; storage: string; shared_store: boolean; note: string | null };
  agent: { llm_configured: boolean; llm_model: string; roles: Role[] };
  access: { demo_token_required: boolean };
  oracle: { service_root: string; mode: string };
  sandcovery: { configured: boolean; state: string; message: string; base_url: string; fixed_command: string };
  receipts: { format: string; key_id: string; public_key: string; keys_url: string; wellknown_verify_url: string };
  wellknown: { agent_id: string; record_url: string; api: string };
  catalog: { events: { key: string; label: string; description: string }[]; faults: { key: string; label: string; target: string; fault: string }[] };
}

/** A delivery receipt in Wellknown's signed task receipt format (v1). */
export interface SignedReceipt { format: string; body: Record<string, unknown>; hash: string; providerSignature: string; keyId: string; publicKey: string; keysUrl: string }

export interface FieldDiff { path: string; label: string; change: "changed" | "added" | "removed"; old: unknown; new: unknown }
export interface ImpactView {
  impact_id: string;
  artifact_id: string;
  reason_code: string;
  dependency_path: string[];
  created_at: string;
  source: { resource: string; change_kind: string; cause: string; detection_ms: number | null; ingested_at: string } | null;
  diff: FieldDiff[];
  query_change: { resource_type: string; old_count: number; new_count: number; added: { resource_id: string; fields: Fields }[]; removed: { resource_id: string; fields: Fields }[]; modified: { resource_id: string; fields: Fields }[] } | null;
}

export interface ReviewPacket {
  artifact: Artifact & { content_label: string };
  review: Review | null;
  reason_codes: string[];
  impacts: ImpactView[];
  evidence: (Evidence & { origin: string })[];
  queries: Query[];
  upstream_artifacts: Artifact[];
  replacement: Artifact | null;
  can_approve: boolean;
  approve_blocked_reason: string | null;
  side_effects: string;
}

export interface Validation {
  permitted: boolean;
  requested_use: string;
  evidence_state: EvidenceState;
  review_state: ReviewState;
  reason_codes: string[];
  source_requests: number;
  duration_ms: number;
  next_step: string;
}

export interface AgentRun { ok: boolean; error: string | null; mode: string; label: string; model: string | null; role: string; artifact_id: string | null; transport: string; mcp_calls: number; refused_calls: number; elapsed_ms: number }

export interface Pair { count: number; of: number; rate: number | null }
export interface Timing { samples: number; median_ms: number | null; max_ms: number | null }
export interface StrategySummary {
  stale_outputs_detected: Pair;
  unaffected_outputs_flagged: Pair;
  stale_deliveries_prevented: Pair;
  safe_deliveries_released: Pair;
  unverifiable_deliveries_held: Pair;
  delivered_copies_followed_up: Pair;
  acted_upon_copies_escalated: Pair;
  first_detection_point: Record<string, number>;
  change_to_flag: Timing;
  gate_check: Timing;
  ehr_requests: { generation: number; approval: number; change_handling: number; delivery_gate: number; total: number; added_vs_cached: number };
  review_workload: { reviews_opened_by_changes: number; recipient_notices: number; escalations: number };
}
export interface CaseOutput { alias: string; truth: string; flag_at_end: string | null; ever_flagged_stale: boolean; first_flagged: string | null; follow_up: string | null }
export interface CaseDelivery { target: string; truth: string; released: boolean }
export interface BenchCase {
  id: string;
  title: string;
  tests: string;
  results: Record<string, { outputs: CaseOutput[]; deliveries: CaseDelivery[]; ehr_requests: { total: number } }>;
}
export interface BenchResults {
  suite: string;
  label: string;
  wall_ms: number;
  case_count: number;
  environment: { python: string; platform: string; storage: string; source: string; note: string };
  strategies: { key: string; label: string }[];
  summary: Record<string, StrategySummary>;
  cases: BenchCase[];
  executed_in?: { runner: string };
}
export interface BenchRun { run_id: string; runner: string; status: "RUNNING" | "COMPLETED" | "FAILED"; started_at: string; finished_at: string | null; error: string | null; results?: BenchResults; summary?: Record<string, StrategySummary> | null }

export interface OracleCheck {
  ok: boolean;
  status: string;
  service_root: string;
  mode: string;
  writes_performed: number;
  summary: string;
  caveat: string;
  checked_at?: string;
  steps: { name: string; method: string; path: string; http_status: number | null; elapsed_ms: number | null; ok: boolean; error?: string; result?: Record<string, unknown> }[];
}

export class ApiError extends Error {
  code: string;
  status: number;
  detail: Record<string, unknown>;
  remediation: string | null;
  constructor(status: number, body: { code?: string; message?: string; detail?: Record<string, unknown>; remediation?: string }) {
    super(body.message ?? `Request failed (${status})`);
    this.status = status;
    this.code = body.code ?? "HTTP_ERROR";
    this.detail = body.detail ?? {};
    this.remediation = body.remediation ?? null;
  }
}

const TOKEN_KEY = "revoke.session";
let token: string | null = sessionStorage.getItem(TOKEN_KEY);
let reviewer = sessionStorage.getItem(`${TOKEN_KEY}.reviewer`) === "1";

async function raw<T>(method: string, path: string, body?: unknown, withSession = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (withSession && token) headers["x-revoke-session"] = token;
  let response: Response;
  try {
    response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, { code: "GATEWAY_UNREACHABLE", message: "The gateway did not answer. Is the backend running on port 8000?" });
  }
  const text = await response.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = null;
  }
  if (!response.ok) {
    const error = (parsed as { error?: Record<string, unknown> } | null)?.error;
    throw new ApiError(response.status, (error as never) ?? { message: `The gateway answered ${response.status}.` });
  }
  return parsed as T;
}

async function ensureSession(demoToken?: string): Promise<void> {
  if (token) return;
  const created = await raw<{ token: string }>("POST", "/api/session", { demo_token: demoToken ?? null });
  token = created.token;
  reviewer = false;
  sessionStorage.setItem(TOKEN_KEY, token);
  sessionStorage.removeItem(`${TOKEN_KEY}.reviewer`);
}

/** A state-changing call. Opens a console session on first use and reopens it once if the server restarted. */
async function act<T>(path: string, body: unknown = {}): Promise<T> {
  await ensureSession();
  try {
    return await raw<T>("POST", path, body, true);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401 && error.code === "NOT_AUTHORIZED" && !path.includes("/decision") && !path.includes("/acknowledge")) {
      token = null;
      await ensureSession();
      return raw<T>("POST", path, body, true);
    }
    throw error;
  }
}

export const api = {
  isReviewer: () => reviewer,
  hasSession: () => token !== null,
  openSession: (demoToken?: string) => ensureSession(demoToken),
  async becomeReviewer(): Promise<void> {
    // The role is part of the signed session token, so taking it means swapping tokens.
    const elevated = await act<{ token: string }>("/api/session/reviewer");
    token = elevated.token;
    sessionStorage.setItem(TOKEN_KEY, token);
    reviewer = true;
    sessionStorage.setItem(`${TOKEN_KEY}.reviewer`, "1");
  },
  leaveReviewerRole(): void {
    // Roles are per session on the server; dropping the session drops the role.
    token = null;
    reviewer = false;
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(`${TOKEN_KEY}.reviewer`);
  },

  runtime: () => raw<Runtime>("GET", "/api/runtime"),
  state: () => raw<DemoState>("GET", "/api/demo/state"),
  lastEvent: (after: number) => raw<{ last_id: number; instance: string }>("GET", `/api/events?after=${after}`),
  impacts: (artifactId: string) => raw<{ impacts: ImpactView[] }>("GET", `/api/impacts?artifact_id=${encodeURIComponent(artifactId)}`),
  evidenceDiff: (evidenceId: string) => raw<{ identical: boolean; diff: FieldDiff[]; new: Evidence }>("GET", `/api/evidence/${encodeURIComponent(evidenceId)}/diff`),

  reset: () => act<{ reset_generation: number }>("/api/demo/reset"),
  runAgent: (role: string, mode: "fixture" | "llm") => act<AgentRun>("/api/demo/run-agent", { role, mode }),
  sourceEvent: (key: string, notify = true) => act<{ label: string; outcomes: { impacted_artifact_ids?: string[]; changed?: boolean }[]; notified: boolean }>(`/api/demo/events/${key}`, { notify }),
  setFault: (key: string, enabled: boolean) => act(`/api/demo/faults/${key}`, { enabled }),
  sweep: () => act<{ records_checked: number; queries_checked: number; impacted_artifact_ids: string[]; unverified_artifact_ids: string[]; source_requests: number }>("/api/demo/sweep"),

  validate: (artifactId: string, requestedUse: "export" | "deliver" | "review_preview" = "export") =>
    act<Validation>(`/api/artifacts/${artifactId}/validate`, { requested_use: requestedUse, refresh: true }),
  deliver: (artifactId: string) => act<Delivery & { validation: Validation }>(`/api/artifacts/${artifactId}/deliver`, {}),
  regenerate: (artifactId: string, mode: "fixture" | "llm") => act<AgentRun>(`/api/artifacts/${artifactId}/regenerate`, { mode }),
  openReview: (artifactId: string) => act<ReviewPacket>(`/api/artifacts/${artifactId}/review-packet`, {}),
  decide: (reviewId: string, decision: "approve" | "reject", note?: string) => act(`/api/reviews/${reviewId}/decision`, { decision, note: note || null }),
  actedUpon: (deliveryId: string) => act(`/api/deliveries/${deliveryId}/acted-upon`, { note: "Reported by the simulated receiving system" }),
  acknowledge: (noticeId: string, note?: string) => act(`/api/notices/${noticeId}/acknowledge`, { note: note || null }),
  signedReceipt: (deliveryId: string) => raw<SignedReceipt>("GET", `/api/deliveries/${encodeURIComponent(deliveryId)}/signed-receipt`),
  checkReceipt: (deliveryId: string, receipt: string) =>
    raw<{ signature_valid: boolean; revoked: boolean; accept: boolean; evidence_state_now: EvidenceState }>("POST", "/api/gate/check-receipt", { delivery_id: deliveryId, receipt }),

  integrations: () => raw<{ oracle: { service_root: string; last_check: { ok: boolean; checked_at: string; detail: OracleCheck } | null }; sandcovery: Runtime["sandcovery"] }>("GET", "/api/integrations"),
  oracleCheck: () => act<OracleCheck>("/api/integrations/oracle/check"),
  benchmarks: () => raw<{ runs: BenchRun[] }>("GET", "/api/benchmarks"),
  benchmark: (runId: string) => raw<BenchRun>("GET", `/api/benchmarks/${runId}`),
  runBenchmark: (runner: "local" | "sandcovery") => act<BenchRun>("/api/benchmarks/run", { runner }),
};
