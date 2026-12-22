# WorkPilot

WorkPilot is a business operating platform for small businesses and local service providers. It helps businesses manage customers, services, service requests, appointments and day-to-day operations from one dashboard.

**Live application:** https://workpilot-v3.onrender.com
**GitHub:** https://github.com/Pavan-3737/WorkPilot

## What WorkPilot includes

### Business dashboard
- Business registration, login and account management.
- Business overview and analytics.
- Customer creation, viewing and editing.
- Customer email and phone details are required.
- Service catalogue management.
- Service request and appointment management.
- Team and business permission management.

### Customer portal
- Customer account access.
- Business and service information.
- Service request management.
- Appointment-related features.
- Customer account linking with an existing business customer record.

### Additional features
- AI help chat.
- Email verification and password-reset email support through Resend.
- Business and customer workflows backed by a PostgreSQL database.
- Responsive web pages for the business dashboard and customer portal.

## Technology

- Python 3.11+
- FastAPI
- PostgreSQL
- SQLAlchemy
- Alembic
- Pydantic Settings
- HTML, CSS and JavaScript
- Gemini-powered AI help chat
- Resend for email delivery

## Project structure

```text
Work_Pilot/
+-- backend/
¦   +-- app/
¦   ¦   +-- api/          # API routes
¦   ¦   +-- core/         # Configuration, security and permissions
¦   ¦   +-- db/           # Database connection
¦   ¦   +-- models/       # Database models
¦   ¦   +-- schemas/      # Request and response schemas
¦   ¦   +-- services/     # Application services
¦   ¦   +-- web/          # Landing page, dashboard and customer portal
¦   +-- migrations/       # Database migrations
¦   +-- tests/            # Backend tests
+-- fetch-agent/          # Fetch.ai agent integration
+-- tests/                # Local workflow tests
+-- app/                  # Earlier local workflow implementation
+-- alembic.ini
+-- requirements.txt
+-- README.md
```

## Run WorkPilot locally

### Requirements

- Python 3.11 or newer
- PostgreSQL
- Git

### 1. Clone the repository

```powershell
git clone https://github.com/Pavan-3737/WorkPilot.git
cd WorkPilot
```

### 2. Create and activate a virtual environment

```powershell
py -3.11 -m venv .venv-v3
.\.venv-v3\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file in the project root.

The backend uses these database settings:

```env
DB_HOST=localhost
DB_PORT=5432
DB_NAME=workpilot_v3
DB_USER=postgres
DB_PASSWORD=your_database_password

JWT_SECRET_KEY=your_long_random_secret

APP_BASE_URL=http://localhost:8000

RESEND_API_KEY=
EMAIL_FROM=
EMAIL_VERIFICATION_EXPIRE_MINUTES=30
```

Use your own PostgreSQL credentials and a securely generated JWT secret. Never commit `.env` or share secret values.

### 5. Run database migrations

Make sure PostgreSQL is running and the configured database exists.

```powershell
python -m alembic upgrade head
```

### 6. Start the application

```powershell
python -m uvicorn backend.app.main:app --reload
```

Open these addresses:

| Page | URL |
|---|---|
| Landing page | http://127.0.0.1:8000/ |
| Business dashboard | http://127.0.0.1:8000/dashboard |
| Customer portal | http://127.0.0.1:8000/customer |
| API documentation | http://127.0.0.1:8000/docs |
| Health check | http://127.0.0.1:8000/health |

The health endpoint checks the database connection.

## Email configuration

WorkPilot supports email delivery through Resend.

Configure:

- `RESEND_API_KEY`
- `EMAIL_FROM`
- `APP_BASE_URL`

Email verification and password-reset links use the configured application URL. Email delivery also depends on the sender identity and permissions configured in Resend.

## Fetch.ai integration

The optional Fetch.ai agent is maintained separately in `fetch-agent/`.

It supports WorkPilot repair-request conversations, proposal follow-ups and a protected confirmation workflow. It has its own dependencies and environment configuration.

See [`fetch-agent/README.md`](fetch-agent/README.md) for setup and security instructions.

## Run backend tests

Install the project dependencies, including pytest and httpx if they are not already installed.

```powershell
python -m pytest backend/tests -v
```

Run the local workflow tests separately:

```powershell
python -m unittest discover -s tests -v
```

## Deployment

The public application is deployed on Render:

https://workpilot-v3.onrender.com

A deployment requires the backend environment variables, a reachable PostgreSQL database and the appropriate database migrations.

Do not commit database passwords, JWT secrets, API keys or other deployment credentials.

## Important notes

- The live application and local development environment need their own correctly configured database and environment variables.
- Email delivery requires valid Resend configuration.
- AI functionality requires its configured provider credentials.
- The Fetch.ai agent is an optional separate process; starting the web application does not automatically start the agent.
- Do not treat simulated or proposed appointment availability as a confirmed real-world booking unless the relevant business integration has completed confirmation.

---

WorkPilot — helping local businesses manage their work in one place.
