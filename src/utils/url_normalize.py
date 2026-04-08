"""Normalize user-entered site URLs for HTTP clients and PageSpeed API."""

from __future__ import annotations


def ensure_absolute_url(url: str) -> str:
    """
    PageSpeed and Playwright require a real URL. Bare hosts (example.com) become
    https://example.com. Existing http(s) URLs are left unchanged.
    """
    s = (url or "").strip()
    if not s:
        return s
    low = s.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return s
    if s.startswith("//"):
        return "https:" + s
    return "https://" + s.lstrip("/")
