import os

# Settings are read at import time and JWT_SECRET_KEY is required, so give tests a fixed value first.
os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-that-is-long-enough-123")

from collections.abc import Generator
from contextlib import asynccontextmanager

import mongomock
import pytest
from fastapi.testclient import TestClient
from pymongo.database import Database

from app.core.config import settings
from app.core.database import get_database
from app.main import app
from app.models import USERS, create_indexes
from app.security import hash_password


@pytest.fixture(autouse=True)
def no_embedding_services(monkeypatch):
    """No test reaches the real embedding service or Pinecone, whatever keys the developer's .env holds."""
    from app.services import semantic_resolver

    monkeypatch.setattr(settings, "embedding_api_key", None)
    monkeypatch.setattr(settings, "pinecone_api_key", None)
    monkeypatch.setattr(settings, "pinecone_index_host", None)
    monkeypatch.setattr(settings, "embedding_provider", "auto")
    monkeypatch.setattr(semantic_resolver, "_unavailable_until", 0.0)
    semantic_resolver._vector_cache.clear()


@pytest.fixture
def client(tmp_path, monkeypatch) -> Generator[TestClient, None, None]:
    mongo_client = mongomock.MongoClient(tz_aware=True)
    test_db = mongo_client["hrms_test"]
    create_indexes(test_db)
    test_db[USERS].insert_many([
        {
            "_id": "admin-id",
            "email": "admin@example.com",
            "password_hash": hash_password("test-password-123"),
            "role": "admin",
        },
        {
            "_id": "recruiter-id",
            "email": "recruiter@example.com",
            "password_hash": hash_password("test-password-123"),
            "role": "recruiter",
        },
    ])
    monkeypatch.setattr(settings, "resume_storage_dir", tmp_path / "private")
    monkeypatch.setattr(settings, "document_storage_dir", tmp_path / "documents")
    monkeypatch.setattr(settings, "google_forms_integration_secret", "test-integration-secret")
    monkeypatch.setattr(settings, "embedding_api_key", None)
    monkeypatch.setattr(settings, "pinecone_api_key", None)
    monkeypatch.setattr(settings, "agent_api_key", None)
    for name in ("llm_provider", "llm_model", "llm_api_key", "llm_base_url", "hr_contact_email"):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "meeting_provider", "none")
    monkeypatch.setattr(settings, "agent_api_base_url", None)
    # Scripted fake LLMs answer the specialist's calls; routing tests turn the router call back on themselves.
    monkeypatch.setattr(settings, "agent_llm_routing", False)
    monkeypatch.setattr(settings, "smtp_host", None)
    monkeypatch.setattr(settings, "email_backend", "smtp")  # a developer's EMAIL_BACKEND=console must not leak in
    monkeypatch.setattr(settings, "google_calendar_service_account_file", None)
    # Shortlist runs go to a worker pool in the app; tests run them inline so results are there when the call returns.
    from app.services import shortlist_runs
    monkeypatch.setattr(shortlist_runs, "_submit", lambda db, run_id: shortlist_runs.execute(db, run_id))
    from app.services import pipeline_triggers
    monkeypatch.setattr(pipeline_triggers, "_submit", lambda db, task_id: pipeline_triggers.process(db, task_id))

    def override_get_database() -> Generator[Database, None, None]:
        yield test_db

    @asynccontextmanager
    async def test_lifespan(_app):
        yield

    app.dependency_overrides[get_database] = override_get_database
    monkeypatch.setattr(app.router, "lifespan_context", test_lifespan)
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    mongo_client.close()


@pytest.fixture
def admin_headers(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": "test-password-123"},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
