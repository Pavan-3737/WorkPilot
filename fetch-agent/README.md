# WorkPilot Fetch.ai Agent

This folder contains the Fetch.ai uAgents integration for WorkPilot.

The agent provides a conversational interface for WorkPilot service and repair requests. It can process a request, present a proposal and handle follow-up messages through the Fetch.ai Chat Protocol.

## What it does

- Runs as a Fetch.ai uAgent.
- Supports Agentverse mailbox communication.
- Handles Chat Protocol messages.
- Acknowledges incoming messages promptly.
- Uses bounded per-sender conversation memory for follow-ups.
- Supports Gemini and Nebius model providers.
- Uses a short response deadline with a fallback when an upstream model is slow.
- Connects to the WorkPilot repair-request workflow.
- Supports request references for proposal follow-ups.
- Stores confirmation state in SQLite.

The agent is separate from the main WorkPilot FastAPI application and must be started separately.

## Project files

```text
fetch-agent/
├── agent.py
├── workpilot_bridge.py
├── confirmation_flow.py
├── confirmation_store.py
├── llm_client.py
├── fetch_users_ping.py
├── register_stub.py
├── requirements.txt
├── .env.example
├── test_smoke.py
├── test_confirmation_store.py
├── test_gemini.py
└── test_workpilot_integration.py
```

## Requirements

- Python 3.11+
- A Fetch.ai agent seed
- Agentverse account for hosted mailbox connectivity
- Credentials for the selected AI provider
- A secure confirmation HMAC key

## Local setup on Windows

Open PowerShell in the WorkPilot project folder.

### 1. Create a separate environment

```powershell
cd fetch-agent
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install agent dependencies

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Create the environment file

```powershell
Copy-Item .env.example .env
```

Edit `.env` and configure the values required for your setup.

## Environment variables

### Agent settings

| Variable | Purpose |
|---|---|
| `AGENT_NAME` | Agent name |
| `AGENT_SEED` | Unique secret used to derive the agent identity |
| `AGENT_PORT` | Local agent port |
| `AGENT_MAILBOX` | Enables mailbox communication |
| `NEXT_PUBLIC_FETCH_HANDLE` | Optional claimed Fetch handle |
| `AGENT_SLA_SECONDS` | Agent response deadline |
| `LLM_TIMEOUT_SECONDS` | Upstream model timeout |

### AI provider settings

Choose the provider you intend to use.

**Gemini**

```env
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL_ID=your_gemini_model
```

**Nebius**

```env
NEBIUS_API_KEY=your_nebius_api_key
NEBIUS_BASE_URL=https://api.tokenfactory.nebius.com/v1
NEBIUS_MODEL_ID=your_nebius_model
```

The Gemini provider is selected explicitly using `LLM_PROVIDER=gemini`. Configure the model ID for the provider you choose.

### Merry Shipmas telemetry

These settings are optional and are used for the project telemetry integration:

```env
MS_USERS_ENDPOINT=https://app.merryshipmas.com/api/v1/public/users
MS_PROJECT_ID=
MS_INGEST_KEY=
```

Use the project ID and ingest key supplied by the project platform. Never commit these values.

## Confirmation security

WorkPilot proposal confirmation uses a separate HMAC key.

The agent requires:

```env
WORKPILOT_CONFIRMATION_HMAC_KEY_HEX=
```

The key must contain at least 32 cryptographically random bytes encoded as hexadecimal.

Generate a key using Python:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Store it securely in your environment or deployment secret manager. Do not commit it, print it in logs or share it.

Keep the same key across restarts. Losing or changing the key can make existing confirmation records unreadable.

### Confirmation database

`WORKPILOT_CONFIRMATION_DB` is optional.

By default, the SQLite database is stored in the operating system's application-state directory:

- Windows: `%LOCALAPPDATA%/WorkPilot/`
- macOS: `~/Library/Application Support/WorkPilot/`
- Linux: `$XDG_STATE_HOME/workpilot/` or `~/.local/state/workpilot/`

A custom database path must be absolute and outside the project and OneDrive folders.

For hosted use, use persistent storage. SQLite is intended for a single host; use a shared database solution before running multiple agent replicas.

The database is not encrypted by SQLite in this application. Protect the database, its backups and the HMAC key.

## Repair proposal confirmation flow

A WorkPilot proposal includes a short request reference.

Use that reference when replying with:

- `yes`
- `another time`
- `cancel`

Confirmation state is associated with both the authenticated sender and the request reference. This keeps separate requests from being mixed up.

Confirmation state is stored in SQLite for 30 minutes and can survive an agent restart.

Accepting a proposal records a pending business-confirmation request. It does not contact the business or create a confirmed appointment. Prices, appointment options and availability must not be treated as real-time confirmed business data unless a real business integration has been implemented.

## Start locally

After configuring `.env` and the confirmation HMAC key:

```powershell
python register_stub.py
```

This prints the agent address and profile information.

Test a local response:

```powershell
python agent.py --local-test "Help me arrange a repair request"
```

Start the agent:

```powershell
python agent.py
```

Keep the terminal running while testing the agent.

## Agentverse and ASI:One setup

1. Generate and configure a unique `AGENT_SEED`.
2. Run `python register_stub.py` and note the agent address.
3. Start the agent using `python agent.py`.
4. Open the Agent Inspector URL shown in the terminal.
5. Connect the agent using the Agentverse mailbox.
6. Enable the Chat Protocol.
7. Add a clear description to the Agentverse profile.
8. Test a message through the Inspector or [ASI:One](https://asi1.ai).
9. Confirm that the agent responds within its configured deadline.

For Chat Protocol setup, see the [Agentverse documentation](https://docs.agentverse.ai/documentation/getting-started/enable-chat-protocol).

For the agent to remain available, it needs to run continuously. A local process will stop responding when the computer sleeps or shuts down. Use a suitable hosted environment with persistent storage for continuous operation.

## Simulated availability schedule

The source schedule is:

```text
app/data/availability.simulated.json
```

On startup, WorkPilot validates the schedule and publishes a content-hashed immutable snapshot alongside the configured SQLite database.

To publish a schedule change locally:

1. Stop the agent.
2. Edit the source schedule JSON.
3. Restart the agent.

Do not edit generated snapshot files directly.

If the source schedule or active snapshot is missing, malformed or fails validation, availability-dependent actions fail closed. Cancellation remains available.

## Windows database folder permissions

The default database folder is under `%LOCALAPPDATA%`.

To restrict access to the current Windows account, SYSTEM and local Administrators, run PowerShell as the account that runs the agent:

```powershell
$state = Join-Path $env:LOCALAPPDATA 'WorkPilot'
New-Item -ItemType Directory -Force -Path $state | Out-Null
$account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
icacls $state /inheritance:r /grant:r "${account}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
icacls $state
```

This does not encrypt the SQLite database. Protect the device and backups separately.

## Tests

Run the agent smoke tests:

```powershell
python -m py_compile agent.py fetch_users_ping.py llm_client.py register_stub.py test_smoke.py
python test_smoke.py
```

Run confirmation storage tests:

```powershell
python -m unittest test_confirmation_store.py -v
```

Run WorkPilot integration tests:

```powershell
python -m unittest test_workpilot_integration.py -v
```

Run all relevant test files:

```powershell
python -m unittest discover -s . -p "test_*.py" -v
```

## Security checklist

- Keep `.env` out of Git.
- Use a unique agent seed.
- Keep the HMAC key secret and stable.
- Use persistent storage for hosted confirmation records.
- Protect SQLite databases and backups.
- Do not log raw agent addresses or secret values.
- Do not describe a pending confirmation as a completed booking.
- Keep provider API keys in environment variables or a secret manager.

## Related links

- [WorkPilot application](https://workpilot-v3.onrender.com)
- [WorkPilot GitHub repository](https://github.com/Pavan-3737/WorkPilot)
- [Agentverse](https://agentverse.ai/)
- [ASI:One](https://asi1.ai)
- [Merry Shipmas](https://merryshipmas.com/chat)
