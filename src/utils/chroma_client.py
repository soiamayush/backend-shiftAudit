# src/utils/chroma_client.py

import logging
import os
import re
import chromadb
from chromadb.utils.embedding_functions import CohereEmbeddingFunction

logger = logging.getLogger(__name__)

CHROMA_URL = os.getenv("CHROMA_SERVER_URL", "http://localhost:8000")
COHERE_KEY = os.getenv("COHERE_API_KEY", "")
COHERE_MODEL = os.getenv("COHERE_MODEL_NAME", "embed-english-v3.0")

_client: chromadb.ClientAPI | None = None
_emb_fn: CohereEmbeddingFunction | None = None


def _get_client() -> chromadb.ClientAPI:
    global _client
    if _client is None:
        if ":" in CHROMA_URL.split("//")[-1]:
            parts = CHROMA_URL.replace("http://", "").replace("https://", "").split(":")
            host = parts[0]
            port = int(parts[1]) if len(parts) > 1 else 8000
        else:
            host = CHROMA_URL
            port = 8000
        _client = chromadb.HttpClient(host=host, port=port)
    return _client


def _get_embedding_fn() -> CohereEmbeddingFunction | None:
    global _emb_fn
    if _emb_fn is not None:
        return _emb_fn
    if not COHERE_KEY:
        logger.warning("COHERE_API_KEY not set; using ChromaDB default embeddings")
        return None
    _emb_fn = CohereEmbeddingFunction(
        api_key=COHERE_KEY,
        model_name=COHERE_MODEL,
    )
    return _emb_fn


def chroma_collection_key(name: str | None, project_id: str) -> str:
    """
    Same logical collection for indexing (orchestrator) and lookup (Auto PR, vector search).

    If the UI leaves the project name empty, indexing must use the same key as Auto PR.
    Previously, empty names became a shared "_col" collection while Auto PR used
    project id, so every route failed vector lookup. Empty/whitespace names now use
    project_id.
    """
    n = (name or "").strip()
    return n or (project_id or "").strip() or "default"


def sanitize_collection_name(name: str) -> str:
    """
    ChromaDB requires: 3-63 chars from [a-zA-Z0-9._-],
    starting and ending with [a-zA-Z0-9].
    """
    clean = re.sub(r"https?://", "", name)
    clean = re.sub(r"[^a-zA-Z0-9._-]", "_", clean)
    clean = clean.strip("._-")
    if len(clean) < 3:
        clean = clean + "_col"
    if len(clean) > 63:
        clean = clean[:63].rstrip("._-")
    return clean


def get_collection(name: str):
    """
    Open or create a collection. If a collection already exists (e.g. embedded with
    Chroma's default model before Cohere was enabled), we must open it without passing
    a new embedding_function — Chroma rejects conflicting configs on get_or_create.
    New collections get Cohere when COHERE_API_KEY is set.
    """
    safe_name = sanitize_collection_name(name)
    client = _get_client()
    emb_fn = _get_embedding_fn()

    existing = {c.name for c in client.list_collections()}
    if safe_name in existing:
        return client.get_collection(name=safe_name)

    kwargs: dict = {"name": safe_name}
    if emb_fn is not None:
        kwargs["embedding_function"] = emb_fn
    return client.get_or_create_collection(**kwargs)
