# src/services/code_analyzer/store_chunks.py

import logging
from utils.chroma_client import get_collection
from .chunk_code import CodeChunk

logger = logging.getLogger(__name__)

BATCH_SIZE = 40


def store_chunks(chunks: list[CodeChunk], collection_name: str):
    if not chunks:
        logger.info("No chunks to store for '%s'", collection_name)
        return

    col = get_collection(collection_name)

    ids = [c.chunk_id for c in chunks]
    docs = [c.content for c in chunks]
    metas = [
        {
            "file_path": c.file_path,
            "relative_path": c.relative_path,
            "ext": c.ext,
            "route_hint": c.route_hint or "",
            "tags": ",".join(c.tags),
            "perf_metrics": ",".join(c.perf_metrics) if c.perf_metrics else "",
            "start_line": c.start_line,
            "end_line": c.end_line,
            "line_count": c.line_count,
        }
        for c in chunks
    ]

    for i in range(0, len(ids), BATCH_SIZE):
        batch_ids = ids[i : i + BATCH_SIZE]
        batch_docs = docs[i : i + BATCH_SIZE]
        batch_metas = metas[i : i + BATCH_SIZE]
        col.upsert(
            ids=batch_ids,
            documents=batch_docs,
            metadatas=batch_metas,
        )

    logger.info("Stored %d chunks in '%s'", len(ids), collection_name)
