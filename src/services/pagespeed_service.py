# src/services/pagespeed_service.py

import asyncio
import os
import httpx
from urllib.parse import quote

from utils.analysis_logging import analysis_log

PAGE_SPEED_API_KEY = os.getenv("PAGE_SPEED_API_KEY")
PSI_MAX_RETRIES = 2
PSI_RETRY_DELAY = 5


def _redact_psi_url_for_logs(endpoint: str) -> str:
    if "key=" in endpoint:
        return endpoint.split("key=")[0] + "key=***"
    return endpoint


async def _fetch_psi_once(url: str, project_id: str = "") -> dict:
    """Single attempt to fetch PageSpeed data."""
    if not PAGE_SPEED_API_KEY:
        raise RuntimeError("PAGE_SPEED_API_KEY not set")

    encoded_url = quote(url, safe="")
    endpoint = (
        "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
        f"?url={encoded_url}"
        "&category=performance"
        f"&key={PAGE_SPEED_API_KEY}"
    )

    analysis_log(project_id, "PSI GET %s", _redact_psi_url_for_logs(endpoint))

    async with httpx.AsyncClient() as client:
        resp = await client.get(endpoint, timeout=120.0)
        try:
            data = resp.json()
        except Exception:
            resp.raise_for_status()
            raise

        if resp.status_code >= 400:
            err = data.get("error") or {}
            msg = err.get("message", resp.text[:500])
            raise RuntimeError(
                f"PageSpeed HTTP {resp.status_code}: {msg} "
                "(check PAGE_SPEED_API_KEY in Google Cloud: enable PageSpeed Insights API, "
                "and use a key allowed for server-side calls — not browser-only referrer restriction.)"
            )

        resp.raise_for_status()

    err = data.get("error")
    if err:
        msg = err.get("message", str(err))
        code = err.get("code", "")
        raise RuntimeError(f"PageSpeed API error in body: {code} {msg}")

    if not data.get("lighthouseResult"):
        le = data.get("loadingExperience") or data.get("originLoadingExperience") or {}
        metrics = le.get("metrics", {})

        def _crux(key: str) -> str | None:
            m = metrics.get(key, {})
            p75 = m.get("percentile")
            return f"{p75} ms" if p75 is not None else None

        fcp = _crux("FIRST_CONTENTFUL_PAINT_MS")
        lcp = _crux("LARGEST_CONTENTFUL_PAINT_MS")
        cls_val = metrics.get("CUMULATIVE_LAYOUT_SHIFT_SCORE", {}).get("percentile")
        cls = f"{cls_val / 100:.2f}" if cls_val is not None else None
        inp = _crux("INTERACTION_TO_NEXT_PAINT")

        if not any([fcp, lcp, cls, inp]):
            raise RuntimeError(
                "PageSpeed response missing lighthouseResult and no CrUX data "
                "(quota, blocked URL, or API restriction). "
                f"Keys in response: {list(data.keys())}"
            )

        analysis_log(project_id, "PSI: no lighthouseResult for %r; using CrUX data", url)
        return {
            "_crux_only": True,
            "id": data.get("id", url),
            "loadingExperience": le,
            "_crux_metrics": {"FCP": fcp, "LCP": lcp, "CLS": cls, "TBT": inp},
        }

    return data


async def fetch_pagespeed_insights(url: str, project_id: str = "") -> dict:
    """Fetch PSI data with automatic retry on transient HTTP 500 / timeout errors."""
    last_error: Exception | None = None
    for attempt in range(PSI_MAX_RETRIES + 1):
        try:
            return await _fetch_psi_once(url, project_id)
        except RuntimeError as e:
            last_error = e
            err_str = str(e)
            is_retryable = (
                "HTTP 500" in err_str
                or "PROTOCOL_TIMEOUT" in err_str
                or "Unable to process" in err_str
            )
            if is_retryable and attempt < PSI_MAX_RETRIES:
                wait = PSI_RETRY_DELAY * (attempt + 1)
                analysis_log(
                    project_id,
                    "PSI attempt %d/%d failed for %r, retrying in %ds: %s",
                    attempt + 1,
                    PSI_MAX_RETRIES + 1,
                    url,
                    wait,
                    e,
                )
                await asyncio.sleep(wait)
                continue
            raise
    raise last_error  # type: ignore[misc]
