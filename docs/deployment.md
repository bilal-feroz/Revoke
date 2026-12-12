# Hosted demo

The console and the gateway are published as one serverless function on Vercel:

<https://revoke-liard.vercel.app>

It serves the same code as a local run, with synthetic data only. Pushing to `main` on GitHub redeploys it.

## One shared workspace

Vercel runs as many copies of the function as traffic needs and picks one for each request. All of them use one Postgres database (Neon, free plan, attached through the Vercel marketplace), so they all see the same workspace.

Measured on 12 December 2026 against the production deployment:

- The command-line walkthrough (`scripts/mcp_scenario.py --base https://revoke-liard.vercel.app`) passed all 15 checks.
- A browser sent 30 parallel requests for each of the runtime report, the workspace state and the event feed. 14 different instances answered, and all 30 state answers were identical.
- The seven guided steps in the console all behaved as documented, from running the agents to the notice for the delivered copy.

Two things follow from sharing one workspace:

- Everyone with the link works in the same workspace. Two people clicking at the same time see each other's changes, and either can reset it. The console's top bar says so.
- Every transaction takes one database lock, so concurrent clicks queue rather than interleave. That is the right trade for a demo; a real deployment would lock per patient or per record.

Before the database was attached, each instance kept its own SQLite file and the same browser test reached six instances with different workspaces. Without `DATABASE_URL` the app still falls back to that, and the console says "Another server instance answered" when it notices.

## What differs from a local run

`server.py` sets `REVOKE_HOSTED=1`, which changes four things:

| Area | Local | Hosted |
|---|---|---|
| Storage | `backend/var/revoke.sqlite` | One Postgres database (`DATABASE_URL`). Without it, SQLite in each instance's temporary directory |
| MCP endpoint | Streamable HTTP with sessions | Streamable HTTP, every request stands alone and answers in JSON |
| Demo agents | Call `/mcp` over HTTP | Call the MCP server in-process, because a function has no local port to call. Runs are labelled `in-process` |
| Console updates | One open event stream | Polls `/api/events` every two seconds while the tab is visible |

Console sessions are signed tokens, locally and hosted, so any instance holding the same `REVOKE_RECEIPT_SECRET` accepts them. Rate limits are counted per instance.

## Configuration on the host

| Variable | State |
|---|---|
| `REVOKE_RECEIPT_SECRET` | Set, as a secret. Signs delivery receipts and console sessions |
| `DATABASE_URL` | Set by the Neon integration, with the other `PG*`, `POSTGRES_*` and `NEON_*` variables it adds. Only `DATABASE_URL` is read. The integration also adds `AWS_*` and `NEON_AI_GATEWAY_*` variables, which this app does not use |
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
