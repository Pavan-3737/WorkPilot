# WorkPilot

A local first version for turning repair requests into quotation and booking proposals. All catalogue prices and appointment slots are simulated. WorkPilot does not create bookings.

## Run locally

Requires Python 3.11 or newer and no third-party packages for the local demo.

```powershell
python -m app.main
```

Open <http://127.0.0.1:8000>. The JSON endpoint is `POST /api/repair-requests`.

Example request:

```json
{
  "service": "washing_machine",
  "issue": "The washer is not draining",
  "location": "12 Example Street",
  "preferred_time": "2026-12-15T10:00"
}
```

The API returns a structured proposal. `booking_created` is always `false`.

## Tests

```powershell
python -m unittest discover -s tests -v
```

## Integrations

The local workflow is deterministic and offline. `app/agents/fetch_agent.py` is the optional Fetch.ai uAgents entry point; it is not started by the local web demo and requires the optional `uagents` package plus a locally configured `FETCH_AGENT_SEED`. No agent registration, credits, model calls, or other external requests are made by the default app. `app/adapters/nebius.py` defines the small extraction adapter boundary; the local demo uses explicit structured fields and does not call Nebius.

The catalogue and availability JSON files contain simulated demo data. Connect real business systems only after separately implementing and approving those integrations.
