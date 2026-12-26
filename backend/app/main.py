from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import text

from backend.app.core.config import get_settings
from backend.app.db.session import engine
from backend.app.api.auth import router as auth_router
from backend.app.api.customer_session import router as customer_session_router
from backend.app.api.businesses import router as businesses_router
from backend.app.api.team import router as team_router
from backend.app.api.services import router as services_router
from backend.app.api.products import router as products_router
from backend.app.api.customers import router as customers_router
from backend.app.api.service_requests import customer_router as customer_service_requests_router, router as service_requests_router
from backend.app.api.analytics import router as analytics_router
from backend.app.api.help_chat import router as help_chat_router
from backend.app.api.fetch_agent import router as fetch_agent_router
from backend.app.api.quotation_scheduler import router as quotation_scheduler_router


settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="WorkPilot business operating platform API",
)

app.include_router(auth_router)
app.include_router(customer_session_router)
app.include_router(businesses_router)
app.include_router(team_router)
app.include_router(services_router)
app.include_router(products_router)
app.include_router(customers_router)
app.include_router(service_requests_router)
app.include_router(customer_service_requests_router)
app.include_router(analytics_router)
app.include_router(help_chat_router)
app.include_router(fetch_agent_router)
app.include_router(quotation_scheduler_router)


@app.get("/", response_class=FileResponse, include_in_schema=False)
def root():
    return FileResponse(
        Path(__file__).parent / "web" / "landing.html",
        media_type="text/html",
    )


@app.get("/health")
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return {
            "status": "healthy",
            "application": settings.app_name,
            "database": "connected",
        }

    except Exception:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "unhealthy",
                "database": "disconnected",
            },
        )

from backend.app.api.appointments import (
    business_router as business_appointments_router,
    request_appointment_router,
    customer_router as customer_appointments_router,
)

app.include_router(business_appointments_router)
app.include_router(request_appointment_router)
app.include_router(customer_appointments_router)
from pathlib import Path
from fastapi.responses import FileResponse



@app.get("/customer", response_class=FileResponse, include_in_schema=False)
def customer_portal():
    return FileResponse("backend/app/web/customer.html")

@app.get("/dashboard", response_class=FileResponse, include_in_schema=False)
def business_dashboard():
    dashboard_file = Path(__file__).parent / "web" / "dashboard.html"
    return FileResponse(dashboard_file, media_type="text/html")


@app.get("/help-chat.js", include_in_schema=False)
def help_chat_javascript():
    return FileResponse(
        Path(__file__).parent / "web" / "help-chat.js",
        media_type="application/javascript",
    )

