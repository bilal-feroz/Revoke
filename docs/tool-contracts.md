# Tool contracts

The MCP server is named `revoke`. It serves Streamable HTTP at `/mcp` and stdio through `python -m app.mcp.stdio`. Both expose the same ten tools.

## Envelope

Every tool returns the same structure, as structured content and as JSON text.

```json
{
  "ok": true,
  "trace_id": "7f0c2a1e-...",
  "data": {},
  "warnings": [],
  "error": null
}
```

On refusal `ok` is false, the MCP result is flagged as an error, and `error` carries a machine-readable code, a message, what to do next, and detail.

```json
{
  "ok": false,
  "trace_id": "7f0c2a1e-...",
  "data": {},
  "warnings": [],
  "error": {
    "code": "RUN_CLOSED",
    "message": "The run is closed. A run ends when its artifact is registered.",
    "remediation": "Begin a new run so that fresh evidence is captured.",
    "detail": { "run_id": "run_...", "artifact_id": "art_..." }
  }
}
```

Every call is logged with its arguments, result, duration and trace id. Long strings in the log are truncated.

All tools take `workspace_id`. The demo workspace is `ws_demo`.

## Tools

### revoke_begin_run

Starts a run scoped to one patient.

| Argument | |
|---|---|
| `patient_id` | Required |
| `agent_id` | Required |
| `purpose` | Required. Short slug, for example `shift_handover` |
| `encounter_id` | Optional |
| `runner` | `llm`, `fixture` or `external` (default) |

Returns `run_id`, `scope`, `status`, `started_at`.

### revoke_read_evidence

Reads one record and stores an immutable snapshot.

| Argument | |
|---|---|
| `run_id` | Required |
| `resource_type` | `Observation`, `DiagnosticReport` or `AllergyIntolerance` |
| `resource_id` | Required |

Returns `evidence_id`, `source_identity`, `scope`, `source_version`, `projection_hash`, `fetched_at`, `status`, `usable_for_draft`, `fields`, `captured_in_run`. `fields` holds the display values, such as `display`, `value`, `unit`, `source_status`, `effective`.

### revoke_search_evidence

Runs a patient-scoped search. Patient and encounter come from the run.

| Argument | |
|---|---|
| `run_id` | Required |
| `resource_type` | As above |
| `params` | Optional. Allowed: Observation `category`, `code`; DiagnosticReport `code`; AllergyIntolerance `clinical-status` |

Returns `query_id`, `result_count`, `result_set_hash`, `records` (each an evidence handle), `withdrawn_excluded`, `captured_in_run`. The result set is tracked: if a matching record is added or removed later, artifacts registered under this run become stale.

### revoke_read_artifact

Reads another registered draft to build on it. The upstream dependency is captured.

| Argument | |
|---|---|
| `run_id` | Required |
| `artifact_id` | Required |

### revoke_register_artifact

Registers a draft as an immutable revision and closes the run. The gateway attaches everything the run captured.

| Argument | |
|---|---|
| `run_id` | Required |
| `artifact_type` | Lowercase slug, for example `handover_draft` |
| `draft_content` | Required |
| `idempotency_key` | Required, 8 to 100 characters. A repeat with the same key returns the first result |
| `declared_evidence_ids` | Optional. Cross-checked; unknown handles are refused |
| `upstream_artifact_ids` | Optional |
| `exclusions` | Optional list of `{evidence_id, reason}`. Logged |

Returns `artifact_id`, `logical_artifact_id`, `revision`, `evidence_state`, `review_state`, `delivery_state`, `dependencies`, `evidence_count`, `query_count`, `upstream_count`, `content_sha256`, `idempotent_replay`. The artifact starts as `DRAFT`. This call never approves anything.

### revoke_register_replacement

Registers a new revision that replaces a stale or rejected draft. Needs a new run with freshly read evidence.

| Argument | |
|---|---|
| `run_id` | Required |
| `prior_artifact_id` | Required |
| `draft_content` | Required |
| `idempotency_key` | Required |
| `upstream_artifact_ids` | Optional |

The prior revision is kept and marked `SUPERSEDED`. The replacement needs human review.

### revoke_validate_artifact

Checks an artifact before use.

| Argument | |
|---|---|
| `artifact_id` | Required |
| `requested_use` | `review_preview`, `export` (default) or `deliver` |
| `refresh` | Default true: re-read every source |
| `max_age_seconds` | 0 to 3600. Default 0 |

Returns `permitted`, `evidence_state`, `review_state`, `reason_codes`, `label`, `checked_dependency_ids`, `impacted_source_refs`, `unverifiable`, `source_requests`, `duration_ms`, `next_step`.

`review_preview` is always permitted. `export` and `deliver` are permitted only when evidence is `CURRENT` and review is `APPROVED`.

### revoke_request_delivery

Asks the gateway to release an artifact.

| Argument | |
|---|---|
| `artifact_id` | Required |
| `channel` | `synthetic_outbox` (default) or `local_export` |
| `recipient_role` | Default `ward-clinician` |

On success returns `delivery_id`, `receipt`, `signed_receipt`, `content`, `content_sha256`, `delivered_at`, `validation`. `signed_receipt` is a public receipt in Wellknown's task receipt format: `body`, `hash`, `providerSignature` (Ed25519, base64url), `keyId`, `publicKey` and `keysUrl`. Otherwise fails with `DELIVERY_DENIED` and the validation result in `detail`. Nothing is written to a health record.

### revoke_get_impacts

Lists artifacts affected by a source event, or the events that affected one artifact. Give exactly one of `source_event_id` or `artifact_id`. Each impact carries the dependency path, old and new evidence and a field-level `diff` of `{label, old, new}`.

### revoke_get_review_packet

Returns what a reviewer needs for one artifact: the draft with its content label, the open review, impacts, evidence, searches, upstream drafts, replacement status, and whether approval is possible. Creates or retrieves a local review record. No clinical side effects.

## What is not a tool

Approval. Only a person in the console can approve or reject, through `POST /api/reviews/{review_id}/decision` with the reviewer role. There is also no tool to fetch an arbitrary URL, run a command, write to the clinical source, or acknowledge a notice.

## Reason codes

Returned by validation and inside `DELIVERY_DENIED`.

| Code | Meaning |
|---|---|
| `EVIDENCE_STALE` | At least one dependency no longer matches the source |
| `EVIDENCE_SUPERSEDED` | A record the artifact read has a newer version |
| `EVIDENCE_WITHDRAWN` | A record the artifact read is now entered-in-error or cancelled |
| `QUERY_RESULT_SET_CHANGED` | A search the artifact ran now returns different records |
| `UPSTREAM_ARTIFACT_STALE` | A draft it was built on is stale |
| `UPSTREAM_SUPERSEDED` | A draft it was built on has been replaced |
| `EVIDENCE_UNVERIFIED` | A source could not be checked |
| `SOURCE_UNAVAILABLE` | The source could not be reached |
| `SCOPE_UNVERIFIABLE` | The source returned the record under a different patient |
| `DEPENDENCY_MISSING` | A recorded dependency no longer exists |
| `ARTIFACT_SUPERSEDED` | This revision has been replaced |
| `REVIEW_NOT_APPROVED` | No person has approved this revision |
| `REVIEW_REJECTED` | A person rejected this revision |

## Error codes

`SCOPE_MISMATCH`, `RESOURCE_NOT_FOUND`, `UNSUPPORTED_RESOURCE`, `SOURCE_UNAVAILABLE`, `WITHDRAWN_SOURCE`, `INVALID_EVIDENCE`, `MISSING_DEPENDENCIES`, `CROSS_SCOPE_DEPENDENCY`, `CYCLE`, `CONFLICT`, `RUN_NOT_FOUND`, `RUN_CLOSED`, `ARTIFACT_NOT_FOUND`, `WORKSPACE_NOT_FOUND`, `INVALID_INPUT`, `DELIVERY_DENIED`, `STALE_EVIDENCE_CANNOT_BE_APPROVED`, `REVIEW_NOT_FOUND`, `NOT_AUTHORIZED`, `RATE_LIMITED`, `INTERNAL_ERROR`.

Messages and remediation text for each are in `backend/app/domain/errors.py`.

## REST endpoints for the hospital side

| Endpoint | Caller | Purpose |
|---|---|---|
| `POST /api/ingest/notifications` | Event infrastructure | "This record changed." Body: `notification_id`, `resource_type`, `resource_id`, optional `version_hint`, `emitted_at`. The payload is not trusted; the gateway re-fetches |
| `POST /api/gate/check-receipt` | Receiving system | Body: `delivery_id`, `receipt`, optional `content_sha256`. Returns `signature_valid`, `revoked`, `accept`, `evidence_state_now` |
| `GET /api/deliveries/{id}/signed-receipt` | Anyone | Re-issues the public receipt for a delivery. The same delivery always yields the same receipt |
| `POST /api/receipts/verify` | Anyone | Body: `body`, `providerSignature`. Returns `hash`, `signature_valid`, `key_id`, `provider_matches` |
| `GET /.well-known/revoke-receipt-keys.json` | Anyone | The public key, as raw base64url, JWK and PEM. Open to any origin |
| `POST /api/deliveries/{id}/acted-upon` | Receiving system | Reports that a delivered copy was used |
| `POST /api/reviews/{id}/decision` | Reviewer | `{"decision": "approve" or "reject", "note": ...}` |
| `POST /api/notices/{id}/acknowledge` | Reviewer | Acknowledges a notice about a delivered copy |

Every call sends the session token from `POST /api/session` in the `X-Revoke-Session` header. The token is signed and carries its role: `POST /api/session/reviewer` returns a new token for the simulated reviewer, and the reviewer endpoints need that one. In this prototype that includes the event feed and the receiving system's acted-upon report; a deployment would give each its own credential. `check-receipt`, the receipt endpoints and the key document need no session.
