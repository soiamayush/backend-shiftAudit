# src/services/analysis_service.py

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
from prompts.gemini_analysis_prompt import create_gemini_prompt
from services.code_analyzer.orchechtrator import orchestrator
from services.code_analyzer.vector_search import query_top_chunks

_LLM_PROVIDER = os.getenv("LLM_PROVIDER", "bedrock").strip().lower()
_CHUNK_TOP_K = 3 if _LLM_PROVIDER == "bedrock" else 5


async def analyze_website(
    url: str,
    name: str,
    gitUrl: str = None,
    *,
    project_id: str = "",
) -> List[Dict]:
    ensure_analysis_logging()
    pid = project_id

    if gitUrl:
        analysis_log(pid, "code path: cloning/indexing repo %r → collection %r", gitUrl, name)
        orchestrator(gitUrl, name, project_id=pid)
        analysis_log(pid, "code path: clone + chunk + Chroma store finished")

    analysis_log(pid, "step 1/4: extracting routes from %r", url)
    routes = await extract_all_routes(url)
    analysis_log(pid, "step 1/4: routes count=%d routes=%r", len(routes), routes)

    analysis_log(pid, "step 2/4: fetching PageSpeed for each route (concurrency=3)")
    page_data = await run_with_concurrency(
        routes,
        3,
        lambda r: fetch_pagespeed_insights(r, project_id=pid),
        project_id=pid,
        op_label="PageSpeed",
    )
    for i, (route, data) in enumerate(zip(routes, page_data)):
        status = "present" if data else "MISSING"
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

    async def analyze_route(item):
        route, full = item
        analysis_log(pid, "step 3/4: LLM pipeline for route %r", route)

        if not full:
            analysis_log(pid, "step 3/4: skipping %r — no PSI data", route)
            return {
                "route": route,
                "performanceData": [
                    {
                        "FCP": {"value": "N/A", "recommendedSteps": ["No PSI data"]},
                        "LCP": {"value": "N/A", "recommendedSteps": ["No PSI data"]},
                        "CLS": {"value": "N/A", "recommendedSteps": ["No PSI data"]},
                        "TBT": {"value": "N/A", "recommendedSteps": ["No PSI data"]},
                    }
                ],
            }

        try:
            trimmed = extract_relevant_pagespeed_data(full)
            analysis_log(pid, "step 3/4: trimmed PSI for %r keys=%r", route, list(trimmed.keys()) if isinstance(trimmed, dict) else type(trimmed).__name__)

            top_chunks = []
            if gitUrl:
                top_chunks = query_top_chunks(
                    route,
                    trimmed,
                    collection_name=name,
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
            return normalize_analysis_insight_dict(obj)

        except Exception:
            analysis_log_exception(pid, f"step 3/4: route {route!r}")
            return {
                "route": route,
                "performanceData": [
                    {
                        "FCP": {"value": "N/A", "recommendedSteps": ["Internal error"]},
                        "LCP": {"value": "N/A", "recommendedSteps": ["Internal error"]},
                        "CLS": {"value": "N/A", "recommendedSteps": ["Internal error"]},
                        "TBT": {"value": "N/A", "recommendedSteps": ["Internal error"]},
                    }
                ],
            }

    paired = list(zip(routes, page_data))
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
