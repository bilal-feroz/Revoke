# Threat model

Scope: the prototype as it runs on one machine with synthetic data. This lists what it defends against, how, and what it leaves open. It is not a security assessment and makes no compliance claim.

## What is being protected

- The link between an AI output and the exact evidence it rests on
- The rule that stale, unverified or unapproved output does not leave through the gateway
- The rule that only a person approves
- Server-side keys

## Trust boundaries

| Party | Trusted for | Not trusted for |
|---|---|---|
| Agent | Making tool calls | Declaring its own dependencies, choosing its scope, approving, deciding what is current |
| Clinical source | Being the record of truth when read directly | Notification payloads |
| Record content and draft text | Nothing. They are data | Instructions |
| Reviewer | Approving or rejecting a specific revision | Making stale evidence current |
| Receiving system | Checking receipts, if it is built to | Anything, if it accepts content without a receipt |

## Threats and controls

### An agent omits a dependency

By mistake or on purpose, the agent reads a record and does not declare it.

Control: dependencies come from the run's read ledger, written by the gateway at read time. The agent's own list is only cross-checked. Leaving something out needs an explicit exclusion with a reason, which is logged.

Covered by the benchmark case `undeclared-dependency`.

### An agent widens its scope

The agent asks for another patient's record, or a search across patients.

Control: patient and encounter are fixed when the run begins and are never taken from read or search arguments. Each fetched record's subject is checked against the run. A mismatch is refused with `SCOPE_MISMATCH`. Search parameters are limited to an allowlist per resource type. An artifact cannot depend on evidence from another scope (`CROSS_SCOPE_DEPENDENCY`).

### An agent invents a handle

Control: evidence, query and artifact ids are issued by the server and looked up per workspace. Unknown ids are refused with `INVALID_EVIDENCE` or `ARTIFACT_NOT_FOUND`.

### An agent approves its own work

Control: approval is not an MCP tool. It is a REST action that requires a console session holding the reviewer role. The role is part of the signed session token, so it cannot be added to an operator token by editing it. Registering an artifact never approves it, and a replacement revision always needs a new review.

Open: the reviewer role in this prototype is a button, not an identity.

### Approval is used to launder stale work

A reviewer approves a draft whose evidence has changed.

Control: approval of an artifact that is not current is refused with `STALE_EVIDENCE_CANNOT_BE_APPROVED`. A source change after approval removes the approval.

### An agent bypasses the gate

The agent sends its draft straight to a downstream system.

Control, partial: MCP cannot prevent this, and REVOKE does not claim to. The release carries an HMAC-SHA256 receipt over the delivery id, artifact id, content hash and timestamp. A receiving system that requires a valid receipt, and calls `check-receipt` before accepting and again before acting, will not accept content that skipped the gate or that has since been revoked. Signatures are compared in constant time.

Open: a sink that does not check receipts is outside the control. The agent host has to enforce routing.

### Someone forges or edits a public receipt

A third party presents a receipt claiming REVOKE released content it did not, or edits a real receipt's body.

Control: public receipts are Ed25519 signatures over the SHA-256 of the canonical body. Changing any field changes the hash and the signature fails, in the browser, at `POST /api/receipts/verify` and at Wellknown. The key is derived from `REVOKE_RECEIPT_SECRET` (or set with `REVOKE_SIGNING_KEY`) and never leaves the server; only the public half is published.

Open: a public receipt proves a release happened. It does not prove the copy is still safe to use, because revocation happens later. A receiving system must still call `check-receipt`. Wellknown cannot verify these receipts until a public key is attached to REVOKE's record there.

### Prompt injection through record content

A report conclusion or another agent's draft contains text addressed to the model.

Control: staleness, scope, gating and approval are decided by deterministic code, so injected text cannot change what is stale or what is released. The agent instructions state that tool results are data. The agent has no tool that approves, fetches a URL, runs a command or writes to the source, so a hijacked agent can at worst register a bad draft, which still needs human review.

Open: a reviewer can still be misled by a draft that reads well. The review packet shows the evidence next to the text to make that harder.

### Forged, duplicated or replayed change notifications

Control: a notification's payload is never trusted. It names a record, and the gateway re-fetches it from the source. A forged notification costs one read and changes nothing. Duplicates are recognised by id, and one review is opened per artifact however many events hit it.

Covered by the benchmark case `duplicate-and-late-notifications`.

### A missed notification

The source changes and no event arrives.

Control: the polling sweep re-reads every tracked record and search, and the gate re-reads everything an artifact depends on before any release.

Covered by `silent-change-polling` and `silent-change-gate-only`.

### The source is unavailable or returns the wrong patient

Control: fail closed. The artifact becomes `UNVERIFIED` and delivery is held. Nothing is served from a cached copy.

Covered by `outage-then-recovery` and `wrong-subject`.

### Server-side request forgery and arbitrary execution

Control: there is no tool or endpoint that takes a URL or a command. The Oracle sandbox check calls one hard-coded service root with GET only. The Sandcovery runner executes three fixed commands and nothing else. The Oracle check and benchmark runs share a limit of six a minute.

### Secrets

Control: keys are read from the environment on the server and are never returned by the API or sent to the browser. `.env` is ignored by git and `.env.example` holds placeholders only. Logged tool payloads are truncated. Error responses carry a code and a message, not a stack trace.

### Unauthenticated access

Control, optional: `REVOKE_MCP_TOKEN` requires a bearer token on `/mcp`. `REVOKE_DEMO_TOKEN` requires a token to open a console session. Browser origins are limited by `REVOKE_ALLOWED_ORIGINS`. The gateway binds to `127.0.0.1` by default.

Open: with no tokens set, anything that can reach the port can call it. That is the default, because the judge path needs no credentials. Set both tokens before exposing it.

## Not addressed

- Real authentication, authorisation and per-user audit identity
- Transport security. Run it behind TLS if it leaves the machine
- Multi-tenant isolation beyond a workspace id
- Tamper evidence for the audit log. It is an ordinary table
- Receipt key management. With `REVOKE_RECEIPT_SECRET` unset the key is random per process, so receipts stop verifying after a restart. There is no key rotation; a new key invalidates every public receipt signed with the old one
- Durable rate limiting and sessions. Both are in memory
- Availability. One process, one SQLite file
- Handling of real patient data. None has been used, and the prototype has had no privacy or regulatory review
