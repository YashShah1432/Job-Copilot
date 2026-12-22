"""Local FastAPI application."""

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from job_copilot import __version__
from job_copilot.core.health import HealthReport, run_health_checks


def create_app() -> FastAPI:
    app = FastAPI(title="JobCopilot", version=__version__)
    # Rejects other hostnames, so a website cannot reach this server by DNS rebinding.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/api/health")
    def health() -> HealthReport:
        return run_health_checks()

    return app
