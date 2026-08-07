"""FastAPI application entry point.

F0 scope: app factory and health check. The WhatsApp webhook endpoints
(verify + receive) are added in F0 increment 3.
"""

from fastapi import FastAPI

from app.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="labo-agent", docs_url=None if settings.environment == "production" else "/docs")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "environment": settings.environment}

    return app


app = create_app()
