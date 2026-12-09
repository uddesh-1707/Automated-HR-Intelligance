"""In-app notifications for the signed-in user, plus a WebSocket that pushes new ones as they arrive."""

import asyncio
import json
import time

import jwt
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status
from fastapi.concurrency import run_in_threadpool

from app.api.deps import CurrentUser
from app.core.config import settings
from app.core.database import MongoDatabase
from app.models import USERS
from app.schemas.notifications import MarkedRead, NotificationPage, NotificationRead, UnreadCount
from app.security import decode_access_token, session_is_current
from app.services import notifications as service
from app.services.notification_hub import hub

router = APIRouter()

AUTH_TIMEOUT_SECONDS = 10
RECHECK_SECONDS = 300  # a user disabled mid-session is disconnected within this time


# Static routes first, then /{id}.
@router.get("", response_model=NotificationPage)
def list_notifications(
    db: MongoDatabase,
    user: CurrentUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    unread_only: bool = False,
) -> NotificationPage:
    return service.list_for_user(db, user, page, page_size, unread_only)


@router.get("/unread-count", response_model=UnreadCount)
def unread_count(db: MongoDatabase, user: CurrentUser) -> UnreadCount:
    return UnreadCount(unread=service.unread_count(db, user))


@router.post("/read-all", response_model=MarkedRead)
def mark_all_read(db: MongoDatabase, user: CurrentUser) -> MarkedRead:
    return MarkedRead(updated=service.mark_all_read(db, user))


@router.post("/{notification_id}/read", response_model=NotificationRead)
def mark_read(notification_id: str, db: MongoDatabase, user: CurrentUser) -> NotificationRead:
    return service.mark_read(db, user, notification_id)


@router.websocket("/stream")
async def notification_stream(websocket: WebSocket, db: MongoDatabase) -> None:
    """Push new notifications to the signed-in user.

    The access token is sent as the first message ({"type": "auth", "token": "..."}), not in the URL, so it never
    ends up in proxy or access logs. The connection closes when the token expires; the client reconnects with a
    fresh one.
    """
    # CORS doesn't apply to WebSockets: refuse pages from other sites (browsers always send Origin).
    origin = websocket.headers.get("origin")
    if origin is not None and origin.rstrip("/") != settings.frontend_origin.rstrip("/"):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()
    try:
        first = await asyncio.wait_for(websocket.receive_text(), timeout=AUTH_TIMEOUT_SECONDS)
        token = json.loads(first).get("token") if first else None
        payload = decode_access_token(token) if isinstance(token, str) else None
        user_id = payload.get("sub") if payload else None
        user = await run_in_threadpool(db[USERS].find_one, {"_id": user_id}, {"disabled": 1, "session_version": 1}) if user_id else None
    except (asyncio.TimeoutError, ValueError, AttributeError, jwt.InvalidTokenError):
        user = None
    except WebSocketDisconnect:
        return
    if user is None or user.get("disabled") or not session_is_current(payload, user):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    queue = hub.register(user["_id"])
    expires_in = max(0.0, float(payload.get("exp", time.time())) - time.time())
    receiver = asyncio.create_task(websocket.receive_text())  # completes when the client disconnects
    try:
        await websocket.send_json({"type": "ready"})
        deadline = time.monotonic() + expires_in
        next_check = time.monotonic() + RECHECK_SECONDS
        while True:
            now = time.monotonic()
            if now >= deadline:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Session expired")
                break
            if now >= next_check:
                current = await run_in_threadpool(db[USERS].find_one, {"_id": user["_id"]}, {"disabled": 1, "session_version": 1})
                if current is None or current.get("disabled"):
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Account deactivated")
                    break
                if not session_is_current(payload, current):
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Password changed")
                    break
                next_check = now + RECHECK_SECONDS
            getter = asyncio.create_task(queue.get())
            wait_for = min(deadline, next_check) - now
            done, _ = await asyncio.wait({getter, receiver}, timeout=wait_for, return_when=asyncio.FIRST_COMPLETED)
            if getter in done:
                await websocket.send_json(getter.result())
                continue
            getter.cancel()
            if receiver in done:
                if receiver.exception() is not None:  # disconnected
                    break
                receiver = asyncio.create_task(websocket.receive_text())  # ignore anything the client sends
    except WebSocketDisconnect:
        pass
    finally:
        receiver.cancel()
        hub.unregister(user["_id"], queue)
