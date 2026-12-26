# REVOKE

A clinical AI evidence integrity and revocation gateway that tracks, revalidates and governs AI-generated outputs throughout their lifecycle.

An AI agent drafts a discharge note from the chart. An hour later the lab corrects the potassium result the note quotes. REVOKE knows which drafts rest on that result, marks them stale, refuses to deliver them, and if a copy already went out, tells the recipient.

> Prototype for the Aggent Stack 48 hackathon. Synthetic data only: every record is fictional and belongs to a fictional hospital. It is not a medical device, holds no certification and is not connected to any real hospital system.

## Live demo

<https://revoke-liard.vercel.app>

A hosted copy on Vercel with one shared Postgres database. Everyone with the link uses the same synthetic workspace, so you may see someone else's changes; the reset button in the top right starts it again. Details in [docs/deployment.md](docs/deployment.md).

- Public MCP endpoint: `https://revoke-liard.vercel.app/mcp`. Point your own agent at it with [the agent guide](docs/agent-guide.md)
- Listed on [Wellknown](https://wellknown.network/agents/revoke), ownership verified. Discovery files: `/.well-known/ard.json`, `/mcp/server.json`

## Run it in three minutes

No credentials or accounts are needed. You need Python 3.11 or newer and Node 20.19 or newer.

Windows (PowerShell):

```powershell
git clone https://github.com/bilal-feroz/Revoke.git; cd Revoke; .\scripts\run-demo.ps1
```

macOS or Linux:

```bash
git clone https://github.com/bilal-feroz/Revoke.git && cd Revoke && ./scripts/run-demo.sh
```

The first run creates `backend/.venv`, installs the pinned dependencies and builds the console. Then open <http://127.0.0.1:8000>.

## The scenario

The console walks through it with one button per step. The guide dock at the bottom of the control room always shows the next step.

| Step | What you do | What the gateway does |
|---|---|---|
| 1 | Run agents | Three agents read the chart over MCP and register drafts. The gateway attaches every record and search each run touched. Nobody sends a dependency list |
| 2 | Correct the result | The lab corrects potassium from 6.8 to 4.1. Two drafts turn stale. The hematology note, which never read potassium, stays current |
| 3 | Request delivery | The gate refuses the stale draft and says why |
| 4 | Regenerate | A new revision is written from the corrected record. The old one is kept and marked superseded |
| 5 | Open review | A person approves the new revision. Agents have no tool for this |
| 6 | Request delivery | Current and approved, so it is released with a signed receipt |
| 7 | Record allergy | A new allergy appears after delivery. No record the draft read was edited, but the allergy search it ran now returns two records, so the delivered copy is flagged and the recipient gets a notice |

The same scenario runs from a command-line MCP client and from the test suite:

```powershell
backend\.venv\Scripts\python scripts\mcp_scenario.py
```

```powershell
.\scripts\test.ps1
```

On macOS or Linux use `backend/.venv/bin/python scripts/mcp_scenario.py` and `./scripts/test.sh`. The walkthrough needs the gateway running. It prints each step with the gateway's real answer and exits non-zero if any step misbehaves.

## What it does

1. **Captures dependencies itself.** An agent starts a run and gets a server-issued `run_id`. Every read made with that id is recorded. When the agent registers a draft, the gateway attaches the whole read ledger. An agent cannot drop a dependency by forgetting to list it.
2. **Tracks searches, not only records.** A search is stored as a result set. If a matching record is later added or removed, drafts built on that search turn stale even though nothing they read was edited.
3. **Gates delivery.** Content leaves only through `revoke_request_delivery`, which re-reads every source and requires evidence to be current and a person to have approved that exact revision. It fails closed when a source cannot be reached.
4. **Follows delivered copies.** Not delivered: blocked. Delivered: the recipient role gets a notice and acknowledgement is tracked. Reported as acted upon: escalated to clinical safety review. REVOKE cannot undo a clinical action; it makes sure the affected output is not forgotten.
5. **Measures itself.** A benchmark compares REVOKE with a cached workflow and a re-fetch-before-delivery workflow on 20 scripted cases, including what REVOKE costs.
6. **Uses MCP as the interface.** Ten tools over Streamable HTTP and stdio. The tracking, invalidation and gate live behind them in an ordinary service with a REST API and a database.

**The boundary.** The hospital's agent host must enforce this gateway. MCP alone cannot prevent an agent from bypassing it. REVOKE returns a signed receipt with every release, and a receiving system that demands a valid receipt, and checks it again before acting, cannot be handed stale work by an agent that skipped the gate. A sink that accepts content without a receipt is outside this control.

**Public receipts.** Each release also carries an Ed25519 receipt in [Wellknown's task receipt format](https://wellknown.network/docs/receipts). Anyone can check it without trusting REVOKE: hash the canonical body and verify the signature against the key at `/.well-known/revoke-receipt-keys.json`. The console does this in the browser and can also ask Wellknown.

## Connect an MCP client

The live demo, from Claude Code:

```bash
claude mcp add --transport http revoke https://revoke-liard.vercel.app/mcp
```

A prompt to try and what to expect: [docs/agent-guide.md](docs/agent-guide.md).

Streamable HTTP, with the gateway running locally:

```json
{
  "mcpServers": {
    "revoke": { "type": "http", "url": "http://127.0.0.1:8000/mcp" }
  }
}
```

stdio, launched by the client (use `backend/.venv/bin/python` on macOS or Linux):

```json
{
  "mcpServers": {
    "revoke": {
      "command": "C:/path/to/Revoke/backend/.venv/Scripts/python.exe",
      "args": ["-m", "app.mcp.stdio"],
      "cwd": "C:/path/to/Revoke/backend"
    }
  }
}
```

Both open the same SQLite database, so the console shows what your client does. Use workspace `ws_demo`, patient `SYN-104`, encounter `ENC-9001`. Tool contracts are in [docs/tool-contracts.md](docs/tool-contracts.md).

## Reproduce the refusal with curl

```bash
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST $BASE/api/session -H "Content-Type: application/json" -d "{}" | python -c "import sys,json;print(json.load(sys.stdin)['token'])")
H="X-Revoke-Session: $TOKEN"
curl -s -X POST $BASE/api/demo/reset -H "$H"
ART=$(curl -s -X POST $BASE/api/demo/run-agent -H "$H" -H "Content-Type: application/json" -d '{"role":"discharge_documentation","mode":"fixture"}' | python -c "import sys,json;print(json.load(sys.stdin)['artifact_id'])")
curl -s -X POST $BASE/api/demo/events/correct_potassium -H "$H" -H "Content-Type: application/json" -d '{"notify":true}'
curl -i -X POST $BASE/api/artifacts/$ART/deliver -H "$H" -H "Content-Type: application/json" -d '{}'
```

The last call returns `409` with `DELIVERY_DENIED` and reason codes `EVIDENCE_STALE`, `EVIDENCE_SUPERSEDED`, `REVIEW_NOT_APPROVED`.

## Benchmark

```powershell
.\scripts\benchmark.ps1
```

Twenty scripted cases on synthetic data, three workflows reading the same simulated hospital through the same counted adapter. Ground truth is written by hand for each case and never derived from REVOKE's output. Counts below are from a run on 2026-12-12; they are deterministic. Times are local processing on one laptop and vary between runs.

| | REVOKE | Re-fetch before delivery | Cached |
|---|---|---|---|
| Stale outputs detected | 17 of 17 | 12 of 17 | 0 of 17 |
| Stale deliveries prevented | 14 of 14 | 12 of 14 | 0 of 14 |
| Delivered copies followed up | 2 of 2 | 0 of 2 | 0 of 2 |
| Acted-upon copies escalated | 1 of 1 | 0 of 1 | 0 of 1 |
| Unverifiable deliveries held | 2 of 2 | 2 of 2 | 0 of 2 |
| Safe deliveries released | 15 of 16 | 15 of 16 | 16 of 16 |
| Unaffected outputs flagged (lower is better) | 1 of 14 | 1 of 14 | 0 of 14 |
| Requests to the clinical source | 425 | 172 | 88 |

What the numbers say, including the unflattering parts:

- Re-fetching before delivery misses what the agent did not declare, what it inherited from another agent's draft, and anything that changes after delivery. Those are the five outputs it misses.
- REVOKE makes 337 more requests to the clinical source than the cached workflow, about 4.8 times as many. Most of that is re-reading at approval and at the gate.
- REVOKE flags one output that the ground truth calls unaffected, and holds one safe delivery because of it: a note that searched every lab result but used only one. Result-set tracking cannot tell which members a draft used.
- Changes were flagged a median 16 ms after the notification arrived and a gate check took a median 25 ms, measured in-process with no network. Against a real EHR, latency scales with the request counts above.

Method and case list: [docs/benchmark-methodology.md](docs/benchmark-methodology.md). This is not a clinical outcome claim.

## What works and what is incomplete

Works, and is covered by 111 automated tests:

- The full scenario from the console, from a command-line MCP client and from tests
- Automatic dependency capture, query result-set tracking, transitive invalidation through other drafts
- The delivery gate, signed receipts, receipt re-checks, notices, acknowledgement and escalation
- Public Ed25519 receipts in Wellknown's task receipt format, checked independently in tests and in the browser
- A verified Wellknown listing, an ARD catalog and an MCP server card
- Change detection by notification, by polling sweep and at the gate; duplicate and late notifications
- The benchmark suite and its three workflows
- A read-only connectivity check against Oracle Health's public open FHIR sandbox: three GET requests, zero writes

Incomplete or not exercised:

- **Claude-driven agents were never run live.** The code path exists and uses `claude-opus-5-5`, but no API key was available, so every demo run uses a fixed script that makes the same MCP calls. Its drafts are labelled as not AI-generated wherever they appear.
- **Wellknown cannot verify REVOKE's receipts yet.** No public key is attached to REVOKE's Wellknown record, so Wellknown's check answers that it has no key on record. The console shows that answer as given. The browser check verifies against the key this site publishes.
- **Sandcovery is not connected.** The remote benchmark runner is written but has never run against the live service. Without a key the console says "Sandcovery not connected" and shows the server's message.
- **The clinical source is a simulator.** The Oracle check proves the adapter can read and project real FHIR responses; the workspace itself never uses them.
- **Sign-in is simulated.** The reviewer is a demo role switch, not an identity.
- **The hosted demo is one shared workspace.** Everyone with the link sees and changes the same synthetic records, and anyone can reset them. It has no sign-in.

More in [docs/limitations.md](docs/limitations.md).

## Configuration

Everything is optional. Copy `.env.example` to `.env` to change it. Keys stay on the server and are never sent to the browser.

| Variable | Effect |
|---|---|
| `ANTHROPIC_API_KEY` | Lets agents be driven by Claude instead of the fixed script |
| `REVOKE_MCP_TOKEN` | Requires `Authorization: Bearer <token>` on `/mcp` |
| `REVOKE_DEMO_TOKEN` | Requires a token to open a console session |
| `REVOKE_RECEIPT_SECRET` | HMAC key for delivery receipts and console sessions. Random per process when unset |
| `REVOKE_SIGNING_KEY` | Ed25519 seed (32 bytes, base64url) for public receipts. Derived from `REVOKE_RECEIPT_SECRET` when unset |
| `REVOKE_WELLKNOWN_VERIFY` | The Wellknown ownership token served at `/.well-known/wellknown-verify.txt`. `off` serves nothing |
| `REVOKE_DATABASE_URL` | A Postgres URL. Replaces the SQLite file, so several server instances can share one store |
| `SANDCOVERY_API_KEY` | Enables the remote benchmark runner |

## Layout

```
backend/app/domain      evidence capture, change handling, validation gate, delivery, reviews
backend/app/mcp         the ten MCP tools (HTTP and stdio)
backend/app/api         REST API for the console and for hospital-side callers
backend/app/adapters    synthetic hospital, Oracle sandbox check
backend/app/agents      demo agents: fixed script or Claude
backend/app/benchmarks  suite, the two reference workflows, runners
backend/tests           111 tests
fixtures                synthetic chart, source events, benchmark cases
frontend                the console (React, React Flow, Tailwind)
scripts                 run-demo, test, benchmark, mcp_scenario
docs                    architecture, tool contracts, threat model, judge guide, benchmark method, limitations, deployment
server.py, vercel.json  entry point and build settings for the hosted demo
```

Documentation: [judge guide](docs/judge-guide.md) · [agent guide](docs/agent-guide.md) · [Human+Tech fit](docs/human-tech-fit.md) · [architecture](docs/architecture.md) · [tool contracts](docs/tool-contracts.md) · [threat model](docs/threat-model.md) · [benchmark method](docs/benchmark-methodology.md) · [limitations](docs/limitations.md) · [hosted demo](docs/deployment.md)

## Licence and notices

MIT. See [LICENSE](LICENSE).

"Northgate Teaching Hospital" and every patient, record and clinician in this repository are fictional. Oracle Health is named only because its public developer sandbox is used for a read-only connectivity check; there is no partnership or endorsement.
