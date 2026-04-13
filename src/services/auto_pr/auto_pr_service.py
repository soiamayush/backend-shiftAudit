from __future__ import annotations

import difflib
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from services.code_analyzer.clone_repo import clone_repo
from services.code_analyzer.vector_search import query_top_chunks
from services.pagespeed_service import fetch_pagespeed_insights
from utils.extract_pagespeed_data import extract_relevant_pagespeed_data

from .github_api import GitHubClient, parse_github_repo
from .fixers import choose_and_patch, FilePatch


@dataclass
class AutoPRResult:
    title: str
    summary: str
    branch: str
    diff: str
    changed_files: list[str]
    pr_url: str | None


def _safe_branch_name(title: str) -> str:
    slug = title.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    slug = slug[:50] or "performance-fix"
    return f"shiftaudit/{slug}"


def _read_file_text(repo_root: str, rel_path: str) -> str:
    p = Path(repo_root) / rel_path
    return p.read_text(encoding="utf-8", errors="replace")


def _write_file_text(repo_root: str, rel_path: str, text: str) -> None:
    p = Path(repo_root) / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def _apply_changes(repo_root: str, changes: Iterable[dict[str, Any]]) -> list[str]:
    changed: list[str] = []
    for ch in changes:
        rel = (ch.get("file") or "").lstrip("/").strip()
        if not rel:
            raise ValueError("LLM change missing file")
        old = ch.get("oldCode") or ""
        new = ch.get("newCode") or ""
        if not old:
            raise ValueError(f"LLM change for {rel!r} missing oldCode")
        src = _read_file_text(repo_root, rel)
        if old not in src:
            raise RuntimeError(f"oldCode not found in {rel}. Refusing to apply unsafe patch.")
        updated = src.replace(old, new, 1)
        _write_file_text(repo_root, rel, updated)
        changed.append(rel)
    return changed


def _unified_diff(before: str, after: str, path: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )


def _build_code_context(repo_root: str, top_chunks: list[dict[str, Any]], *, max_items: int = 3) -> list[dict[str, Any]]:
    ctx: list[dict[str, Any]] = []
    for item in top_chunks[:max_items]:
        meta = item.get("metadata") or {}
        rel = (meta.get("relative_path") or "").strip()
        if not rel:
            continue
        excerpt = item.get("content") or ""
        ctx.append(
            {
                "file": rel,
                "route_hint": meta.get("route_hint", ""),
                "start_line": meta.get("start_line"),
                "end_line": meta.get("end_line"),
                "excerpt": excerpt,
            }
        )
    return ctx


async def create_auto_pr(
    *,
    website_route_url: str,
    project_name: str,
    git_url: str,
    metric: str = "LCP",
    base_branch: Optional[str] = None,
    dry_run: bool = False,
    github_token: Optional[str] = None,
) -> AutoPRResult:
    """
    End-to-end (no LLM, no queue):
      - fetch PSI for the route
      - query Chroma for likely relevant code chunks (requires prior gitUrl indexing run)
      - clone repo locally and apply deterministic "fix packs"
      - open PR via GitHub API (unless dry_run)
    """
    repo = parse_github_repo(git_url)

    gh: GitHubClient | None = None
    if not dry_run:
        gh = GitHubClient(token=(github_token or "").strip() or None)
        if not base_branch:
            base_branch = gh.get_default_branch(repo)

    psi_full = await fetch_pagespeed_insights(website_route_url)
    psi_trimmed = extract_relevant_pagespeed_data(psi_full)

    top_chunks = query_top_chunks(
        website_route_url,
        psi_trimmed,
        collection_name=project_name,
        top_k=5,
    )

    repo_root = clone_repo(git_url)
    try:
        code_ctx = _build_code_context(repo_root, top_chunks)
        if not code_ctx:
            raise RuntimeError(
                "No relevant code context found. Make sure repo was indexed into Chroma (gitUrl path) "
                "for this project name, then retry."
            )

        patches: list[FilePatch] = []
        for item in code_ctx:
            rel = (item.get("file") or "").strip()
            if not rel:
                continue
            try:
                src = _read_file_text(repo_root, rel)
            except Exception:
                continue
            p = choose_and_patch(metric, rel, src)
            if p and p.after != p.before:
                patches.append(p)
                break  # keep minimal: 1 file change by default

        if not patches:
            raise RuntimeError(
                f"No deterministic fixer matched for metric={metric}. "
                "Try a different route, ensure the route maps to a page component, or extend fix packs."
            )

        # Apply patches
        changed_files: list[str] = []
        diffs: list[str] = []
        for p in patches:
            _write_file_text(repo_root, p.file, p.after)
            changed_files.append(p.file)
            diffs.append(_unified_diff(p.before, p.after, p.file))

        full_diff = "\n".join(diffs).strip()
        title = f"Fix {metric} issue on {website_route_url}"
        summary = patches[0].reason if patches else f"Deterministic performance fix for {metric}."
        branch = _safe_branch_name(title)
        pr_url: str | None = None

        if not dry_run:
            if not gh:
                raise RuntimeError("GitHub client not initialized (unexpected).")
            if not base_branch:
                base_branch = gh.get_default_branch(repo)

            base_head = gh.get_branch_head_sha(repo, base_branch)
            gh.create_branch(repo, branch, from_sha=base_head)

            base_commit = gh.get_commit(repo, base_head)
            base_tree_sha = base_commit["tree"]["sha"]

            tree_entries: list[dict[str, Any]] = []
            for rel in changed_files:
                content = _read_file_text(repo_root, rel)
                blob_sha = gh.create_blob(repo, content)
                tree_entries.append(
                    {
                        "path": rel,
                        "mode": "100644",
                        "type": "blob",
                        "sha": blob_sha,
                    }
                )

            new_tree_sha = gh.create_tree(repo, base_tree_sha=base_tree_sha, entries=tree_entries)
            commit_message = title.strip() or f"Fix {metric}"
            new_commit_sha = gh.create_commit(
                repo,
                message=commit_message,
                tree_sha=new_tree_sha,
                parent_sha=base_head,
            )
            gh.update_branch_head(repo, branch, new_sha=new_commit_sha)

            body = summary or "Automated performance fix generated by ShiftAudit."
            pr_url = gh.create_pull_request(
                repo,
                title=title,
                body=body + "\n\n---\n\nGenerated by ShiftAudit Auto PR.",
                head=branch,
                base=base_branch,
            )

        return AutoPRResult(
            title=title,
            summary=summary,
            branch=branch,
            diff=full_diff,
            changed_files=changed_files,
            pr_url=pr_url,
        )
    finally:
        if gh:
            try:
                gh.close()
            except Exception:
                pass
        shutil.rmtree(repo_root, ignore_errors=True)

