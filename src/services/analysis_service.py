# src/services/analysis_service.py

import asyncio
import os
from typing import List, Dict

from .pagespeed_service import fetch_pagespeed_insights
from .llm_service import analyze_with_llm
from .route_extractor import extract_all_routes
from .html_scraper import scrape_page_source, extract_perf_snippets
from utils.concurrency import run_with_concurrency
from utils.extract_pagespeed_data import extract_relevant_pagespeed_data
from utils.analysis_logging import (
    analysis_log,
    analysis_log_exception,
    ensure_analysis_logging,
)
from utils.analysis_normalize import normalize_analysis_insight_dict
from utils.llm_json import parse_llm_insight_json
from utils.pagespeed_fallback_insight import build_pagespeed_fallback_insight
from utils.url_normalize import ensure_absolute_url
from utils.redact_errors import redact_secrets_for_client
from utils.chroma_client import chroma_collection_key
from prompts.gemini_analysis_prompt import create_gemini_prompt
from services.code_analyzer.orchechtrator import orchestrator
from services.code_analyzer.vector_search import query_top_chunks

_LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
_CHUNK_TOP_K = 3 if _LLM_PROVIDER == "bedrock" else 5
_PSI_GAP_SEC = float(os.getenv("PSI_REQUEST_GAP_SEC", "0"))
# PSI_MAX_URLS <= 0 means run PageSpeed for every discovered route (no cap). Default 8 matches route discovery cap.
_PSI_MAX_URLS = int(os.getenv("PSI_MAX_URLS", "8"))
_PSI_CIRCUIT_429 = int(os.getenv("PSI_CIRCUIT_429_STREAK", "1"))


def _is_pagespeed_quota_error(err: str) -> bool:
    e = (err or "").lower()
    return "429" in e or "too many requests" in e or "rate limit" in e


async def analyze_website(
    url: str,
    name: str,
    gitUrl: str = None,
    *,
    project_id: str = "",
) -> List[Dict]:
    ensure_analysis_logging()
    pid = project_id
    url = ensure_absolute_url(url)

    coll = chroma_collection_key(name, pid)
    if gitUrl:
        analysis_log(pid, "code path: cloning/indexing repo %r → collection %r", gitUrl, coll)
        orchestrator(gitUrl, coll, project_id=pid)
        analysis_log(pid, "code path: clone + chunk + Chroma store finished")

    analysis_log(pid, "step 1/4: extracting routes from %r", url)
    routes = await extract_all_routes(url)
    analysis_log(pid, "step 1/4: routes count=%d routes=%r", len(routes), routes)

    _psi_route_plan = (
        f"all {len(routes)} routes"
        if _PSI_MAX_URLS <= 0
        else f"up to {min(len(routes), _PSI_MAX_URLS)} of {len(routes)} routes"
    )
    analysis_log(
        pid,
        "step 2/4: PageSpeed sequential gap=%.2fs (%s; circuit opens after %d consecutive 429s)",
        _PSI_GAP_SEC,
        _psi_route_plan,
        _PSI_CIRCUIT_429,
    )

    async def fetch_psi_box(route_url: str) -> dict:
        try:
            payload = await fetch_pagespeed_insights(route_url, project_id=pid)
            return {"ok": True, "payload": payload}
        except Exception as e:
            analysis_log(
                pid,
                "PageSpeed Insights failed for %r: %s: %s",
                route_url,
                type(e).__name__,
                redact_secrets_for_client(str(e)),
            )
            safe = redact_secrets_for_client(f"{type(e).__name__}: {e}")
            return {"ok": False, "error": safe}

    page_boxes: List[dict] = []
    consecutive_quota = 0
    circuit_open = False

    for i, r in enumerate(routes):
        if i > 0 and _PSI_GAP_SEC > 0:
            await asyncio.sleep(_PSI_GAP_SEC)

        if circuit_open:
            page_boxes.append(
                {
                    "ok": False,
                    "error": (
                        "PageSpeed skipped: circuit open after repeated 429s in this run "
                        "(remaining routes not requested)."
                    ),
                }
            )
            continue

        if _PSI_MAX_URLS > 0 and i >= _PSI_MAX_URLS:
            page_boxes.append(
                {
                    "ok": False,
                    "error": (
                        f"PageSpeed skipped: PSI_MAX_URLS={_PSI_MAX_URLS} "
                        f"({len(routes)} routes discovered). Set PSI_MAX_URLS=0 for no cap."
                    ),
                }
            )
            continue

        box = await fetch_psi_box(r)
        if not box.get("ok") and _is_pagespeed_quota_error(str(box.get("error", ""))):
            consecutive_quota += 1
            if consecutive_quota >= _PSI_CIRCUIT_429:
                circuit_open = True
                analysis_log(
                    pid,
                    "PSI circuit breaker: %d consecutive quota errors — stopping further PageSpeed calls",
                    consecutive_quota,
                )
        else:
            consecutive_quota = 0
        page_boxes.append(box)
    for i, (route, box) in enumerate(zip(routes, page_boxes or [])):
        status = "ok" if (isinstance(box, dict) and box.get("ok")) else "FAILED"
        analysis_log(pid, "step 2/4: route[%d] %r → PSI %s", i, route, status)

    # Scrape HTML for routes when no git repo (for code change suggestions)
    scraped_snippets: Dict[str, list] = {}
    if not gitUrl:
        analysis_log(pid, "step 2.5/4: scraping HTML for code snippets (no git repo)")
        for route in routes:
            try:
                html = await scrape_page_source(route)
                if html:
                    snippets = extract_perf_snippets(html, route)
                    if snippets:
                        scraped_snippets[route] = snippets
                        analysis_log(pid, "step 2.5/4: scraped %d snippet(s) from %r", len(snippets), route)
                    else:
                        analysis_log(pid, "step 2.5/4: no perf snippets extracted from %r", route)
                else:
                    analysis_log(pid, "step 2.5/4: could not fetch HTML for %r", route)
            except Exception:
                analysis_log_exception(pid, f"step 2.5/4: scrape failed for {route!r}")

    def _psi_failure_insight(route_url: str, detail: str) -> dict:
        raw = redact_secrets_for_client((detail or "").strip())
        low = raw.lower()
        if "429" in low or "too many requests" in low:
            tip = "PageSpeed rate-limited this API key; metrics not fetched for this run."
        elif "500" in low or "unable to process" in low:
            tip = "PageSpeed returned an error for this URL; metrics not available."
        elif raw:
            tip = raw
            if len(tip) > 160:
                tip = tip[:157] + "…"
        else:
            tip = "No PageSpeed response for this route."
        msg = f"Data not available ({tip})"
        cell = {"value": "N/A", "recommendedSteps": [msg]}
        return {
            "route": route_url,
            "performanceData": [{"FCP": cell, "LCP": cell, "CLS": cell, "TBT": cell}],
        }

    async def analyze_route(item):
        route, box = item
        analysis_log(pid, "step 3/4: LLM pipeline for route %r", route)

        if not isinstance(box, dict) or not box.get("ok"):
            detail = ""
            if isinstance(box, dict) and box.get("error"):
                detail = str(box["error"])
            analysis_log(pid, "step 3/4: skipping %r — PSI request failed", route)
            return normalize_analysis_insight_dict(_psi_failure_insight(route, detail or "No response from Google PageSpeed API."))

        full = box["payload"]
        if not full:
            return normalize_analysis_insight_dict(
                _psi_failure_insight(route, "Empty PageSpeed payload.")
            )

        trimmed: Dict | None = None
        top_chunks: List = []
        try:
            trimmed = extract_relevant_pagespeed_data(full)
            analysis_log(pid, "step 3/4: trimmed PSI for %r keys=%r", route, list(trimmed.keys()) if isinstance(trimmed, dict) else type(trimmed).__name__)

            if gitUrl:
                top_chunks = query_top_chunks(
                    route,
                    trimmed,
                    collection_name=coll,
                    top_k=_CHUNK_TOP_K,
                )
                analysis_log(pid, "step 3/4: vector search returned %d chunk(s)", len(top_chunks))
            elif route in scraped_snippets:
                top_chunks = scraped_snippets[route]
                analysis_log(pid, "step 3/4: using %d scraped HTML snippet(s)", len(top_chunks))

            prompt = create_gemini_prompt(route, trimmed, top_chunks)
            analysis_log(pid, "step 3/4: LLM prompt for %r (%d chars)\n%s", route, len(prompt), prompt)

            raw = await analyze_with_llm(prompt)
            analysis_log(pid, "step 3/4: LLM raw response for %r (%d chars)\n%r", route, len(raw), raw)

            obj = parse_llm_insight_json(raw, route)
            obj["route"] = route
            if obj.get("error"):
                analysis_log(
                    pid,
                    "step 3/4: LLM JSON unusable for %r; using PageSpeed-only fallback",
                    route,
                )
                fb = build_pagespeed_fallback_insight(route, trimmed, top_chunks)
                return normalize_analysis_insight_dict(fb)
            return normalize_analysis_insight_dict(obj)

        except Exception:
            analysis_log_exception(pid, f"step 3/4: route {route!r}")
            t = trimmed
            if t is None and full and isinstance(full, dict):
                try:
                    t = extract_relevant_pagespeed_data(full)
                except Exception:
                    t = None
            if t:
                analysis_log(
                    pid,
                    "step 3/4: PageSpeed-only fallback for %r (LLM unavailable or quota exceeded)",
                    route,
                )
                fb = build_pagespeed_fallback_insight(route, t, top_chunks)
                return normalize_analysis_insight_dict(fb)
            return normalize_analysis_insight_dict(
                _psi_failure_insight(
                    route,
                    "Could not read metrics from the PageSpeed response after an internal error.",
                )
            )

    paired = list(zip(routes, page_boxes))
    results = await run_with_concurrency(
        paired,
        3,
        analyze_route,
        project_id=pid,
        op_label="analyze_route",
    )

    results = [r for r in results if r is not None]
    analysis_log(pid, "step 4/4: all routes done; result count=%d", len(results))
    return results
