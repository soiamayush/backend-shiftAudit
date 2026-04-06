# src/services/code_analyzer/extract_relevant_files.py

from pathlib import Path
from typing import List, Optional
from pydantic import BaseModel

CODE_EXTS = {
    ".js", ".ts", ".jsx", ".tsx",
    ".css", ".scss", ".sass", ".less",
    ".html", ".vue", ".svelte", ".astro",
}

IGNORE_DIRS = {
    "node_modules", ".git", ".next", ".nuxt", "dist", "build",
    ".cache", "coverage", "__pycache__", ".turbo", ".vercel",
    "vendor", "public", "static",
}

PERF_RELEVANT_DIRS = {
    "pages", "app", "src", "lib", "utils", "hooks",
    "components", "layouts", "views", "routes", "api",
    "styles", "css", "middleware", "server", "services",
}

MAX_FILE_SIZE = 100_000  # 100 KB
MAX_FILES = 80


class FileMeta(BaseModel):
    file_path: str
    relative_path: str
    ext: str
    size_bytes: int
    line_count: int
    import_count: int
    dynamic_import_count: int
    route_hint: Optional[str]


def _is_under_relevant_dir(rel: str) -> bool:
    parts = rel.split("/")
    return any(p in PERF_RELEVANT_DIRS for p in parts[:3])


def _route_hint_from_path(rel: str, ext: str) -> Optional[str]:
    """
    Derive a route hint from framework-specific directory conventions:
      - Next.js Pages Router: pages/, src/pages/
      - Next.js App Router:   app/, src/app/
      - Remix:                app/routes/
      - SvelteKit:            src/routes/
      - Astro:                src/pages/  (same as Next.js pages)
    """
    # Remix: app/routes/about.tsx -> /about, app/routes/_index.tsx -> /
    if rel.startswith("app/routes/"):
        route = rel.removeprefix("app/routes/").removesuffix(ext)
        # Remix flat-file convention: dots become slashes
        route = route.replace(".", "/")
        route = route.replace("/_index", "").replace("_index", "")
        # Remove layout/pathless segments (prefixed with _)
        parts = [p for p in route.split("/") if not p.startswith("_")]
        route = "/".join(parts).rstrip("/")
        return "/" + route if route else "/"

    # SvelteKit: src/routes/about/+page.svelte -> /about
    if rel.startswith("src/routes/"):
        route = rel.removeprefix("src/routes/").removesuffix(ext)
        route = route.replace("/+page", "").replace("/+layout", "")
        route = route.replace("+page", "").replace("+layout", "")
        # Remove group segments: (group)/about -> about
        parts = [p for p in route.split("/") if not p.startswith("(")]
        route = "/".join(parts).rstrip("/")
        return "/" + route if route else "/"

    # Next.js / Astro: pages/, src/pages/, app/, src/app/
    prefix = None
    for p in ("src/pages/", "pages/", "src/app/", "app/"):
        if rel.startswith(p):
            prefix = p
            break
    if not prefix:
        return None

    route = rel.removeprefix(prefix).removesuffix(ext)
    route = route.replace("/index", "").replace("/page", "")
    route = route.rstrip("/")
    if route.startswith("_") or route.startswith("("):
        return None
    return "/" + route if route else "/"


def extract_relevant_files(root: str) -> List[FileMeta]:
    root_path = Path(root)
    metas: List[FileMeta] = []

    for path in sorted(root_path.rglob("*")):
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue

        rel = path.relative_to(root_path).as_posix()
        ext = path.suffix.lower()

        if ext not in CODE_EXTS:
            continue

        if not _is_under_relevant_dir(rel):
            continue

        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size > MAX_FILE_SIZE or stat.st_size == 0:
            continue

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        lines = text.splitlines()

        metas.append(FileMeta(
            file_path=str(path),
            relative_path=rel,
            ext=ext,
            size_bytes=stat.st_size,
            line_count=len(lines),
            import_count=text.count("import "),
            dynamic_import_count=text.count("import("),
            route_hint=_route_hint_from_path(rel, ext),
        ))

        if len(metas) >= MAX_FILES:
            break

    return metas
