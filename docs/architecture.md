# Architecture

REVOKE is one process: a FastAPI application that serves the MCP endpoint, a REST API and the built console, backed by SQLite.

```
 agents (MCP clients)                hospital side                    people
        |                                 |                              |
   /mcp  (10 tools)          /api/ingest/notifications           console  /api/*
        |                    /api/gate/check-receipt                     |
        +---------------------------+-----+------------------------------+
                                    |
                              domain services
          evidence   changes   artifacts   validation   delivery   reviews
                                    |
                    source adapter           SQLite (WAL)
                  (synthetic hospital)
```

## The five layers

| Layer | What it does | Where |
|---|---|---|
| Clinical data | Scoped FHIR R4 style reads and searches | `backend/app/adapters` |
| Change detection | Notifications from the hospital's event feed, plus a polling sweep | `domain/changes.py` |
| Invalidation | Deterministic dependency engine | `domain/changes.py`, `domain/artifacts.py` |
| Agent interface | MCP tools | `backend/app/mcp` |
| Enforcement | Validation gate, signed receipts, delivery ledger | `domain/validation.py`, `domain/delivery.py` |

MCP and REST are thin. Both call the same domain functions inside one transaction per request, so a tool call and a console click cannot disagree.

## Automatic dependency capture

1. `revoke_begin_run` creates a run scoped to one patient, and optionally one encounter, and returns a server-issued `run_id`.
2. Every `revoke_read_evidence`, `revoke_search_evidence` and `revoke_read_artifact` made with that id writes a row to the run's read ledger.
3. `revoke_register_artifact` attaches everything in the ledger as dependencies and closes the run.

The agent sends no dependency list. If it sends one, the list is cross-checked and unknown handles are refused. To leave out something it read, the agent must give a reason, and the exclusion is logged. Patient and encounter come from the run, never from tool arguments, so a search cannot widen its own scope.

## Evidence

A read fetches the record, projects it and stores an immutable snapshot.

- **Projection.** Only clinically meaningful fields are kept, with numbers and timestamps put in a canonical form. The snapshot is identified by the hash of that projection. A version bump that changes only metadata hashes the same and invalidates nothing.
- **Head.** One pointer per source record to the latest snapshot the gateway successfully retrieved.
- **Query snapshot.** A search stores its parameters, its scope and a hash of the set of matching record ids and their hashes.

Withdrawn records (entered-in-error, cancelled) are refused as evidence.

## Change detection

Every path that touches a source goes through one function, `observe`: re-fetch, project, compare hashes with the head.

| Path | Trigger |
|---|---|
| Notification | The hospital's event infrastructure posts to `/api/ingest/notifications` |
| Polling sweep | Re-reads every tracked record and re-runs every tracked search |
| Agent read | Any read or search through the gateway |
| Gate | Every validation with `refresh: true`, and every delivery |

A notification's payload is never trusted. It only names the record to re-fetch. That makes duplicate and out-of-order notifications harmless: an old one triggers a re-fetch that finds nothing new.

When a record changes, the gateway also re-runs the tracked searches for that patient and resource type. That is how a new allergy invalidates a draft that never read it.

## Invalidation

A change to a snapshot or to a result set marks every artifact that depends on it stale, then every artifact built on those, and so on. For each affected artifact the gateway records an impact with the dependency path, the old and new evidence and a field-level difference.

- An approved artifact loses its approval.
- One review is opened per artifact, however many events hit it.
- If a copy was delivered, the recipient role gets a notice. If it was reported as acted upon, the notice is an escalation.

No model takes part in this. Staleness is a hash comparison and a graph walk.

## States

| | Values |
|---|---|
| Evidence state | `CURRENT`, `STALE`, `UNVERIFIED`, `SUPERSEDED` |
| Review state | `DRAFT`, `REVIEW_REQUIRED`, `APPROVED`, `REJECTED` |
| Delivery state | `NOT_DELIVERED`, `DELIVERED`, `ACTED_UPON` |

`UNVERIFIED` means the source could not be read or returned the record under a different patient. Nobody can tell whether the draft is still right, so the gate holds it. When the source comes back unchanged the draft returns to `CURRENT`.

A stale artifact is never edited. A replacement is a new revision from a new run with freshly read evidence. The old revision is kept and marked `SUPERSEDED`, and the new one needs its own review.

## The gate

`revoke_validate_artifact` re-reads every record and re-runs every search the artifact depends on, directly or through upstream drafts, then checks review state. `review_preview` is always permitted, with the content labelled if it is not current. `export` and `deliver` are permitted only when evidence is `CURRENT` and review is `APPROVED`.

`revoke_request_delivery` runs the same validation in the same transaction as the release and returns the content with a receipt: an HMAC-SHA256 over the delivery id, artifact id, content hash and timestamp.

`POST /api/gate/check-receipt` is what a receiving system calls. It answers whether the signature is valid, whether the delivery has since been revoked, and whether the content should be accepted now.

The release also carries `signed_receipt`, a public receipt in Wellknown's task receipt format (v1). Its body names the delivery as the nonce, the content hash as input and output hash, the custom capability `revoke.delivery-gate`, and REVOKE's Wellknown agent id as provider. The body is serialised as canonical JSON (keys sorted, no whitespace), hashed with SHA-256, and the hex digest is signed with Ed25519. The public key is served at `/.well-known/revoke-receipt-keys.json` as raw base64url, JWK and PEM.

The two receipts answer different questions. The HMAC receipt asks REVOKE "may I still use this copy?", and only REVOKE can answer, because a copy can be revoked later. The Ed25519 receipt proves "REVOKE released exactly this content at this time" to anyone, without asking REVOKE. It cannot say whether the copy has since been revoked.

`src/receipts.ts` in the console checks a public receipt without trusting the server's answer: it recomputes the hash and verifies the signature with WebCrypto. `POST /api/receipts/verify` does the same on the server for clients without Ed25519.

## Discovery

- `/.well-known/ard.json` and `/.well-known/ai-catalog.json`: an Agentic Resource Discovery catalog with one entry, the MCP server
- `/mcp/server.json`: an MCP server card in the MCP registry's `server.json` shape
- `/robots.txt`: advertises the catalog with an `Agentmap:` line
- `/.well-known/wellknown-verify.txt`: the token that proved ownership of REVOKE's Wellknown record

## The integration boundary

MCP is how agents talk to the gateway. It is not an enforcement mechanism: nothing in the protocol stops an agent from skipping a tool. Enforcement comes from the two ends that the hospital controls.

- **The agent host** routes every release through `revoke_request_delivery`.
- **The receiving system** refuses content without a valid receipt and checks it again before acting.

A sink that accepts content without a receipt is outside this control.

## Why MCP and not an event bus

They do different jobs, and REVOKE uses both ends.

- An event bus such as Kafka, an HL7 feed or FHIR Subscriptions moves change events. It is the right input for change detection, and `/api/ingest/notifications` is where it plugs in.
- An event bus does not know which AI output rests on which version of which record. That link only exists if something sits between the agent and the chart when the agent reads. MCP is where agents already make those reads, so that is where capture happens.
- Agents need to ask a question and get an answer: may this be delivered, and if not, why. That is a request and a response, not a stream.

The demo's "event feed" is the simulator posting to the same notification endpoint a hospital integration engine would use.

## Storage

SQLite in WAL mode by default, so the HTTP server and a stdio MCP process can share one file. With `REVOKE_DATABASE_URL` set the same schema lives in Postgres instead, which is what lets several server instances share one workspace. Transactions are serialised on both: `BEGIN IMMEDIATE` on SQLite, one advisory lock per transaction on Postgres. The test suite runs on either (`REVOKE_TEST_DATABASE_URL`). Main tables: `runs`, `run_captures`, `evidence_snapshots`, `source_heads`, `query_snapshots`, `artifacts`, `dependencies`, `source_events`, `notifications`, `impacts`, `reviews`, `deliveries`, `notices`, `validations`, `audit_events`, `mcp_calls`, `benchmark_runs`.

Every state change writes an audit event with a trace id. The console streams them over server-sent events.

## Demo agents

Three roles: discharge documentation, shift handover, hematology note. Each is a real MCP client over Streamable HTTP.

- **Fixed script.** Makes the calls a role needs and fills a template. Its output is labelled as not AI-generated.
- **Claude.** With `ANTHROPIC_API_KEY` set, `claude-opus-5-5` drives the same tools. This path has not been run live.

The shift handover script deliberately declares no dependencies, to show that capture does not rely on the agent.
