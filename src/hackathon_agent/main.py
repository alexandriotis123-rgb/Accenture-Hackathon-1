"""FastAPI application entry point.

Run locally:   uv run uvicorn hackathon_agent.main:app --reload
Run in Docker: docker compose up --build
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from hackathon_agent.api import router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s :: %(message)s",
)

app = FastAPI(
    title="AI-Powered IT Incident Resolution Agent",
    description=(
        "A stateful LangGraph agent that triages, investigates, diagnoses, "
        "remediates and verifies IT incidents against simulated enterprise systems."
    ),
    version="1.0.0",
)

app.include_router(router)


@app.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    return {
        "service": "AI-Powered IT Incident Resolution Agent",
        "docs": "/docs",
        "health": "/health",
    }
