# src/services/code_analyzer/chunk_code.py

import re
from typing import List, Optional
from pydantic import BaseModel
from .extract_relevant_files import FileMeta

SOFT_MAX_LINES = 60
HARD_MAX_LINES = 100
MIN_CHUNK_LINES = 5

# Patterns that mark semantic boundaries in JS/TS/CSS/HTML
_BOUNDARY_PATTERNS = [
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+\w+"),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?class\s+\w+"),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:async\s+)?\("),  # arrow fns
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:React\.)?(?:memo|forwardRef|styled)"),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+\w+\s*:\s*\w+"),  # TS typed const
    re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+\w+"),
    re.compile(r"^\s*@media\b"),
    re.compile(r"^\s*\.\w[\w-]*\s*\{"),  # CSS class
    re.compile(r"^\s*#\w[\w-]*\s*\{"),   # CSS id
    re.compile(r"^\s*(?:export\s+default\s+)"),
    re.compile(r"^\s*(?:describe|it|test)\s*\("),
    re.compile(r"^<template|^<script|^<style"),  # Vue SFC
]


class CodeChunk(BaseModel):
    chunk_id: str
    content: str
    file_path: str
    relative_path: str
    ext: str
    route_hint: Optional[str]
    start_line: int
    end_line: int
    size_bytes: int
    line_count: int
    import_count: int
    dynamic_import_count: int
    tags: List[str]
    perf_metrics: List[str]


_FCP_PATTERNS = [
    re.compile(r"getServerSideProps|getStaticProps", re.IGNORECASE),
    re.compile(r"styled-components|@emotion|css-in-js", re.IGNORECASE),
    re.compile(r"<link[^>]+stylesheet", re.IGNORECASE),
    re.compile(r"@import\s+['\"]"),
    re.compile(r"createGlobalStyle|GlobalStyle"),
    re.compile(r"<style|\.css|\.scss"),
]

_LCP_PATTERNS = [
    re.compile(r"<img\b|<Image\b|<picture\b", re.IGNORECASE),
    re.compile(r"background-image\s*:", re.IGNORECASE),
    re.compile(r"priority\s*[=:]", re.IGNORECASE),
    re.compile(r"hero|banner|splash|jumbotron", re.IGNORECASE),
    re.compile(r"srcSet|srcset|sizes\s*="),
    re.compile(r"preload|fetchpriority", re.IGNORECASE),
]

_CLS_PATTERNS = [
    re.compile(r"useLayoutEffect"),
    re.compile(r"@font-face|font-display", re.IGNORECASE),
    re.compile(r"insertBefore|appendChild|innerHTML", re.IGNORECASE),
    re.compile(r"document\.write"),
    re.compile(r"width\s*:|height\s*:", re.IGNORECASE),
    re.compile(r"aspect-ratio", re.IGNORECASE),
]

_TBT_PATTERNS = [
    re.compile(r"useEffect\s*\("),
    re.compile(r"setTimeout|setInterval|requestAnimationFrame"),
    re.compile(r"addEventListener"),
    re.compile(r"for\s*\(.*;\s*.*<\s*\d{3,}"),  # loops with large counts
    re.compile(r"\.map\(|\.forEach\(|\.reduce\("),
    re.compile(r"import\(.+\)"),  # dynamic imports (code splitting)
    re.compile(r"analytics|gtag|fbq|hotjar|sentry|datadog", re.IGNORECASE),
]


def _detect_perf_metrics(content: str) -> List[str]:
    metrics: List[str] = []
    if any(p.search(content) for p in _FCP_PATTERNS):
        metrics.append("FCP")
    if any(p.search(content) for p in _LCP_PATTERNS):
        metrics.append("LCP")
    if any(p.search(content) for p in _CLS_PATTERNS):
        metrics.append("CLS")
    if any(p.search(content) for p in _TBT_PATTERNS):
        metrics.append("TBT")
    return metrics


def _is_boundary(line: str) -> bool:
    return any(p.match(line) for p in _BOUNDARY_PATTERNS)


def _make_chunk_id(relative_path: str, start: int) -> str:
    safe = re.sub(r"[^\w.-]", "_", relative_path)
    return f"{safe}-L{start}"


def _split_into_semantic_chunks(lines: List[str]) -> List[tuple[int, int]]:
    """
    Split lines into chunks at semantic boundaries (function/class/component defs).
    Each chunk is (start_idx, end_idx) inclusive, 0-based.
    """
    if len(lines) <= SOFT_MAX_LINES:
        return [(0, len(lines) - 1)]

    boundaries = [0]
    for i, line in enumerate(lines):
        if i == 0:
            continue
        if _is_boundary(line):
            boundaries.append(i)

    if not boundaries or boundaries[-1] != 0:
        pass

    ranges: List[tuple[int, int]] = []
    for idx, start in enumerate(boundaries):
        end = (boundaries[idx + 1] - 1) if idx + 1 < len(boundaries) else len(lines) - 1

        if end - start + 1 > HARD_MAX_LINES:
            pos = start
            while pos <= end:
                chunk_end = min(pos + SOFT_MAX_LINES - 1, end)
                ranges.append((pos, chunk_end))
                pos = chunk_end + 1
        else:
            if ranges and (start - ranges[-1][0]) < MIN_CHUNK_LINES:
                ranges[-1] = (ranges[-1][0], end)
            else:
                ranges.append((start, end))

    # Merge small trailing chunks
    merged: List[tuple[int, int]] = []
    for r in ranges:
        if merged and (r[1] - r[0] + 1) < MIN_CHUNK_LINES:
            merged[-1] = (merged[-1][0], r[1])
        else:
            merged.append(r)

    return merged if merged else [(0, len(lines) - 1)]


def chunk_code(files: List[FileMeta]) -> List[CodeChunk]:
    chunks: List[CodeChunk] = []

    for meta in files:
        try:
            text = open(meta.file_path, "r", encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        lines = text.splitlines()
        if not lines:
            continue

        ranges = _split_into_semantic_chunks(lines)

        for start_idx, end_idx in ranges:
            start_line = start_idx + 1
            end_line = end_idx + 1
            content = "\n".join(lines[start_idx : end_idx + 1])

            tags: List[str] = []
            if meta.route_hint:
                tags.append(f"route:{meta.route_hint}")
            tags.append(f"ext:{meta.ext.lstrip('.')}")
            if meta.import_count > 5:
                tags.append("heavy-imports")
            if meta.dynamic_import_count > 0:
                tags.append("code-splitting")

            if "lazy(" in content or "dynamic(" in content:
                tags.append("lazy-loading")
            if "useEffect" in content or "useLayoutEffect" in content:
                tags.append("side-effects")
            if "<img" in content or "<Image" in content:
                tags.append("images")
            if "font" in content.lower():
                tags.append("fonts")
            if "@media" in content:
                tags.append("responsive")

            perf_metrics = _detect_perf_metrics(content)

            chunks.append(CodeChunk(
                chunk_id=_make_chunk_id(meta.relative_path, start_line),
                content=content,
                file_path=meta.file_path,
                relative_path=meta.relative_path,
                ext=meta.ext,
                route_hint=meta.route_hint,
                start_line=start_line,
                end_line=end_line,
                size_bytes=len(content.encode("utf-8")),
                line_count=end_line - start_line + 1,
                import_count=meta.import_count,
                dynamic_import_count=meta.dynamic_import_count,
                tags=tags,
                perf_metrics=perf_metrics,
            ))

    return chunks
