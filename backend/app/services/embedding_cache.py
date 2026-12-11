"""Vectors kept in MongoDB, so the same text is embedded once.

A resume's chunks are embedded once and reused by the assessment, the match score, re-screening and shortlist runs; a
job's requirements, responsibilities and criterion texts are embedded once and reused for every applicant. The key is
a hash of the model, dimensions, version setting and the exact text: changing a job's wording or the embedding model
simply misses the cache, so nothing stale is ever reused. Entries expire after ``embedding_cache_days``.
Vectors are stored as float32 bytes (6 KB for 1,536 dimensions).
"""

import hashlib
import logging
from array import array
from datetime import datetime, timezone

from pymongo.database import Database
from pymongo.errors import BulkWriteError

from app.core.config import settings
from app.models import EMBEDDING_CACHE
from app.services.semantic_matching import active_embedding_model

logger = logging.getLogger(__name__)


def _key(text: str, input_type: str | None = None) -> str:
    kind = f"|{input_type}" if input_type and input_type != "passage" else ""  # passages keep the original key
    material = f"{active_embedding_model()}|{settings.embedding_dimensions}|{settings.embedding_model_version}{kind}|{text}"
    return hashlib.sha256(material.encode()).hexdigest()


def _pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def _unpack(data: bytes) -> list[float]:
    values = array("f")
    values.frombytes(bytes(data))
    return values.tolist()


class CachedEmbedder:
    """Same ``embed(texts)`` as the embedding client, reading and filling the cache. ``hits`` / ``sent`` count texts."""

    def __init__(self, db: Database, client, *, timeout: float | None = None, max_retries: int | None = None,
                 input_type: str | None = None):
        self.db, self.client, self.timeout, self.max_retries = db, client, timeout, max_retries
        self.input_type = input_type  # "query" for a person's question (Pinecone's model embeds those differently)
        self.hits = 0
        self.sent = 0

    def embed(self, texts: list[str], *, input_type: str | None = None) -> list[list[float]]:
        kind = input_type or self.input_type
        keys = [_key(text, kind) for text in texts]
        found: dict[str, list[float]] = {}
        try:
            for row in self.db[EMBEDDING_CACHE].find({"_id": {"$in": list(set(keys))}}, {"vector": 1}):
                found[row["_id"]] = _unpack(row["vector"])
        except Exception:  # the cache only saves time: never let it stop matching
            logger.warning("Embedding cache could not be read")
        missing = list(dict.fromkeys(text for text, key in zip(texts, keys) if key not in found))
        if missing:
            options = {k: v for k, v in (("timeout", self.timeout), ("max_retries", self.max_retries),
                                         ("input_type", kind)) if v is not None}
            vectors = self.client.embed(missing, **options) if options else self.client.embed(missing)
            if len(vectors) != len(missing):
                raise RuntimeError("Embedding service returned an unexpected number of vectors.")
            now = datetime.now(timezone.utc)
            rows = [{"_id": _key(text, kind), "vector": _pack(vector), "created_at": now} for text, vector in zip(missing, vectors)]
            for row, vector in zip(rows, vectors):
                found[row["_id"]] = list(vector)
            try:
                self.db[EMBEDDING_CACHE].insert_many(rows, ordered=False)
            except BulkWriteError:
                pass  # another worker stored the same text meanwhile
            except Exception:
                logger.warning("Embedding cache could not be written")
        missing_set = set(missing)
        self.hits += sum(1 for text in texts if text not in missing_set)
        self.sent += len(missing)
        return [found[key] for key in keys]


def cached(db: Database, embedder, **options):
    """Wrap an embedder (None stays None; an embedder that is already cached is returned as it is)."""
    if embedder is None or isinstance(embedder, CachedEmbedder):
        return embedder
    return CachedEmbedder(db, embedder, **options)
