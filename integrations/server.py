"""
Nango Connect UI backend for the Tax Assistant POC.

Endpoints:
    POST /api/nango/session-token  — create a Connect session token
    POST /api/nango/webhook        — handle auth webhooks, store connections
    GET  /api/nango/connections     — list active connections
    POST /api/nango/reconnect      — reconnect expired connections
    GET  /api/nango/connection/{id} — check connection health
    GET  /api/nango/integrations    — list available integrations
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx

from nango_integrations import INTEGRATIONS

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

app = FastAPI(title="TaxAI Nango Connect", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

NANGO_SECRET_KEY = os.environ.get("NANGO_SECRET_KEY", "")
NANGO_API_URL = os.environ.get("NANGO_HOST", "https://api.nango.dev")

# In-memory connection store (use a DB in production)
connections: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _nango_headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {NANGO_SECRET_KEY}",
        "Content-Type": "application/json",
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.post("/api/nango/session-token")
async def create_session_token(request: Request):
    """Generate a Nango Connect session token for the frontend."""
    body = await request.json()
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{NANGO_API_URL}/connect/sessions",
            headers=_nango_headers(),
            json={
                "tags": {
                    "end_user_id": body.get("user_id", "demo-user"),
                    "end_user_email": body.get("email", "demo@example.com"),
                },
                "allowed_integrations": body.get("integrations", []),
            },
        )
        if resp.status_code >= 400:
            return JSONResponse(
                status_code=resp.status_code,
                content={"error": resp.text},
            )
        return resp.json()


@app.post("/api/nango/webhook")
async def handle_webhook(request: Request):
    """Handle Nango auth webhooks — store connection IDs."""
    body = await request.json()

    if body.get("type") == "auth" and body.get("success"):
        conn_id = body["connectionId"]
        tags = body.get("tags", {})
        connections[conn_id] = {
            "connection_id": conn_id,
            "user_id": tags.get("end_user_id"),
            "provider": body.get("providerConfigKey", "unknown"),
            "created_at": body.get("createdAt", datetime.now(timezone.utc).isoformat()),
            "status": "connected",
        }

    return {"status": "ok"}


@app.get("/api/nango/connections")
async def list_connections():
    """List all active connections."""
    return {"connections": list(connections.values())}


@app.post("/api/nango/reconnect")
async def create_reconnect_session(request: Request):
    """Generate a reconnect session token for an expired connection."""
    body = await request.json()
    connection_id = body.get("connection_id")
    integration_id = body.get("integration_id")

    if not connection_id or not integration_id:
        return JSONResponse(
            status_code=400,
            content={"error": "connection_id and integration_id are required"},
        )

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{NANGO_API_URL}/connect/sessions/reconnect",
            headers=_nango_headers(),
            json={
                "connection_id": connection_id,
                "integration_id": integration_id,
            },
        )
        if resp.status_code >= 400:
            return JSONResponse(
                status_code=resp.status_code,
                content={"error": resp.text},
            )
        return resp.json()


@app.get("/api/nango/connection/{connection_id}")
async def get_connection(connection_id: str, integration_id: str = ""):
    """Check connection health via the Nango API."""
    params = {}
    if integration_id:
        params["provider_config_key"] = integration_id

    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{NANGO_API_URL}/connection/{connection_id}",
            params=params,
            headers=_nango_headers(),
        )
        if resp.status_code >= 400:
            return JSONResponse(
                status_code=resp.status_code,
                content={"error": resp.text},
            )
        return resp.json()


@app.get("/api/nango/integrations")
async def list_integrations():
    """Return the registered integration catalogue for the frontend."""
    return {
        "integrations": [
            {
                "integration_id": iid,
                "provider": integ.provider,
                "auth_type": integ.auth_type.value,
                "description": integ.description,
            }
            for iid, integ in INTEGRATIONS.items()
        ]
    }
