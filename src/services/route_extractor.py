# src/services/route_extractor.py

import asyncio
import logging
import os
import httpx
import xmltodict
from typing import List
from urllib.parse import urlparse
from playwright.async_api import async_playwright

from utils.url_normalize import ensure_absolute_url

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/115.0.0.0 Safari/537.36"
    ),
    "Accept": "application/xml, text/html;q=0.9",
}

MAX_ROUTES = int(os.getenv("ROUTE_DISCOVERY_MAX", "8"))

COMMON_PATHS = [
    "/about", "/about-us", "/contact", "/pricing", "/blog",
    "/help", "/faq", "/terms", "/privacy", "/privacy-policy",
    "/features", "/products", "/services", "/docs", "/support",
    "/careers", "/team", "/press", "/api", "/developers",
    # Typical Next.js / app-router style paths
    "/dashboard", "/analyzer", "/login", "/signup", "/signin", "/register",
    "/auth", "/home", "/app",
]


def _normalize_url(url: str) -> str:
    """Strip fragment, query string, and trailing slash for dedup."""
    return url.split("#")[0].split("?")[0].rstrip("/")


def _merge_unique(existing: List[str], new: List[str]) -> List[str]:
    seen = {_normalize_url(u) for u in existing}
    merged = list(existing)
    for u in new:
        norm = _normalize_url(u)
        if norm and norm not in seen:
            seen.add(norm)
            merged.append(norm)
    return merged


async def extract_all_routes(domain: str) -> List[str]:
    """
    Multi-strategy route discovery:
    1. Sitemap (robots.txt → sitemap.xml)
    2. Playwright BFS crawl
    3. Common path probing (HEAD requests)
    Returns up to MAX_ROUTES deduplicated URLs.
    """
    domain = ensure_absolute_url(domain).rstrip("/")

    # Always merge sitemap + crawl + probes so small sitemaps (common on Next.js)
    # do not hide pages that only appear in the HTML graph.
    sitemap_urls = await _try_sitemap(domain)
    crawled = await _crawl_with_playwright(domain)
    routes = _merge_unique(sitemap_urls, crawled)
    probed = await _probe_common_routes(domain)
    routes = _merge_unique(routes, probed)

    if not routes:
        routes = [domain]

    return routes[:MAX_ROUTES]


async def _try_sitemap(domain: str) -> List[str]:
    robots_url = f"{domain}/robots.txt"
    default_sitemap = f"{domain}/sitemap.xml"
    sitemap_urls = [default_sitemap]

    async with httpx.AsyncClient(
        headers=HEADERS, timeout=10.0, follow_redirects=True
    ) as client:
        try:
            r = await client.get(robots_url)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    stripped = line.strip()
                    if stripped.lower().startswith("sitemap:"):
                        sm = stripped.split(":", 1)[1].strip()
                        if sm and sm not in sitemap_urls:
                            sitemap_urls.insert(0, sm)
        except Exception:
            pass

        for sm_url in sitemap_urls:
            try:
                s = await client.get(sm_url)
                if s.status_code != 200:
                    continue
                ct = s.headers.get("content-type", "").lower()
                if "xml" not in ct and "<urlset" not in s.text[:500] and "<sitemapindex" not in s.text[:500]:
                    continue
                doc = xmltodict.parse(s.text)
                urls = _parse_sitemap_urls(doc)
                if urls:
                    return urls[:MAX_ROUTES]
            except Exception:
                continue

    return []


def _parse_sitemap_urls(doc: dict) -> List[str]:
    urls: List[str] = []

    urlset = doc.get("urlset")
    if urlset and urlset.get("url"):
        entries = urlset["url"]
        if not isinstance(entries, list):
            entries = [entries]
        for u in entries:
            loc = u.get("loc")
            if loc:
                urls.append(loc)
        return urls

    sitemapindex = doc.get("sitemapindex")
    if sitemapindex and sitemapindex.get("sitemap"):
        entries = sitemapindex["sitemap"]
        if not isinstance(entries, list):
            entries = [entries]
        for sm in entries[:3]:
            loc = sm.get("loc")
            if not loc:
                continue
            try:
                inner_resp = httpx.get(loc, headers=HEADERS, timeout=10.0)
                if inner_resp.status_code != 200:
                    continue
                inner = xmltodict.parse(inner_resp.text)
                inner_urls = _parse_sitemap_urls(inner)
                urls.extend(inner_urls)
                if len(urls) >= MAX_ROUTES:
                    return urls[:MAX_ROUTES]
            except Exception:
                continue

    return urls


async def _crawl_with_playwright(base_url: str) -> List[str]:
    """BFS crawl using Playwright, discovering same-origin links."""
    visited: set[str] = set()
    to_visit = [base_url]
    parsed = urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_extra_http_headers({"User-Agent": HEADERS["User-Agent"]})

            while to_visit and len(visited) < MAX_ROUTES:
                url = to_visit.pop(0)
                norm = _normalize_url(url)
                if norm in visited:
                    continue
                try:
                    await page.goto(url, wait_until="load", timeout=30000)
                    await page.wait_for_timeout(2000)

                    hrefs = await page.eval_on_selector_all(
                        "a[href]",
                        "(els, origin) => els.map(e => e.href).filter(h => h.startsWith(origin))",
                        arg=origin,
                    )
                    for h in hrefs:
                        clean = _normalize_url(h)
                        if (
                            clean
                            and clean not in visited
                            and clean not in to_visit
                            and len(to_visit) < 30
                        ):
                            to_visit.append(clean)
                    visited.add(norm)
                except Exception:
                    visited.add(norm)

            await browser.close()
    except Exception as e:
        logger.warning("Playwright crawl failed: %s", e)
        if _normalize_url(base_url) not in visited:
            visited.add(_normalize_url(base_url))

    return list(visited)


async def _probe_common_routes(base_url: str) -> List[str]:
    """Try common URL paths; keep those that return 200 and don't redirect to homepage."""
    found: List[str] = []

    async with httpx.AsyncClient(
        headers=HEADERS, timeout=8.0, follow_redirects=True
    ) as client:
        try:
            home_resp = await client.head(base_url)
            home_final = _normalize_url(str(home_resp.url))
        except Exception:
            return found

        sem = asyncio.Semaphore(5)

        async def probe(path: str):
            async with sem:
                url = f"{base_url}{path}"
                try:
                    r = await client.head(url)
                    final = _normalize_url(str(r.url))
                    if final != home_final and r.status_code == 200:
                        return final
                except Exception:
                    pass
                return None

        results = await asyncio.gather(*[probe(p) for p in COMMON_PATHS])
        for r in results:
            if r and r not in found:
                found.append(r)

    return found
