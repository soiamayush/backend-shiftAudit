# src/services/html_scraper.py
"""
Scrape a page's HTML and extract performance-relevant fragments:
  - <head> meta/link/script tags
  - Inline <style> blocks
  - <script> tags (inline + src)
  - <img> tags (missing width/height, lazy loading)
  - Large DOM sections
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/115.0.0.0 Safari/537.36"
    ),
}

MAX_HTML_SIZE = 500_000


async def scrape_page_source(url: str) -> str | None:
    """Fetch raw HTML of a page. Returns None on failure."""
    try:
        async with httpx.AsyncClient(
            headers=HEADERS, timeout=20.0, follow_redirects=True
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            ct = resp.headers.get("content-type", "")
            if "html" not in ct:
                return None
            text = resp.text
            if len(text) > MAX_HTML_SIZE:
                text = text[:MAX_HTML_SIZE]
            return text
    except Exception as e:
        logger.warning("Failed to scrape %s: %s", url, e)
        return None


def extract_perf_snippets(html: str, url: str) -> List[Dict[str, Any]]:
    """
    Extract performance-relevant HTML snippets as pseudo-code-chunks
    compatible with the prompt's chunk format.
    """
    snippets: List[Dict[str, Any]] = []
    parsed = urlparse(url)
    page_path = parsed.path or "/"

    # 1. <head> section — render-blocking resources
    head_m = re.search(r"<head[^>]*>(.*?)</head>", html, re.DOTALL | re.IGNORECASE)
    if head_m:
        head_content = head_m.group(1)
        # Extract render-blocking stylesheets and scripts
        blocking_tags = re.findall(
            r'(<link[^>]+rel=["\']stylesheet["\'][^>]*>|'
            r'<script[^>]+src=["\'][^"\']+["\'][^>]*>\s*</script>)',
            head_content,
            re.IGNORECASE,
        )
        if blocking_tags:
            content = "\n".join(blocking_tags[:15])
            snippets.append(_make_snippet(
                content, f"{page_path} (HTML <head>)", 1, len(blocking_tags),
                "Head resources (stylesheets, scripts)"
            ))

    # 2. Inline <style> blocks
    styles = re.findall(r"<style[^>]*>(.*?)</style>", html, re.DOTALL | re.IGNORECASE)
    if styles:
        combined = "\n\n".join(s.strip()[:500] for s in styles[:3])
        if combined.strip():
            snippets.append(_make_snippet(
                combined, f"{page_path} (inline CSS)", 1, combined.count("\n") + 1,
                "Inline styles"
            ))

    # 3. Images — especially those missing width/height or lazy loading
    images = re.findall(r"<img[^>]*>", html, re.IGNORECASE)
    perf_images = []
    for img in images[:20]:
        missing_dims = not re.search(r'\bwidth\s*=', img) or not re.search(r'\bheight\s*=', img)
        missing_lazy = not re.search(r'loading\s*=\s*["\']lazy["\']', img, re.IGNORECASE)
        if missing_dims or missing_lazy:
            perf_images.append(img)
    if perf_images:
        content = "\n".join(perf_images[:10])
        snippets.append(_make_snippet(
            content, f"{page_path} (images)", 1, len(perf_images),
            "Images missing width/height or lazy loading"
        ))

    # 4. Inline <script> blocks (potential TBT impact)
    inline_scripts = re.findall(
        r"<script(?:\s[^>]*)?>(.+?)</script>",
        html,
        re.DOTALL | re.IGNORECASE,
    )
    # Filter out tiny scripts and JSON-LD
    big_scripts = [
        s.strip()[:600]
        for s in inline_scripts
        if len(s.strip()) > 100 and '"@type"' not in s[:50]
    ]
    if big_scripts:
        content = "\n\n// --- next inline script ---\n\n".join(big_scripts[:3])
        snippets.append(_make_snippet(
            content, f"{page_path} (inline JS)", 1, content.count("\n") + 1,
            "Inline scripts (may block main thread)"
        ))

    # 5. External script tags (for async/defer analysis)
    ext_scripts = re.findall(
        r'<script[^>]+src=["\']([^"\']+)["\'][^>]*>',
        html,
        re.IGNORECASE,
    )
    if ext_scripts:
        tag_lines = []
        for src in ext_scripts[:15]:
            original = re.search(
                rf'<script[^>]+src=["\']' + re.escape(src) + r'["\'][^>]*>\s*</script>',
                html,
                re.IGNORECASE,
            )
            if original:
                tag_lines.append(original.group(0))
            else:
                tag_lines.append(f'<script src="{src}"></script>')
        content = "\n".join(tag_lines)
        snippets.append(_make_snippet(
            content, f"{page_path} (external scripts)", 1, len(tag_lines),
            "External scripts (check async/defer)"
        ))

    return snippets[:6]


def _make_snippet(
    content: str, path: str, start: int, end: int, description: str
) -> Dict[str, Any]:
    return {
        "id": f"scraped-{path}-{start}",
        "content": content,
        "metadata": {
            "relative_path": path,
            "start_line": start,
            "end_line": end,
            "description": description,
        },
        "distance": 0.0,
    }
