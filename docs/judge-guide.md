# Judge guide

Ten minutes, no credentials. Synthetic data only.

## Start

Hosted: <https://revoke-liard.vercel.app>, nothing to install. It is one shared workspace, so use the reset button if someone else has been there.

Locally:

```powershell
.\scripts\run-demo.ps1
```

On macOS or Linux: `./scripts/run-demo.sh`. Open <http://127.0.0.1:8000>.

## Walk the scenario

The control room opens on the chart of one fictional patient. Chart records are on the left; AI drafts appear on the right as agents register them. The dock at the bottom shows the next step and one button.

| Step | Button | Look for |
|---|---|---|
| 1 | Run agents | Three drafts appear with lines back to the records each one read. The shift handover also has a line from the discharge draft it was built on |
| 2 | Correct the result | Potassium gains a second row, 6.8 struck through and 4.1 current. Discharge and handover turn stale. Hematology stays current. The top right shows how many milliseconds the flag took |
| 3 | Request delivery | A refusal with its reasons. "1 refused at the gate" |
| 4 | Regenerate | Revision 2 appears. Revision 1 is kept as superseded |
| 5 | Open review | The review packet: draft text, what it rests on, what changed. Switch to Reviewer at the top right, then Approve |
| 6 | Request delivery | Released with a signed receipt, to a synthetic outbox |
| 7 | Record allergy | The allergy search now returns two records. The delivered draft turns stale and a notice appears in the review queue |

Click any card to open its detail on the right. Click a record row to see the field-level difference between versions.

## Things worth trying

- **Approve a stale draft.** After step 2, open the stale draft in the review queue as Reviewer. Approve is disabled: approval cannot make stale evidence current.
- **Change the chart silently.** Chart menu, "Correct potassium silently". No notification is sent. Then choose "Run a polling sweep", or just request delivery: the gate re-reads the source and catches it.
- **Take the source down.** Chart menu, under "Break the source". Drafts become unverified and delivery is held until the source is back.
- **Report a copy as acted upon.** After step 6, open the delivered draft and choose "Report as acted upon", then run step 7. The notice becomes an escalation to clinical safety review.
- **Look at the calls.** The activity log button at the top right shows the audit log and every MCP call.
- **Check a receipt yourself.** After step 6, open the delivered draft. "Check signature" verifies the public receipt in your browser against the published key. "Ask Wellknown" shows what Wellknown's verifier says about it.
- **Bring your own agent.** Connect Claude Code or any MCP client to `https://revoke-liard.vercel.app/mcp` and try to get a draft released. [agent-guide.md](agent-guide.md) has a prompt.

## Run it without the console

With the gateway running:

```powershell
backend\.venv\Scripts\python scripts\mcp_scenario.py
```

This is an MCP client built on the official SDK. It runs nine steps and fifteen checks and prints the gateway's real answers. The chart change and the approval go over REST, as they would in a hospital, because neither is an agent's job.

## Run the tests and the benchmark

```powershell
.\scripts\test.ps1
```

```powershell
.\scripts\benchmark.ps1
```

The Benchmarks screen shows the most recent stored run and can start a new one.

## What is real and what is simulated

| | Status |
|---|---|
| MCP server, tools, calls | Real. The demo agents are MCP clients over Streamable HTTP |
| Dependency capture, invalidation, gate, receipts | Real, deterministic code. No model decides what is stale |
| Benchmark numbers | Measured on your machine when you run it |
| Clinical source | A simulator with fictional records |
| Draft text | Written by a fixed script unless an Anthropic key is set. Labelled as not AI-generated |
| Reviewer | A demo role switch, not sign-in |
| Delivery | A synthetic outbox. Nothing is written to any health record |
| Oracle Health sandbox | A real read-only check you can trigger on the Integrations screen. Three GET requests, zero writes |
| Sandcovery | Not connected. The screen says so |

## The claim to test

The hospital's agent host must enforce this gateway. MCP alone cannot prevent an agent from bypassing it. What REVOKE adds is a release that carries a signed receipt, and an endpoint a receiving system calls to check that receipt before accepting content and again before acting on it. Try `POST /api/gate/check-receipt` with a forged receipt, or with a real one after step 7.
