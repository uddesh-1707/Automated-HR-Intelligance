"""Matching without waiting: one embedding per text (cache), resumes embedded once, evidence ranked in memory,
chat lookups with a short time limit, and shortlists ranked in the background with a notification."""

from datetime import timedelta

import mongomock
import pytest

from app.core.config import settings
from app.models import EMBEDDING_CACHE, NOTIFICATIONS, SHORTLIST_RUNS, USERS
from app.services import embedding_cache, semantic_resolver, shortlist_runs, shortlisting
from app.services.agent_tools import run_shortlist
from app.services.semantic_matching import calculate_ats_result
from tests.test_interview_automation import JOB, database, post_resume


@pytest.fixture(autouse=True)
def openai_provider(monkeypatch):
    """Independent of the developer's .env: OpenAI is the provider unless a test says otherwise."""
    monkeypatch.setattr(settings, "embedding_provider", "openai")
    monkeypatch.setattr(settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(settings, "pinecone_api_key", None)


class CountingEmbedder:
    """Returns a vector per text (similar texts share words) and records every text it was asked for."""

    WORDS = ["javascript", "machine", "learning", "rest", "api", "docker", "langchain", "automation", "workflows",
             "models", "language", "built", "scheduler", "python"]

    def __init__(self, fail: bool = False):
        self.texts: list[str] = []
        self.calls: list[dict] = []
        self.fail = fail

    def embed(self, texts, **options):
        self.calls.append(options)
        if self.fail:
            raise TimeoutError("embedding service too slow")
        self.texts.extend(texts)
        return [[float(word in text.lower()) for word in self.WORDS] + [0.05] for text in texts]


# ------------------------------------------------------------------ step 3: the embedding cache


def test_cache_embeds_each_text_once_and_is_keyed_by_model(monkeypatch):
    db = mongomock.MongoClient().db
    client = CountingEmbedder()
    first = embedding_cache.cached(db, client)
    vectors = first.embed(["Python", "Docker", "Python"])
    assert client.texts == ["Python", "Docker"]  # a repeated text in one call is sent once
    assert first.sent == 2 and first.hits == 0  # nothing was cached yet

    again = embedding_cache.cached(db, client)  # a later request, another applicant
    loaded = again.embed(["Docker", "Python"])  # stored as float32
    assert loaded[0] == pytest.approx(vectors[1]) and loaded[1] == pytest.approx(vectors[0])
    assert client.texts == ["Python", "Docker"] and again.hits == 2 and again.sent == 0
    assert embedding_cache.cached(db, again) is again and embedding_cache.cached(db, None) is None

    monkeypatch.setattr(settings, "embedding_model", "another-model")
    embedding_cache.cached(db, client).embed(["Python"])
    assert client.texts == ["Python", "Docker", "Python"]  # never a vector from another model
    assert db[EMBEDDING_CACHE].count_documents({}) == 3


def test_cache_passes_time_limits_and_a_broken_cache_still_embeds():
    client = CountingEmbedder()
    embedding_cache.cached(mongomock.MongoClient().db, client, timeout=2.5, max_retries=0).embed(["Python"])
    assert client.calls == [{"timeout": 2.5, "max_retries": 0}]

    class BrokenCollection:
        def find(self, *args, **kwargs):
            raise RuntimeError("database down")

        def insert_many(self, *args, **kwargs):
            raise RuntimeError("database down")

    broken = {EMBEDDING_CACHE: BrokenCollection()}
    assert embedding_cache.CachedEmbedder(broken, client).embed(["Docker"]) == [client.embed(["Docker"])[0]]


# ------------------------------------------------------------------ step 2: each resume embedded once


def test_assessment_embeds_the_resume_once_and_criteria_once_per_job():
    db = mongomock.MongoClient().db
    client = CountingEmbedder()
    text = "SKILLS\nTally\nPROJECTS\nBuilt automation workflows with language models\nEXPERIENCE\nWrote a scheduler"
    chunks = shortlisting.matching_chunks(text, None)
    for _ in range(2):  # the same applicant assessed twice (re-screening)
        result = shortlisting.assess_candidate(JOB, {"experience_years": None}, text,
                                               embedder=embedding_cache.cached(db, client), chunks=chunks)
    assert result["semantic_used"]
    for chunk in chunks:
        assert client.texts.count(chunk["text"]) == 1
    for requirement in JOB["required_skills"]:
        assert client.texts.count(requirement) <= 1


def test_match_score_ranks_evidence_in_memory_and_scores_without_pinecone():
    job = {"_id": "job-1", "title": "Automation", "required_skills": ["LangChain"], "responsibilities": [],
           "description": "Build automation workflows"}
    parsed = {"candidate_id": "c1", "candidate_name": "Asha Rao", "skills": ["langchain"], "experience_years": 1}
    text = "Asha Rao\nasha@example.com\nPROJECTS\nBuilt LangChain automation workflows"

    without = calculate_ats_result(job=job, parsed=parsed, resume_text=text, embeddings=CountingEmbedder(),
                                   vectors=None, application_id="a1")
    assert without["vector_index_status"] == "not_configured"
    assert "LangChain" in without["matching_evidence"][0]["excerpt"]

    class FailingIndex:
        def upsert(self, vectors):
            raise ConnectionError("pinecone unreachable")

        def query(self, *args, **kwargs):
            raise AssertionError("no per-criterion queries")

    failed = calculate_ats_result(job=job, parsed=parsed, resume_text=text, embeddings=CountingEmbedder(),
                                  vectors=FailingIndex(), application_id="a1")
    assert failed["vector_index_status"] == "failed"
    assert failed["ats_score"] == without["ats_score"] and failed["matching_status"] == "completed"


# ------------------------------------------------------------------ step 1: chat lookups never wait long


@pytest.fixture
def resolver(monkeypatch):
    client = CountingEmbedder()
    monkeypatch.setattr(settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(semantic_resolver, "embedding_client", lambda: client)
    monkeypatch.setattr(semantic_resolver, "_unavailable_until", 0.0)
    semantic_resolver._vector_cache.clear()
    yield client
    semantic_resolver._vector_cache.clear()


def test_chat_lookup_uses_a_short_limit_and_reuses_vectors(resolver):
    scores = semantic_resolver.semantic_scores("technical round", ["Technical", "HR"])
    assert scores is not None and len(scores) == 2
    limit = {"timeout": settings.embedding_chat_timeout_seconds, "max_retries": 0}
    assert resolver.calls == [{**limit, "input_type": "query"}, {**limit, "input_type": "passage"}]
    semantic_resolver.semantic_scores("technical round", ["Technical", "HR"])
    assert len(resolver.calls) == 2  # the question and options were embedded already


def test_resolver_cut_offs_follow_the_embedding_model(monkeypatch):
    assert semantic_resolver.thresholds("round") == (0.40, 0.04)
    monkeypatch.setattr(settings, "embedding_provider", "pinecone")
    monkeypatch.setattr(settings, "pinecone_api_key", "pc-key")
    assert semantic_resolver.thresholds("round") == (0.18, 0.065)
    assert semantic_resolver.thresholds("job") == (0.20, 0.065)


def test_chat_lookup_backs_off_after_a_failure(resolver, monkeypatch):
    resolver.fail = True
    assert semantic_resolver.semantic_scores("technical round", ["Technical"]) is None
    assert semantic_resolver.semantic_scores("hr round", ["HR"]) is None
    assert len(resolver.calls) == 1  # the second message did not wait on the service again
    monkeypatch.setattr(semantic_resolver, "_unavailable_until", 0.0)
    resolver.fail = False
    assert semantic_resolver.semantic_scores("hr round", ["HR"]) is not None


# ------------------------------------------------------------------ step 4: shortlists in the background


def _job_with_applicants(client, admin_headers, count=2):
    created = client.post("/api/v1/recruitment/jobs", headers=admin_headers, json=JOB)
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    client.post(f"/api/v1/recruitment/jobs/{job_id}/publish", headers=admin_headers)
    for n in range(count):
        post_resume(client, JOB["title"], f"person{n}@example.com", f"Person {n}",
                    "SKILLS\nJavaScript, Machine Learning, REST API\nPROJECTS\nBuilt automation workflows")
    return job_id


def test_shortlist_run_finishes_and_notifies(client, admin_headers):
    job_id = _job_with_applicants(client, admin_headers)
    response = client.post(f"/api/v1/recruitment/jobs/{job_id}/shortlist", headers=admin_headers, json={"limit": 1})
    assert response.status_code == 202, response.text
    run = client.get(f"/api/v1/recruitment/shortlist-runs/{response.json()['id']}", headers=admin_headers).json()
    assert run["status"] == "done" and run["summary"]["top"][0]["rank"] == 1
    db = database(client)
    assert db[SHORTLIST_RUNS].find_one({"_id": run["id"]}).get("active") is None  # the next run may start
    note = db[NOTIFICATIONS].find_one({"type": "shortlist_ready"})
    assert note and JOB["title"] in note["title"] and note["link"] == "/recruitment"
    assert client.get("/api/v1/recruitment/shortlist-runs/missing", headers=admin_headers).status_code == 404


def test_one_run_per_job_and_a_job_without_applicants(client, admin_headers, monkeypatch):
    job_id = _job_with_applicants(client, admin_headers)
    monkeypatch.setattr(shortlist_runs, "_submit", lambda db, run_id: None)  # the worker hasn't picked it up yet
    first = client.post(f"/api/v1/recruitment/jobs/{job_id}/shortlist", headers=admin_headers, json={}).json()
    assert first["status"] == "queued"
    second = client.post(f"/api/v1/recruitment/jobs/{job_id}/shortlist", headers=admin_headers, json={}).json()
    assert second["id"] == first["id"] and second["already_running"] is True

    empty = client.post("/api/v1/recruitment/jobs", headers=admin_headers, json={**JOB, "title": "Empty Job"}).json()
    refused = client.post(f"/api/v1/recruitment/jobs/{empty['id']}/shortlist", headers=admin_headers, json={})
    assert refused.status_code == 409


def test_a_run_for_a_disabled_account_fails_and_says_why(client, admin_headers, monkeypatch):
    job_id = _job_with_applicants(client, admin_headers, count=1)
    monkeypatch.setattr(shortlist_runs, "_submit", lambda db, run_id: None)
    run = client.post(f"/api/v1/recruitment/jobs/{job_id}/shortlist", headers=admin_headers, json={}).json()
    db = database(client)
    db[USERS].update_many({}, {"$set": {"disabled": True}})
    shortlist_runs.execute(db, run["id"])
    stored = db[SHORTLIST_RUNS].find_one({"_id": run["id"]})
    assert stored["status"] == "failed" and "no longer has access" in stored["error"] and "active" not in stored
    assert db[NOTIFICATIONS].find_one({"type": "shortlist_failed"})
    shortlist_runs.execute(db, run["id"])  # running it again does nothing
    assert db[SHORTLIST_RUNS].find_one({"_id": run["id"]})["status"] == "failed"


def test_recovery_restarts_queued_runs_and_fails_stuck_ones(client, admin_headers, monkeypatch):
    job_id = _job_with_applicants(client, admin_headers, count=1)
    submitted = []
    monkeypatch.setattr(shortlist_runs, "_submit", lambda db, run_id: submitted.append(run_id))
    run = client.post(f"/api/v1/recruitment/jobs/{job_id}/shortlist", headers=admin_headers, json={}).json()
    db = database(client)
    created = db[SHORTLIST_RUNS].find_one({"_id": run["id"]})["created_at"]

    assert shortlist_runs.recover(db, now=created + timedelta(minutes=1)) == {"restarted": 0, "stuck_failed": 0}
    assert shortlist_runs.recover(db, now=created + timedelta(minutes=3))["restarted"] == 1
    assert submitted == [run["id"], run["id"]]

    db[SHORTLIST_RUNS].update_one({"_id": run["id"]}, {"$set": {"status": "running", "started_at": created}})
    assert shortlist_runs.recover(db, now=created + timedelta(minutes=31))["stuck_failed"] == 1
    stored = db[SHORTLIST_RUNS].find_one({"_id": run["id"]})
    assert stored["status"] == "failed" and "active" not in stored
    assert db[NOTIFICATIONS].find_one({"type": "shortlist_failed"})


def test_assistant_shortlist_tool_starts_a_run_and_explains_it(client, admin_headers, monkeypatch):
    job_id = _job_with_applicants(client, admin_headers, count=1)
    db = database(client)
    user = db[USERS].find_one({"role": "admin"})
    job = db["jobs"].find_one({"_id": job_id})
    done = run_shortlist(db, user, job, None, False)  # tests run the worker inline
    assert done["status"] == "done" and done["note"].startswith("Shortlist ready")

    monkeypatch.setattr(shortlist_runs, "_submit", lambda db, run_id: None)
    queued = run_shortlist(db, user, job, None, False)
    assert queued["status"] == "queued" and "notification" in queued["note"]
    assert "already being prepared" in run_shortlist(db, user, job, None, False)["note"]


# ------------------------------------------------------------------ Pinecone's hosted embedding model


def test_provider_is_openai_with_its_key_otherwise_pinecone(monkeypatch):
    from app.services.semantic_matching import active_embedding_model, embedding_provider

    monkeypatch.setattr(settings, "embedding_provider", "auto")
    monkeypatch.setattr(settings, "pinecone_api_key", "pc-key")
    assert embedding_provider() == "openai" and active_embedding_model() == settings.embedding_model
    monkeypatch.setattr(settings, "embedding_api_key", None)
    assert embedding_provider() == "pinecone" and active_embedding_model() == settings.pinecone_embedding_model
    monkeypatch.setattr(settings, "pinecone_api_key", None)
    assert embedding_provider() is None


def _pinecone_client(monkeypatch, handler, dimensions=1024):
    import httpx

    from app.services.semantic_matching import PineconeEmbeddingClient

    monkeypatch.setattr(settings, "pinecone_api_key", "pc-key")
    monkeypatch.setattr(settings, "embedding_dimensions", dimensions)
    client = PineconeEmbeddingClient()
    client.http = httpx.Client(base_url="https://api.pinecone.io", transport=httpx.MockTransport(handler))
    return client


def test_pinecone_embeddings_batch_and_send_the_model_settings(monkeypatch):
    import httpx

    bodies = []

    def handler(request):
        body = __import__("json").loads(request.content)
        bodies.append(body)
        return httpx.Response(200, json={"data": [{"values": [float(len(i["text"]))]} for i in body["inputs"]]})

    client = _pinecone_client(monkeypatch, handler)
    vectors = client.embed([f"text {n}" for n in range(100)], input_type="query")
    assert len(vectors) == 100 and [len(b["inputs"]) for b in bodies] == [96, 4]
    assert bodies[0]["model"] == "llama-text-embed-v2"
    assert bodies[0]["parameters"] == {"input_type": "query", "truncate": "END", "dimension": 1024}
    client.embed(["resume chunk"])
    assert bodies[-1]["parameters"]["input_type"] == "passage"


def test_pinecone_embeddings_retry_rate_limits_and_fail_on_bad_requests(monkeypatch):
    import httpx

    from app.services import semantic_matching
    from app.services.semantic_matching import MatchingNotConfigured, PineconeEmbeddingClient

    monkeypatch.setattr("time.sleep", lambda seconds: None)
    replies = [429, 200]

    def handler(request):
        code = replies.pop(0)
        return httpx.Response(code, json={"data": [{"values": [1.0]}]} if code == 200 else {"error": "slow down"})

    assert _pinecone_client(monkeypatch, handler).embed(["a"], max_retries=1) == [[1.0]]

    calls = []

    def bad(request):
        calls.append(1)
        return httpx.Response(400, json={"error": "bad"})

    with pytest.raises(RuntimeError, match="400"):
        _pinecone_client(monkeypatch, bad).embed(["a"], max_retries=3)
    assert len(calls) == 1  # a bad request is not retried

    monkeypatch.setattr(settings, "embedding_dimensions", 1536)
    with pytest.raises(MatchingNotConfigured, match="EMBEDDING_DIMENSIONS"):
        PineconeEmbeddingClient()
    assert semantic_matching.PINECONE_EMBED_BATCH == 96


def test_questions_and_passages_are_cached_separately():
    db = mongomock.MongoClient().db
    client = CountingEmbedder()
    embedding_cache.cached(db, client).embed(["python developer"])
    embedding_cache.cached(db, client, input_type="query").embed(["python developer"])
    assert client.texts == ["python developer", "python developer"]
    assert client.calls[-1] == {"input_type": "query"}


def test_related_evidence_threshold_follows_the_embedding_model(monkeypatch):
    monkeypatch.setattr(settings, "shortlist_semantic_threshold", 0.42)
    monkeypatch.setattr(settings, "shortlist_semantic_threshold_pinecone", 0.55)
    assert shortlisting.semantic_threshold() == 0.42  # OpenAI (the file's default provider)
    monkeypatch.setattr(settings, "embedding_provider", "pinecone")
    monkeypatch.setattr(settings, "pinecone_api_key", "pc-key")
    assert shortlisting.semantic_threshold() == 0.55


def test_requirements_are_embedded_as_queries_when_the_embedder_supports_it():
    from app.services.semantic_matching import embed_queries

    client = CountingEmbedder()
    embed_queries(client, ["Kubernetes"])
    assert client.calls == [{"input_type": "query"}]

    class PlainEmbedder:  # older or fake embedders without input types still work
        def embed(self, texts):
            return [[1.0] for _ in texts]

    assert embed_queries(PlainEmbedder(), ["Kubernetes"]) == [[1.0]]
    db = mongomock.MongoClient().db
    cached = embedding_cache.cached(db, client)
    embed_queries(cached, ["Kubernetes"])
    assert client.calls[-1] == {"input_type": "query"}


def test_pinecone_similarities_are_mapped_and_openai_ones_kept(monkeypatch):
    from app.services.semantic_matching import similarity_strength

    assert similarity_strength(0.3) == 0.3  # OpenAI: unchanged
    monkeypatch.setattr(settings, "embedding_provider", "pinecone")
    monkeypatch.setattr(settings, "pinecone_api_key", "pc-key")
    assert similarity_strength(0.08) == 0.0 and similarity_strength(0.6) == 1.0
    assert similarity_strength(0.275) == pytest.approx(0.5)


def test_contact_header_is_not_a_resume_chunk():
    from app.services.semantic_matching import safe_chunks

    chunks = safe_chunks("Meena Rao\nmeena@example.com\n+91 98765 43210\nSKILLS\nTally, GST", "Meena Rao")
    texts = " ".join(chunk["text"] for chunk in chunks)
    assert "Tally" in texts and "meena@example.com" not in texts
    assert all("Tally" in chunk["text"] or "GST" in chunk["text"] for chunk in chunks)


# ------------------------------------------------------------------ review findings (2026-12-10)


def test_changing_the_cache_lifetime_updates_the_index_instead_of_failing():
    from app.models import ensure_ttl

    class Collection:
        def __init__(self, indexes):
            self.indexes, self.created = indexes, []

        def list_indexes(self):
            return iter(self.indexes)

        def create_index(self, field, **options):
            self.created.append((field, options))

    class Db(dict):
        commands = []

        def command(self, *args, **kwargs):
            self.commands.append((args, kwargs))

    existing = Db(cache=Collection([{"key": {"_id": 1}}, {"key": {"created_at": 1}, "expireAfterSeconds": 100}]))
    ensure_ttl(existing, "cache", "created_at", 200)
    assert existing.commands == [(("collMod", "cache"), {"index": {"keyPattern": {"created_at": 1}, "expireAfterSeconds": 200}})]
    assert existing["cache"].created == []
    Db.commands = []
    same = Db(cache=Collection([{"key": {"created_at": 1}, "expireAfterSeconds": 200}]))
    ensure_ttl(same, "cache", "created_at", 200)
    assert same.commands == [] and same["cache"].created == []
    empty = Db(cache=Collection([{"key": {"_id": 1}}]))
    ensure_ttl(empty, "cache", "created_at", 200)
    assert empty["cache"].created == [("created_at", {"expireAfterSeconds": 200})]


def test_a_slow_index_connection_does_not_block_the_embedding_client(monkeypatch):
    import threading
    import time

    from app.services import semantic_matching

    monkeypatch.setattr(semantic_matching, "_clients", {})
    monkeypatch.setattr(semantic_matching, "_build_locks", {})
    started, release = threading.Event(), threading.Event()

    def slow_index():
        started.set()
        release.wait(5)
        return "index"

    worker = threading.Thread(target=semantic_matching._shared, args=("pinecone", slow_index))
    worker.start()
    assert started.wait(5)
    began = time.perf_counter()
    assert semantic_matching._shared("embeddings", lambda: "client") == "client"
    assert time.perf_counter() - began < 1  # not waiting for the Pinecone build
    release.set()
    worker.join(5)
    assert semantic_matching._shared("pinecone", lambda: "rebuilt") == "index"  # built once, reused
