"""In-app notifications.

``notify`` is the one way to tell people something happened. It is called after the main change has been saved
and **never raises**: a notification problem must not undo or fail leave, documents or any other operation.
"""

import logging
from collections.abc import Iterable
from datetime import datetime, timezone

from fastapi import HTTPException
from pymongo.database import Database
from pymongo.errors import PyMongoError

from app.models import EMPLOYEES, NOTIFICATIONS, USERS, new_id
from app.schemas.notifications import NotificationPage, NotificationRead
from app.services.notification_hub import hub

logger = logging.getLogger(__name__)

HR_ROLES = ("admin", "hr_manager", "recruiter")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read(item: dict) -> NotificationRead:
    return NotificationRead(
        id=item["_id"], type=item["type"], title=item["title"], body=item.get("body"), link=item.get("link"),
        created_at=item["created_at"], read_at=item.get("read_at"),
    )


def notify(
    db: Database, user_ids: Iterable[str | None], type: str, title: str, body: str | None = None, link: str | None = None,
) -> int:
    """Store one notification per user and push it to their open connections. Returns how many were stored."""
    try:
        recipients = sorted({user_id for user_id in user_ids if user_id})
        if not recipients:
            return 0
        now = _now()
        documents = [
            {"_id": new_id(), "user_id": user_id, "type": type, "title": title[:200], "body": (body or None) and body[:1000],
             "link": link, "created_at": now, "read_at": None}
            for user_id in recipients
        ]
        db[NOTIFICATIONS].insert_many(documents)
        for document in documents:
            hub.publish(document["user_id"], {"type": "notification", "notification": _read(document).model_dump(mode="json")})
        return len(documents)
    except Exception:  # noqa: BLE001 - deliberately broad: notifying must never break the caller
        logger.exception("Could not create %s notification", type)
        return 0


def hr_user_ids(db: Database, roles: Iterable[str] = HR_ROLES) -> list[str]:
    try:
        return [u["_id"] for u in db[USERS].find({"role": {"$in": list(roles)}, "disabled": {"$ne": True}}, {"_id": 1})]
    except PyMongoError:
        logger.exception("Could not look up HR users for a notification")
        return []


def user_id_for_employee(db: Database, employee_id: str | None) -> str | None:
    if not employee_id:
        return None
    try:
        employee = db[EMPLOYEES].find_one({"_id": employee_id}, {"user_id": 1})
    except PyMongoError:
        logger.exception("Could not look up an employee's account for a notification")
        return None
    return (employee or {}).get("user_id")


def list_for_user(db: Database, user: dict, page: int, page_size: int, unread_only: bool = False) -> NotificationPage:
    query: dict = {"user_id": user["_id"]}
    if unread_only:
        query["read_at"] = None
    items = list(db[NOTIFICATIONS].find(query).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size))
    return NotificationPage(
        items=[_read(item) for item in items],
        total=db[NOTIFICATIONS].count_documents(query),
        unread=unread_count(db, user),
        page=page,
        page_size=page_size,
    )


def unread_count(db: Database, user: dict) -> int:
    return db[NOTIFICATIONS].count_documents({"user_id": user["_id"], "read_at": None})


def mark_read(db: Database, user: dict, notification_id: str) -> NotificationRead:
    item = db[NOTIFICATIONS].find_one({"_id": notification_id, "user_id": user["_id"]})
    if item is None:  # someone else's notification looks the same as a missing one
        raise HTTPException(status_code=404, detail="Notification not found.")
    if item.get("read_at") is None:
        item["read_at"] = _now()
        db[NOTIFICATIONS].update_one({"_id": notification_id, "read_at": None}, {"$set": {"read_at": item["read_at"]}})
    return _read(item)


def mark_all_read(db: Database, user: dict) -> int:
    return db[NOTIFICATIONS].update_many({"user_id": user["_id"], "read_at": None}, {"$set": {"read_at": _now()}}).modified_count
