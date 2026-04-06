# src/services/code_analyzer/orchechtrator.py

import shutil

from .clone_repo import clone_repo
from .extract_relevant_files import extract_relevant_files
from .chunk_code import chunk_code
from .store_chunks import store_chunks
from utils.analysis_logging import analysis_log
from utils.chroma_client import sanitize_collection_name


def orchestrator(repo_url: str, collection_name: str, project_id: str = "") -> None:
    safe_name = sanitize_collection_name(collection_name)
    analysis_log(project_id, "orchestrator: clone %r", repo_url)
    repo_path = clone_repo(repo_url)
    try:
        files = extract_relevant_files(repo_path)
        analysis_log(project_id, "orchestrator: found %d files to chunk", len(files))
        if not files:
            analysis_log(project_id, "orchestrator: no relevant files found, skipping chunk/store")
            return

        chunks = chunk_code(files)
        analysis_log(project_id, "orchestrator: split into %d chunks", len(chunks))

        store_chunks(chunks, safe_name)
        analysis_log(project_id, "orchestrator: stored chunks in collection %r", safe_name)
    finally:
        shutil.rmtree(repo_path, ignore_errors=True)
        analysis_log(project_id, "orchestrator: removed temp repo %r", repo_path)
