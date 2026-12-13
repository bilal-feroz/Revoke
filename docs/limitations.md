# Limitations

What this prototype does not do, has not shown, or has not been tested against.

## Not run or not connected

| Item | State |
|---|---|
| Claude-driven agents | Implemented against `claude-opus-5-5`. Never run live: no API key was available. Every demo and benchmark draft comes from a fixed script and is labelled as not AI-generated |
| Sandcovery remote benchmark | Implemented. Never executed against the live service. Without a key the console shows "Sandcovery not connected" and the server's message |
| Public deployment | A hosted demo on Vercel with one shared Postgres database. Everyone with the link shares one synthetic workspace and anyone can reset it. See [deployment.md](deployment.md) |

## Simulated

| Item | What stands in for it |
|---|---|
| The clinical source | An in-process simulator with fictional records. FHIR-shaped, not FHIR-conformant |
| The hospital event feed | The simulator posting to the same notification endpoint an integration engine would use |
| Reviewer identity | A role switch in the console. No sign-in |
| Delivery | A synthetic outbox and a local export. Nothing is written to any health record |
| The receiving system | The console's "Report as acted upon" button and the `check-receipt` endpoint |

The Oracle Health check is real but narrow: three GET requests to the public open sandbox to show the adapter can read and project real FHIR R4 responses. Its results are never mixed into the workspace, and nothing is ever written there.

## By design

- **REVOKE cannot stop an agent from bypassing it.** The hospital's agent host must enforce this gateway. MCP alone cannot prevent an agent from bypassing it. The signed receipt only helps if the receiving system checks it.
- **REVOKE cannot undo a clinical action.** When a copy that was already acted upon turns out to be stale, the gateway escalates. What happens next is a clinical process.
- **It only knows what went through it.** A draft built from data the agent got some other way has no dependencies to check.
- **It judges freshness, not correctness.** A draft can be current and wrong. Human review is still required, and the gateway does not assess clinical content.
- **Three resource types.** Observation, DiagnosticReport and AllergyIntolerance, with a short allowlist of search parameters.

## Known weaknesses

- **Over-flagging on broad searches.** A draft that searched a wide result set and used one member is marked stale when any member changes. The benchmark shows one such case.
- **Request volume.** About 4.8 times the reads of a cached workflow in the benchmark. No conditional reads or freshness window have been tried.
- **Change detection is only as good as its inputs.** Without notifications or a sweep, a change is caught at the gate, which is late for a copy that was already delivered.
- **Single node.** One process and one SQLite file. Sessions and rate limits are in memory.
- **Receipts do not survive a restart** unless `REVOKE_RECEIPT_SECRET` is set. The public receipt key is derived from the same secret.
- **Wellknown cannot verify REVOKE's receipts yet.** No public key is attached to REVOKE's Wellknown record, so its verify endpoint answers "no key on record". Attaching one needs a signed-in Wellknown account.
- **A public receipt proves a release, not that the copy is still safe.** Revocation is only visible through `check-receipt`.
- **The audit log is an ordinary table**, not tamper-evident.
- **The benchmark is small and self-authored.** Twenty cases written alongside the gateway.

## Not claimed

- No clinical validation, and no evidence of an effect on patient outcomes
- No regulatory status, certification or compliance
- No hospital deployment, pilot or partnership
- No market size or return-on-investment figures
