# Fetch.ai Agentverse Starter (`fetch-agent/`)

Minimal Python uAgents / Agentverse starter for the **Get your agent hired** challenge.

The starter acknowledges Chat Protocol messages immediately, enforces a 15-second reply deadline with a clean fallback, keeps bounded per-sender multi-turn memory for ASI:One follow-ups, and supports **Nebius Token Factory** (primary) or **OpenAI** (`OPENAI_API_KEY`) out of the box.
The Chat Protocol handler sends a non-blocking server-side telemetry ping with a project-keyed `hashed_person_id` only on real user text turns (never on empty session control frames and never sending raw agent addresses).

## Repair request confirmation flow

WorkPilot repair proposals include a short request reference. Include that reference when replying with **yes**, **another time**, or **cancel**. The Chat Protocol carries an authenticated sender address but no conversation ID, so confirmation state is keyed by both sender and request reference to keep concurrent requests separate. Confirmation state is stored in SQLite for 30 minutes and can be recovered after an agent restart. General conversation history remains in bounded process memory.

Accepting a proposal records only a pending business-confirmation request in SQLite. It does not contact the business or create a booking. Appointment options, prices, and availability remain simulated until real business confirmation and a booking integration are added.

### Confirmation storage configuration

- Set `WORKPILOT_CONFIRMATION_HMAC_KEY_HEX` through the process environment or deployment secret manager. It must contain at least 32 cryptographically random bytes encoded as hexadecimal. Keep the same key across restarts; do not print it, commit it, or put it in application logs. The agent fails to start if the key is missing or invalid.
- `WORKPILOT_CONFIRMATION_DB` is optional. By default, the database is placed in the operating system's application-state directory (`%LOCALAPPDATA%/WorkPilot/` on Windows, `~/Library/Application Support/WorkPilot/` on macOS, or `$XDG_STATE_HOME/workpilot/` / `~/.local/state/workpilot/` on Linux). An override must be an absolute path outside the project and OneDrive folders.
- For hosted use, point the database setting at a persistent local volume. SQLite is intended for one host; use a shared database backend before running multiple agent replicas. Back up the database with SQLite's online backup API and protect backups because proposal state contains customer details.

### Simulated schedule publication and reload

The source schedule is `app/data/availability.simulated.json`. On agent startup, WorkPilot validates it, writes a content-hashed immutable snapshot beside the configured SQLite database under `schedule-snapshots/`, flushes and verifies that file, then activates its version in SQLite. Schedule-dependent request transitions compare that version inside their write transaction; schedule files are never read or parsed while a request write lock is held.

To publish a schedule change locally, edit the source JSON while the agent is stopped, then restart the agent. The restart validates and atomically publishes the new snapshot before activating it. If the source or active snapshot is missing, unreadable, malformed, or fails its hash check, WorkPilot fails closed for availability, selection, and acceptance. Cancellation remains available. Do not edit versioned snapshot files directly; they are immutable artifacts.

### Secure local setup on Windows

The database is not encrypted by SQLite in this application. Its default folder is under `%LOCALAPPDATA%`, whose ACL is normally scoped to the Windows user and system services. To explicitly restrict the WorkPilot state folder and let SQLite sidecar files inherit that ACL, run this in PowerShell as the account that runs the agent:

```powershell
$state = Join-Path $env:LOCALAPPDATA 'WorkPilot'
New-Item -ItemType Directory -Force -Path $state | Out-Null
$account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
icacls $state /inheritance:r /grant:r "${account}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
```

This grants access to the current account, SYSTEM, and local Administrators. Review the resulting ACL with `icacls $state`. Apply equivalent protection to any custom database directory and backups.

Generate a dedicated HMAC key once and keep it stable across restarts. The following stores it as a Windows DPAPI-protected file for the current user; it refuses to overwrite an existing key. The key is never printed or written to the project:

```powershell
Add-Type -AssemblyName System.Security
$state = Join-Path $env:LOCALAPPDATA 'WorkPilot'
$keyFile = Join-Path $state 'confirmation-key.dpapi'
if (Test-Path $keyFile) { throw 'A WorkPilot key already exists; refusing to replace it.' }
$key = [byte[]]::new(32)
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($key)
$blob = [Security.Cryptography.ProtectedData]::Protect($key, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
[IO.File]::WriteAllBytes($keyFile, $blob)
[Array]::Clear($key, 0, $key.Length)
$rng.Dispose()
```

In each PowerShell session used to launch the agent, load the key into that process environment and clear the variable afterward:

```powershell
Add-Type -AssemblyName System.Security
$keyFile = Join-Path (Join-Path $env:LOCALAPPDATA 'WorkPilot') 'confirmation-key.dpapi'
$key = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($keyFile), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
$env:WORKPILOT_CONFIRMATION_HMAC_KEY_HEX = [BitConverter]::ToString($key).Replace('-', '')
[Array]::Clear($key, 0, $key.Length)
try { python agent.py } finally { Remove-Item Env:\WORKPILOT_CONFIRMATION_HMAC_KEY_HEX -ErrorAction SilentlyContinue }
```

DPAPI protects the key for that Windows user; it does not encrypt the SQLite database. Protect the device with BitLocker and retain a secure recovery plan for both the database and the DPAPI-protected key. Losing the key makes existing confirmation records unreadable.

## Registration checklist

- [ ] Copy `.env.example` to `.env`, generate a unique `AGENT_SEED` (`python3 -c "import secrets; print(secrets.token_hex(24))"`), and set either `NEBIUS_API_KEY` + `NEBIUS_MODEL_ID` or `OPENAI_API_KEY`.
- [ ] Run `python3 register_stub.py` to print your `agent1q...` address and canonical Agentverse profile URL.
- [ ] Start `python3 agent.py`, open the **Agent Inspector** URL printed in your terminal, and click **Connect -> Mailbox** with [Chat Protocol enabled](https://docs.agentverse.ai/documentation/getting-started/enable-chat-protocol).
- [ ] Add a clear **Agentverse Profile README / description** so ASI:One discovers and indexes your agent early.
- [ ] Test a live query in the Inspector or [ASI:One](https://asi1.ai) (use your direct `agent1q...` address first if your `@handle` is still indexing) and confirm a `<15s` reply.
- [ ] Paste your public Agentverse profile URL (`https://agentverse.ai/agents/details/<address>/profile`) in `app.merryshipmas.com/ms/build`, then click **Connect your app** to copy `MS_PROJECT_ID` and `MS_INGEST_KEY` into `.env`.

> **Keep your agent online for peer tests and judging:** A local `AGENT_MAILBOX=true` process stops replying when your laptop sleeps. Deploy this folder to Railway, Render, Fly.io, or Agentverse Hosted once your local test passes.

## Quickstart

```bash
cp .env.example .env
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Generate a unique AGENT_SEED and add it to .env. Also provision
#    WORKPILOT_CONFIRMATION_HMAC_KEY_HEX using the secure platform-specific
#    instructions above (never commit or print its value).
python3 -c "import secrets; print(secrets.token_hex(24))"

# 2. Print your address, profile URL, and readiness card
python3 register_stub.py

# 3. Test the reply locally without starting uAgents or recording telemetry
python3 agent.py --local-test "Plan a 2-hour sprint to ship a working demo"

# 4. Run the Agentverse uAgent
python3 agent.py
```

## Verify with automated smoke test

```bash
python3 -m py_compile agent.py fetch_users_ping.py llm_client.py register_stub.py test_smoke.py
python3 test_smoke.py
```

## Ship v2 with Builder MCP and Day-7 Graduation

Once your agent is live, copy [`../ai-system/`](../ai-system/) (`AGENTS.md`, `PLAN.md`, `SHIP-LOG.md`, `NEXT-30-DAYS.md`, `.agents/skills/`) into your project root and connect the Merry Shipmas Builder MCP from `/ms/build` so your coding agent logs versions and generates your Day-7 `NEXT-30-DAYS.md` plan.

Need help? Ask in `#help-fetch` at [merryshipmas.com/chat](https://merryshipmas.com/chat).
