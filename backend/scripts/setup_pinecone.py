"""Create the resume index in Pinecone once, and print its host for PINECONE_INDEX_HOST. Safe to run repeatedly.

Run from the backend folder:  python -m scripts.setup_pinecone
Needs PINECONE_API_KEY. Uses PINECONE_INDEX_NAME, PINECONE_CLOUD, PINECONE_REGION and EMBEDDING_DIMENSIONS. The app
never creates the index itself (that was a management call on every request); it connects to the host.
"""

import time

from app.core.config import settings


def _ready(description) -> bool:
    status = description.status
    return bool(status.get("ready") if isinstance(status, dict) else getattr(status, "ready", True))


def main() -> None:
    if not settings.pinecone_api_key:
        raise SystemExit("Set PINECONE_API_KEY in .env first.")
    from pinecone import Pinecone, ServerlessSpec

    client = Pinecone(api_key=settings.pinecone_api_key)
    name = settings.pinecone_index_name
    if not client.has_index(name):
        client.create_index(name=name, dimension=settings.embedding_dimensions, metric="cosine",
                            spec=ServerlessSpec(cloud=settings.pinecone_cloud, region=settings.pinecone_region))
        print(f"Created index {name} ({settings.embedding_dimensions} dimensions, cosine).")
    description = client.describe_index(name)
    for _ in range(30):  # a new index takes a little while to be ready
        if _ready(description):
            break
        time.sleep(2)
        description = client.describe_index(name)
    if description.dimension != settings.embedding_dimensions:
        raise SystemExit(f"Index {name} has {description.dimension} dimensions but EMBEDDING_DIMENSIONS is "
                         f"{settings.embedding_dimensions}. Use another PINECONE_INDEX_NAME or change the setting.")
    print(f"Index {name} is ready. Add this line to .env:\nPINECONE_INDEX_HOST={description.host}")


if __name__ == "__main__":
    main()
