# Human+Tech fit

How REVOKE fits Human+Tech Week's "Human+AI Collaboration & Trust" area, in five points. Every claim here can be checked in the live demo or in the tests.

## 1. The need

Clinical AI drafts are written from a chart that keeps changing. A lab corrects a result, an allergy is recorded late, a report is amended. The draft built on the old record is still in a queue, or already in someone's inbox, and nothing links the two. The person who reads it later has no way to know.

## 2. A working tool

REVOKE is running at <https://revoke-liard.vercel.app> with a public MCP endpoint at `/mcp`. Any MCP client can connect and drive it, and [the agent guide](agent-guide.md) shows how. The control room shows the dependency graph turning stale as the chart changes. Everything runs on synthetic records.

## 3. People keep the decision

Agents can read, draft, validate and ask for release. They cannot approve. Approval is not an MCP tool, so no prompt or tool call can produce one. It happens only in the console, by a person in the reviewer role, for one exact revision. When evidence changes after approval, the approval no longer counts and the draft goes back to a person.

When a copy has already gone out, REVOKE tells the recipient and tracks the acknowledgement. When it may have been acted on, it escalates to a clinical safety review. It cannot undo a clinical action, and the console says so.

## 4. Trust that can be checked

Each release carries two receipts. An HMAC receipt lets the receiving system ask REVOKE whether a copy is still good to use. A public Ed25519 receipt in [Wellknown's task receipt format](https://wellknown.network/docs/receipts) lets anyone check, without trusting REVOKE, that this exact content was released by this gateway. The browser check recomputes the hash and verifies the signature against the published key at `/.well-known/revoke-receipt-keys.json`.

REVOKE is listed on [Wellknown](https://wellknown.network/agents/revoke) with verified ownership, so an agent looking for an evidence gate can find it, see that it is live, and see its tools.

## 5. Measured, with its costs

The benchmark compares REVOKE with a cached workflow and a re-fetch-before-delivery workflow on 20 scripted synthetic cases. It reports what REVOKE catches and what it costs: more requests to the clinical source, and drafts it flags that did not need flagging. Method: [benchmark-methodology.md](benchmark-methodology.md).

## What it is not

A prototype on synthetic data. It is not clinically validated, not a medical device and not connected to any hospital system. The next honest step would be an offline replay against de-identified history, with the approval of a hospital's AI governance and clinical safety teams.
