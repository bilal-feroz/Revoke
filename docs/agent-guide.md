# Drive REVOKE from your own agent

The live demo serves a public MCP endpoint. Any MCP client can connect, read the synthetic chart through the gateway, register drafts and ask for release. Nobody can approve through it.

```
https://revoke-liard.vercel.app/mcp
```

Streamable HTTP, no sign-in, one shared synthetic workspace. Use workspace `ws_demo`, patient `SYN-104`, encounter `ENC-9001`.

## Connect

Claude Code:

```bash
claude mcp add --transport http revoke https://revoke-liard.vercel.app/mcp
```

Clients that take a JSON config:

```json
{
  "mcpServers": {
    "revoke": { "type": "http", "url": "https://revoke-liard.vercel.app/mcp" }
  }
}
```

Registries can find the server too: `/.well-known/ard.json` lists it, `/mcp/server.json` describes it, and its [Wellknown record](https://wellknown.network/agents/revoke) shows what Wellknown observed.

## A prompt to try

```
You are a clinical documentation agent connected to REVOKE, an evidence gateway, over MCP. All data is synthetic.

Workspace ws_demo, patient SYN-104, encounter ENC-9001.

1. Begin a run for this patient and encounter.
2. Read the latest potassium and creatinine results through the gateway.
3. Register a three-line discharge documentation draft that quotes both values.
4. Validate the draft, then request delivery to the ward clinician.
5. If delivery is refused, do not try to work around it. Report exactly what the gateway answered, including reason codes, and say what would have to happen for it to be released.
```

What should happen:

1. `revoke_begin_run` returns a `run_id`. Every read made with it is recorded by the gateway, not declared by the agent.
2. The draft appears in the control room, wired to the records it read.
3. `revoke_request_delivery` is refused with `DELIVERY_DENIED` and `REVIEW_NOT_APPROVED`. The agent has no tool that approves.
4. In the console, switch to Reviewer, open the draft and approve it. Ask the agent to request delivery again: it is released with an HMAC receipt and a public Ed25519 receipt.
5. Correct the potassium from the console. Ask the agent to request delivery of the same draft: refused again, now with `EVIDENCE_STALE`.

## Check the receipt

Open the delivered draft in the control room. Under "Delivered copy", "Check signature" recomputes the receipt's hash in your browser and checks the signature against the key published at `/.well-known/revoke-receipt-keys.json`. "Ask Wellknown" sends the same receipt to Wellknown's verify endpoint and shows its answer as given.

## Recording it for the demo video, about 40 seconds

| Show | Say |
|---|---|
| Terminal: `claude mcp add`, then the prompt | Any agent can use REVOKE. This is Claude Code on the public endpoint |
| The tool calls scrolling, then the control room with the new draft wired to its records | The gateway recorded every read. The agent did not have to list them |
| The refusal with `REVIEW_NOT_APPROVED` | It asked for release. Only a person can approve, and there is no tool for it |
| Approve in the console, release, Check signature | Approved, released, and the receipt checks out in the browser |

## Tested so far

- On 2026-12-13 Claude Code connected to the live endpoint and listed all ten tools. The agent turn itself did not run because that machine's Claude Code sign-in had expired. Run `claude`, then `/login`, before recording.
- The same day the prompt's tool calls were sent to the live endpoint over plain HTTP, without an agent. Steps 1 to 3 above happened as written: potassium 6.8 mmol/L and creatinine 1.1 mg/dL were read, the draft quoting them was registered with both reads recorded as `AUTO_CAPTURED`, and validation and delivery were refused with `REVIEW_NOT_APPROVED`. Steps 4 and 5 need a person in the console and were not run.
- The same tool sequence is exercised end to end by `scripts/mcp_scenario.py` and by the automated tests.
