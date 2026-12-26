"""FastAPI dependencies for authentication and shared services."""

from typing import Any, Dict, Optional

from fastapi import Cookie, Depends, Header, HTTPException, Request, status

from app.db import Database
from app.fsm import CallCoordinator
from app.gate_hub import GateConnectionHub
from app.push import UnifiedPushDispatcher
from app.security import verify_admin_jwt
from app.webrtc import LiveKitService

ADMIN_COOKIE_NAME = "central_admin_session"


def get_db(request: Request) -> Database:
    """FastAPI dependency returning the shared async SQLite database instance."""
    return request.app.state.db


def get_coordinator(request: Request) -> CallCoordinator:
    """FastAPI dependency returning the per-gate call FSM coordinator."""
    return request.app.state.coordinator


def get_gate_hub(request: Request) -> GateConnectionHub:
    """FastAPI dependency returning the gate WebSocket connection hub."""
    return request.app.state.gate_hub


def get_push(request: Request) -> UnifiedPushDispatcher:
    """FastAPI dependency returning the UnifiedPush notification dispatcher."""
    return request.app.state.push


def get_livekit(request: Request) -> LiveKitService:
    """FastAPI dependency returning the LiveKit JWT & webhook service."""
    return request.app.state.livekit


async def require_device(
    authorization: Optional[str] = Header(default=None),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Authenticates an Android device using `Authorization: Bearer <device_token>`."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token",
        )
    raw_token = authorization[7:].strip()
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Empty Bearer token",
        )
    device = await db.authenticate_device(raw_token)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or disabled device token",
        )
    return device


async def require_admin(
    admin_cookie: Optional[str] = Cookie(default=None, alias=ADMIN_COOKIE_NAME),
    authorization: Optional[str] = Header(default=None),
    db: Database = Depends(get_db),
) -> bool:
    """Authenticates Admin Panel requests via HttpOnly session cookie or Bearer JWT."""
    jwt_secret = await db.get_setting("admin_jwt_secret")
    token = admin_cookie
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not verify_admin_jwt(token, jwt_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required",
        )
    return True


async def verify_gate_header(
    gate_id: str,
    x_gate_secret: Optional[str] = Header(default=None),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Authenticates internal LAN requests from `gate_client` via `X-Gate-Secret`."""
    if not x_gate_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Gate-Secret header",
        )
    gate = await db.verify_gate_secret(gate_id, x_gate_secret.strip())
    if not gate:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid gate secret or disabled gate",
        )
    return gate
