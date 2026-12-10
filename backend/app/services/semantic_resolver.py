"""Embedding-based similarity used to resolve job and interview-round references in HR instructions.

Falls back to ``None`` (callers then use lexical matching only) when embeddings are not configured or
the provider is unavailable, so scheduling never hard-fails because of the embedding service.
"""

import logging
import math
import time
from collections import OrderedDict

from app.core.config import settings
from app.services.semantic_matching import (MatchingNotConfigured, active_embedding_model, embedding_client,
                                           embedding_provider, embeddings_configured)

logger = logging.getLogger(__name__)
_CACHE_LIMIT = 512
_vector_cache: "OrderedDict[tuple[str, str, str], list[float]]" = OrderedDict()  # (model, query|passage, text)
# (minimum score, margin over the runner-up) before a job or round is picked from its meaning alone; otherwise the
# person is asked. Each model has its own scale. Pinecone's llama-text-embed-v2 (the message as a query, names as
# passages) was measured on 2026-12-10: right answers 0.22-0.45 with margins 0.09-0.18, ambiguous ones within 0.04.
THRESHOLDS = {
    "openai": {"round": (0.40, 0.04), "job": (0.45, 0.06)},
    "pinecone": {"round": (0.18, 0.065), "job": (0.20, 0.065)},
}


def thresholds(kind: str) -> tuple[float, float]:
    """(minimum, margin) for "round" or "job" with the embedding model in use."""
    return THRESHOLDS.get(embedding_provider() or "openai", THRESHOLDS["openai"])[kind]
# After the embedding service fails or is too slow, chat skips it for this long instead of waiting on every message.
COOL_DOWN_SECONDS = 60.0
_unavailable_until = 0.0


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def semantic_scores(query: str, candidates: list[str]) -> list[float] | None:
    """Cosine similarity between ``query`` and each candidate text, or ``None`` if unavailable."""
    query = query.strip()
    texts = [item.strip() for item in candidates]
    if not query or not texts:
        return None
    global _unavailable_until
    if not embeddings_configured() or time.monotonic() < _unavailable_until:
        return None
    model = active_embedding_model()
    try:
        client = embedding_client()
        wanted = [("query", query), *(("passage", text) for text in texts)]  # the message is a question about the names
        for kind in ("query", "passage"):
            missing = [text for k, text in dict.fromkeys(wanted) if k == kind and (model, kind, text) not in _vector_cache]
            if not missing:
                continue
            # A chat reply waits at most a couple of seconds, with no retries; then lexical matching answers.
            vectors = client.embed(missing, timeout=settings.embedding_chat_timeout_seconds, max_retries=0,
                                   input_type=kind)
            if len(vectors) != len(missing):
                return None
            for text, vector in zip(missing, vectors):
                _vector_cache[(model, kind, text)] = vector
                while len(_vector_cache) > _CACHE_LIMIT:
                    _vector_cache.popitem(last=False)
        query_vector = _vector_cache[(model, "query", query)]
        return [_cosine(query_vector, _vector_cache[(model, "passage", text)]) for text in texts]
    except MatchingNotConfigured:
        return None
    except Exception as exc:
        _unavailable_until = time.monotonic() + COOL_DOWN_SECONDS
        logger.warning("Semantic resolution unavailable (%s); using lexical matching only for %ss", type(exc).__name__,
                       int(COOL_DOWN_SECONDS))
        return None
