# Hosted demo

The console and the gateway are published as one serverless function on Vercel:

<https://revoke-liard.vercel.app>

It serves the same code as a local run, with synthetic data only. Pushing to `main` on GitHub redeploys it.

## Known limit: one workspace per server instance

The hosted demo has no shared database. Each server instance keeps its own SQLite file in its temporary directory, and Vercel decides which instance answers each request.

Measured on 12 December 2026 against the production deployment:

- The command-line walkthrough (`scripts/mcp_scenario.py --base https://revoke-liard.vercel.app`) passed all 15 checks, and 24 parallel requests were all answered by one instance.
- A browser then sent 30 parallel requests, and six different instances answered them.

So the hosted demo is fine for a first look and unreliable beyond that: a draft made on one instance is missing on the next, and an idle instance is thrown away with its workspace. The console says "Another server instance answered" when it notices. A local run does not have this problem.

The fix is built and tested, but not switched on: when the host provides a Postgres URL (`DATABASE_URL`), every instance uses that one database instead of its own file. No database is attached to this deployment yet.

## What differs from a local run

`server.py` sets `REVOKE_HOSTED=1`, which changes four things:

| Area | Local | Hosted |
|---|---|---|
| Storage | `backend/var/revoke.sqlite` | One Postgres database when `DATABASE_URL` is present. Otherwise SQLite in the instance's temporary directory |
| MCP endpoint | Streamable HTTP with sessions | Streamable HTTP, every request stands alone and answers in JSON |
| Demo agents | Call `/mcp` over HTTP | Call the MCP server in-process, because a function has no local port to call. Runs are labelled `in-process` |
| Console updates | One open event stream | Polls `/api/events` every two seconds while the tab is visible |

Console sessions are signed tokens, locally and hosted, so any instance holding the same `REVOKE_RECEIPT_SECRET` accepts them. Rate limits are counted per instance.

## Configuration on the host

| Variable | State |
|---|---|
| `REVOKE_RECEIPT_SECRET` | Set, as a secret. Signs delivery receipts and console sessions |
| `DATABASE_URL` | Not set yet. Added by the host's Postgres add-on once a database is attached |
| `ANTHROPIC_API_KEY` | Not set. Agents use the fixed script, as everywhere else |
| `SANDCOVERY_API_KEY` | Not set. The console says "Sandcovery not connected" |
| `REVOKE_DEMO_TOKEN`, `REVOKE_MCP_TOKEN` | Not set. Anyone with the link can use the console and the MCP endpoint |

The last row is a choice for a demo that holds nothing but fictional records. Set both before putting anything else behind this deployment.

## How it is packaged

- `server.py` is the entry point. It puts `backend/` on the import path and exposes the FastAPI app.
- `pyproject.toml` at the repository root lists the runtime dependencies for the host and names the entry point. Keep its versions in step with `backend/requirements.txt`.
- `vercel.json` builds the console (`frontend/dist`) and keeps tests, docs and scripts out of the function.
- The host runs Python 3.12. Local development has used 3.11.

To deploy by hand from a linked checkout:

```bash
vercel deploy --prod
```
