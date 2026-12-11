import logging
import re
import threading
from typing import Protocol

from app.core.config import settings
from app.services.skills import canonical, find_skill

logger = logging.getLogger(__name__)
SCORING_VERSION = "hybrid-v1"
EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")


class MatchingNotConfigured(RuntimeError):
    pass


class EmbeddingClient(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def embedding_provider() -> str | None:
    """"openai" or "pinecone" (who makes the vectors), or None when neither is set up."""
    chosen = settings.embedding_provider
    if chosen == "auto":
        return "openai" if settings.embedding_api_key else "pinecone" if settings.pinecone_api_key else None
    key = settings.embedding_api_key if chosen == "openai" else settings.pinecone_api_key
    return chosen if key else None


def embeddings_configured() -> bool:
    return embedding_provider() is not None


# Pinecone's model scores a requirement (query) against resume text (passage) from about 0.10 (unrelated) to 0.45
# (a strong match); the match score expects 0-1 strengths, so its similarities are mapped onto that range.
PINECONE_SIMILARITY_RANGE = (0.10, 0.45)


def similarity_strength(score: float) -> float:
    """A similarity as the 0-1 strength the match score uses: OpenAI's as it is, Pinecone's mapped from its range."""
    if embedding_provider() == "pinecone":
        low, high = PINECONE_SIMILARITY_RANGE
        return max(0.0, min(1.0, (score - low) / (high - low)))
    return score


def embed_queries(embedder, texts: list[str]) -> list[list[float]]:
    """Embed what is being looked for (requirements, criteria, questions) as queries against resume passages.

    Pinecone's model is asymmetric: as passages, short texts all look alike (an accountant's skills line scored 0.65
    against "Kubernetes"); as queries they separate cleanly. Embedders that take no ``input_type`` get plain texts.
    """
    import inspect

    try:
        parameters = inspect.signature(embedder.embed).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    if any(p.name == "input_type" or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters):
        return embedder.embed(texts, input_type="query")
    return embedder.embed(texts)


def active_embedding_model() -> str:
    """The model the vectors come from (stored with results and part of the cache key)."""
    return settings.pinecone_embedding_model if embedding_provider() == "pinecone" else settings.embedding_model


class VectorIndex(Protocol):
    def upsert(self, vectors: list[dict]) -> None: ...
    def query(
        self,
        vector: list[float],
        *,
        application_id: str | None = None,
        job_id: str | None = None,
        top_k: int,
    ) -> list[dict]: ...


EMBED_BATCH = 256  # texts per embeddings request


class OpenAIEmbeddingClient:
    """Embeddings with a time limit. Background work uses ``embedding_timeout_seconds``; chat passes a shorter one.

    The OpenAI SDK's own default is a 10-minute timeout with 2 retries, far longer than any reply should wait.
    Build it once per process with ``embedding_client()``: the SDK keeps its connections alive between calls.
    """

    def __init__(self) -> None:
        if not settings.embedding_api_key:
            raise MatchingNotConfigured("Set EMBEDDING_API_KEY to enable semantic matching.")
        from openai import OpenAI

        self.client = OpenAI(api_key=settings.embedding_api_key, timeout=settings.embedding_timeout_seconds,
                             max_retries=settings.embedding_max_retries)

    def embed(self, texts: list[str], *, timeout: float | None = None, max_retries: int | None = None,
              input_type: str | None = None) -> list[list[float]]:
        """``input_type`` is for Pinecone's model; OpenAI's embeddings are the same for questions and passages."""
        client = self.client
        if timeout is not None or max_retries is not None:
            options = {key: value for key, value in (("timeout", timeout), ("max_retries", max_retries)) if value is not None}
            client = client.with_options(**options)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            response = client.embeddings.create(model=settings.embedding_model, input=texts[start:start + EMBED_BATCH],
                                                dimensions=settings.embedding_dimensions)
            vectors.extend(item.embedding for item in response.data)
        return vectors


PINECONE_EMBED_BATCH = 96  # the model's limit per request (2,048 tokens per input, longer ones are cut at the end)
PINECONE_DIMENSIONS = (384, 512, 768, 1024, 2048)
PINECONE_API_VERSION = "2025-04"  # the version the installed Pinecone SDK speaks


class PineconeEmbeddingClient:
    """Vectors from Pinecone's hosted model (``pinecone_embedding_model``), with only the Pinecone key.

    Called over HTTP rather than the SDK because the SDK's ``inference.embed`` has no time limit. Same limits as the
    OpenAI client: ``embedding_timeout_seconds`` / ``embedding_max_retries`` by default, shorter for chat. Rate limits
    (429) and server errors are retried with a short backoff; anything else fails at once. Questions are embedded with
    ``input_type="query"`` (resume search), everything else as passages.
    """

    def __init__(self) -> None:
        if not settings.pinecone_api_key:
            raise MatchingNotConfigured("Set PINECONE_API_KEY to use Pinecone's embedding model.")
        if settings.embedding_dimensions not in PINECONE_DIMENSIONS:
            raise MatchingNotConfigured(f"{settings.pinecone_embedding_model} makes vectors of "
                                        f"{', '.join(map(str, PINECONE_DIMENSIONS))} dimensions; set EMBEDDING_DIMENSIONS "
                                        "to one of them (1024 is the model's default).")
        import httpx

        self.http = httpx.Client(base_url="https://api.pinecone.io", timeout=settings.embedding_timeout_seconds,
                                 headers={"Api-Key": settings.pinecone_api_key,
                                          "X-Pinecone-API-Version": PINECONE_API_VERSION})

    def embed(self, texts: list[str], *, timeout: float | None = None, max_retries: int | None = None,
              input_type: str | None = None) -> list[list[float]]:
        retries = settings.embedding_max_retries if max_retries is None else max_retries
        vectors: list[list[float]] = []
        for start in range(0, len(texts), PINECONE_EMBED_BATCH):
            body = {"model": settings.pinecone_embedding_model,
                    "parameters": {"input_type": input_type or "passage", "truncate": "END",
                                   "dimension": settings.embedding_dimensions},
                    "inputs": [{"text": text} for text in texts[start:start + PINECONE_EMBED_BATCH]]}
            vectors.extend(self._post(body, timeout, retries))
        return vectors

    def _post(self, body: dict, timeout: float | None, retries: int) -> list[list[float]]:
        import time

        import httpx

        for attempt in range(retries + 1):
            try:
                response = self.http.post("/embed", json=body, **({"timeout": timeout} if timeout is not None else {}))
            except httpx.TransportError:
                if attempt == retries:
                    raise
            else:
                if response.status_code == 200:
                    return [item["values"] for item in response.json()["data"]]
                if response.status_code != 429 and response.status_code < 500 or attempt == retries:
                    raise RuntimeError(f"Pinecone embeddings failed ({response.status_code}).")
            time.sleep(min(2 ** attempt, 8))
        raise RuntimeError("Pinecone embeddings failed.")


class PineconeVectorIndex:
    """One connection to the resume index, by its host (Pinecone's production advice: no lookup per request).

    The index is created once by ``python -m scripts.setup_pinecone``, never here. Build it with ``vector_index()``.
    """

    def __init__(self) -> None:
        if not settings.pinecone_api_key:
            raise MatchingNotConfigured("Set PINECONE_API_KEY to enable semantic matching.")
        from pinecone import Pinecone

        self.client = Pinecone(api_key=settings.pinecone_api_key)
        host = settings.pinecone_index_host
        if not host:  # looked up once per process; set PINECONE_INDEX_HOST to skip even that
            try:
                host = self.client.describe_index(settings.pinecone_index_name).host
            except Exception as exc:
                raise MatchingNotConfigured(f"The Pinecone index {settings.pinecone_index_name} is not available "
                                            "(create it with `python -m scripts.setup_pinecone`).") from exc
        self.index = self.client.Index(host=host)

    def upsert(self, vectors: list[dict]) -> None:
        for start in range(0, len(vectors), 100):  # Pinecone's recommended upsert batch size
            self.index.upsert(vectors=vectors[start:start + 100])

    def query(
        self,
        vector: list[float],
        *,
        application_id: str | None = None,
        job_id: str | None = None,
        top_k: int,
    ) -> list[dict]:
        metadata_filter = {"embedding_model_version": {"$eq": settings.embedding_model_version}}
        if application_id:
            metadata_filter["application_id"] = {"$eq": application_id}
        if job_id:
            metadata_filter["job_id"] = {"$eq": job_id}
        response = self.index.query(
            vector=vector,
            top_k=top_k,
            include_metadata=True,
            filter=metadata_filter,
        )
        return [
            {
                "score": float(match.score or 0),
                "metadata": dict(match.metadata or {}),
            }
            for match in response.matches
        ]

    def delete_application_vectors(self, application_id: str) -> None:
        self.index.delete(
            filter={
                "application_id": {"$eq": application_id},
                "embedding_model_version": {"$eq": settings.embedding_model_version},
            }
        )


_clients_lock = threading.Lock()  # guards the two dicts only, never a build
_build_locks: dict[str, threading.Lock] = {}
_clients: dict[str, object] = {}


def _shared(name: str, factory):
    """One instance per process (and per key/host setting), built on first use; a failed build is retried next time."""
    key = (name, embedding_provider(), settings.embedding_api_key, settings.pinecone_api_key, settings.pinecone_index_host,
           settings.pinecone_index_name, settings.embedding_timeout_seconds, settings.embedding_max_retries,
           settings.embedding_dimensions, settings.pinecone_embedding_model)
    with _clients_lock:
        found = _clients.get(name)
        if found is not None and found[0] == key:
            return found[1]
        build_lock = _build_locks.setdefault(name, threading.Lock())
    # One lock per client: a slow Pinecone connection (a network lookup) never makes chat wait for its embeddings.
    with build_lock:
        with _clients_lock:
            found = _clients.get(name)
            if found is not None and found[0] == key:
                return found[1]
        instance = factory()
        with _clients_lock:
            _clients[name] = (key, instance)
        return instance


def embedding_client() -> "OpenAIEmbeddingClient | PineconeEmbeddingClient":
    """The configured provider's client (see ``embedding_provider``); MatchingNotConfigured when there is none."""
    provider = embedding_provider()
    if provider is None:
        raise MatchingNotConfigured("Set EMBEDDING_API_KEY or PINECONE_API_KEY to enable semantic matching.")
    return _shared("embeddings", PineconeEmbeddingClient if provider == "pinecone" else OpenAIEmbeddingClient)


def vector_index() -> PineconeVectorIndex:
    return _shared("pinecone", PineconeVectorIndex)


def cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    norm = (sum(a * a for a in left) ** 0.5) * (sum(b * b for b in right) ** 0.5)
    return dot / norm if norm else 0.0


def safe_chunks(resume_text: str, candidate_name: str | None = None) -> list[dict[str, str]]:
    """Resume chunks without contact details or the candidate's name: what is embedded, stored and searched.

    Resume processing uses these for both the assessment and the match score, so each chunk is embedded once.
    """
    from app.services.resume_parser import resume_chunks

    safe_text = EMAIL_RE.sub("[email removed]", resume_text)
    safe_text = PHONE_RE.sub("[phone removed]", safe_text)
    name = str(candidate_name or "").strip()
    if name:
        safe_text = re.sub(re.escape(name), "[candidate]", safe_text, flags=re.IGNORECASE)
    # A chunk left with only placeholders (the contact header) says nothing about the candidate and only adds noise.
    return [chunk for chunk in resume_chunks(safe_text)
            if re.search(r"[^\W_]{2,}", re.sub(r"\[(?:candidate|email removed|phone removed)\]", " ", chunk["text"]))]


def search_resumes(db, job_id: str, query: str, top_k: int) -> list[dict]:
    """Resume chunks of one job closest to a question, for chat and the search box: a short time limit, no retries.

    The question's vector is cached (asking again costs nothing). Raises MatchingNotConfigured without keys.
    """
    from app.services.embedding_cache import cached

    embedder = cached(db, embedding_client(), timeout=settings.embedding_chat_timeout_seconds, max_retries=0,
                      input_type="query")
    vector = embedder.embed([query.strip()])[0]
    return vector_index().query(vector, job_id=job_id, top_k=top_k)


def _text_list(values: list[str]) -> list[str]:
    return [value.strip() for value in values if value and value.strip()]


def _criterion_queries(job: dict, parsed: dict) -> dict[str, str]:
    required_skills = _text_list(job.get("required_skills", []))
    responsibilities = _text_list(job.get("responsibilities", []))
    preferred = _text_list(job.get("preferred_skills", [])) + _text_list(job.get("preferred_qualifications", []))
    education = _text_list(job.get("education_requirements", []))
    experience = []
    if job.get("minimum_experience") is not None:
        experience.append(f"At least {job['minimum_experience']} years of relevant work experience")
    if job.get("description"):
        responsibilities.append(job["description"].strip())

    queries = {}
    if required_skills:
        queries["skills"] = "Required skills and professional capability: " + ", ".join(required_skills)
    if responsibilities:
        queries["responsibilities"] = "Relevant responsibilities and work: " + "\n".join(responsibilities[:15])
    if experience or parsed.get("projects") or parsed.get("experience"):
        queries["experience_projects"] = "\n".join(
            experience + ["Relevant projects and work experience for " + (job.get("title") or "this role")]
        )
    if education:
        queries["education"] = "Required education and qualifications: " + ", ".join(education)
    if preferred:
        queries["preferred"] = "Preferred skills and qualifications: " + ", ".join(preferred)
    return queries


def _clamp_percent(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


def _match_score(criterion: str, job: dict, parsed: dict, evidence: list[dict]) -> float:
    from app.services.skills import canonical

    candidate_skills = {canonical(skill) for skill in parsed.get("skills", [])}
    exact_required = {canonical(skill) for skill in job.get("required_skills", []) if skill.strip()}
    exact_preferred = {
        canonical(skill)
        for skill in (job.get("preferred_skills", []) + job.get("preferred_qualifications", []))
        if skill.strip()
    }

    if criterion == "skills":
        if not exact_required:
            return similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0)) * 100
        explicit = len(candidate_skills & exact_required) / len(exact_required)
        semantic = similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0))
        return _clamp_percent(explicit * 80 + semantic * 20)
    if criterion == "preferred":
        if not exact_preferred:
            return similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0)) * 100
        exact = len(candidate_skills & exact_preferred) / len(exact_preferred)
        semantic = similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0))
        return _clamp_percent(exact * 70 + semantic * 30)
    if criterion == "education":
        requirements = [value.casefold() for value in job.get("education_requirements", [])]
        education = (parsed.get("education") or "").casefold()
        if requirements and education:
            explicit = any(value in education for value in requirements)
            semantic = similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0))
            return _clamp_percent((80 if explicit else 0) + semantic * 20)
    if criterion == "experience_projects":
        semantic = similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0))
        minimum = job.get("minimum_experience")
        years = parsed.get("experience_years")
        if minimum is not None and years is not None:
            explicit = 100.0 if years >= minimum else (years / minimum * 100 if minimum else 100.0)
            return _clamp_percent(explicit * 0.5 + semantic * 100 * 0.5)
    return _clamp_percent(similarity_strength(max((item["semantic_similarity"] for item in evidence), default=0)) * 100)


def calculate_ats_result(
    *,
    job: dict,
    parsed: dict,
    resume_text: str,
    embeddings: EmbeddingClient,
    vectors: VectorIndex | None,
    application_id: str,
    chunks: list[dict[str, str]] | None = None,
) -> dict:
    """Weighted match of one resume against the job, scored in memory from the resume's own chunk vectors.

    Each criterion (skills, responsibilities, ...) is compared with every chunk of this resume (cosine), and the best
    three are its evidence: no vector-database round trip per criterion. ``vectors`` (Pinecone) only stores the chunks
    for searching across resumes; when it is missing or fails, the score is still complete (``vector_index_status``).
    ``embeddings`` should be a cached embedder: chunks already embedded for the assessment, and criteria already
    embedded for this job, are not sent again.
    """
    weights = job.get("scoring_weights") or {
        "skills": 30.0,
        "experience_projects": 25.0,
        "responsibilities": 25.0,
        "education": 10.0,
        "preferred": 10.0,
    }
    if round(sum(weights.values()), 4) != 100:
        raise ValueError("Job scoring weights must total 100 before matching can run.")

    if chunks is None:
        chunks = safe_chunks(resume_text, parsed.get("candidate_name"))
    if not chunks:
        raise ValueError("No readable resume sections were found for semantic matching.")
    chunk_vectors = embeddings.embed([chunk["text"] for chunk in chunks])
    if len(chunk_vectors) != len(chunks):
        raise RuntimeError("Embedding service returned an unexpected number of resume vectors.")

    criterion_queries = _criterion_queries(job, parsed)
    query_names = list(criterion_queries)
    query_vectors = embed_queries(embeddings, [criterion_queries[name] for name in query_names]) if query_names else []
    evidence_by_criterion: dict[str, list[dict]] = {}
    for name, vector in zip(query_names, query_vectors, strict=True):
        ranked = sorted(((cosine(vector, chunk_vector), chunk) for chunk, chunk_vector in zip(chunks, chunk_vectors)),
                        key=lambda pair: pair[0], reverse=True)[:3]
        evidence_by_criterion[name] = [
            {
                "criterion": name,
                "section": chunk.get("section", "resume"),
                "excerpt": str(chunk["text"])[:700],
                "semantic_similarity": round(score, 4),
                "explanation": f"Retrieved as relevant evidence for {name.replace('_', ' ')}; HR should verify the excerpt.",
            }
            for score, chunk in ranked
            if chunk.get("text")
        ]

    index_status = "not_configured"
    if vectors is not None:
        try:
            vectors.upsert([
                {
                    "id": f"{application_id}:{settings.embedding_model_version}:{chunk['section']}:{chunk['chunk_id']}",
                    "values": vector,
                    "metadata": {
                        "application_id": application_id,
                        "candidate_id": parsed["candidate_id"],
                        "job_id": job["_id"],
                        "section": chunk["section"],
                        "chunk_id": chunk["chunk_id"],
                        "embedding_model_version": settings.embedding_model_version,
                        "text": chunk["text"],
                    },
                }
                for chunk, vector in zip(chunks, chunk_vectors, strict=True)
            ])
            index_status = "indexed"
        except Exception as exc:  # search across resumes misses this one; the score itself is complete
            logger.warning("Could not store resume vectors for application %s (%s)", application_id, type(exc).__name__)
            index_status = "failed"

    criterion_scores = {}
    for criterion, weight in weights.items():
        evidence = evidence_by_criterion.get(criterion, [])
        score = _match_score(criterion, job, parsed, evidence)
        criterion_scores[criterion] = {
            "score": score,
            "weight": weight,
            "weighted_score": round(score * weight / 100, 2),
            "basis": "hybrid structured and semantic evidence" if evidence else "structured resume fields",
        }
    overall = round(sum(item["weighted_score"] for item in criterion_scores.values()), 1)


    mandatory = [
        {
            "criterion": criterion,
            # Word-boundary match only: a plain substring test let "Go" match "Google" and "Java" match "JavaScript".
            "status": "verified" if find_skill(resume_text, criterion) else "not_verified",
            "note": (
                "Supporting text (including accepted synonyms or abbreviations) was found in the resume."
                if find_skill(resume_text, criterion)
                else "No supporting text was found; this is missing evidence, not proof the requirement is unmet. HR review is required."
            ),
        }
        for criterion in _text_list(job.get("mandatory_criteria", []))
    ]
    missing = [
        f"Required skill not explicitly listed: {skill}"
        for skill in _text_list(job.get("required_skills", []))
        if canonical(skill) not in {canonical(item) for item in parsed.get("skills", [])} and not find_skill(resume_text, skill)
    ]
    years = parsed.get("experience_years")
    if job.get("minimum_experience") is not None and years is None:
        missing.append(f"Experience requirement not verified: {job['minimum_experience']} years minimum")
    unverified_mandatory = any(item["status"] != "verified" for item in mandatory)
    confidence_evidence = [
        item for values in evidence_by_criterion.values() for item in values
        if similarity_strength(item["semantic_similarity"]) >= 0.55
    ]
    confidence = "high" if len(confidence_evidence) >= 5 else "medium" if len(confidence_evidence) >= 2 else "low"
    return {
        "ats_score": overall,
        "criterion_scores": criterion_scores,
        "matching_evidence": [
            item for values in evidence_by_criterion.values() for item in values
        ],
        "missing_criteria": missing,
        "mandatory_criteria_results": mandatory,
        "recommendation": "review_mandatory_criteria" if unverified_mandatory else "recommended_for_hr_review",
        "confidence": confidence,
        "scoring_version": settings.matching_scoring_version,
        "embedding_model": active_embedding_model(),
        "embedding_model_version": settings.embedding_model_version,
        "matching_status": "completed",
        "vector_index_status": index_status,
    }
