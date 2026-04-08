# src/services/pagespeed_service.py

import asyncio
import os
import httpx
from urllib.parse import quote

from utils.analysis_logging import analysis_log
from utils.url_normalize import ensure_absolute_url
from utils.redact_errors import redact_secrets_for_client

# Fail-fast defaults: one request per URL unless you opt in via env (retries add a lot of wall time).
PSI_MAX_RETRIES = int(os.getenv("PSI_MAX_RETRIES", "0"))
PSI_RETRY_DELAY = int(os.getenv("PSI_RETRY_DELAY_SEC", "2"))
PSI_429_EXTRA_ATTEMPTS = int(os.getenv("PSI_429_EXTRA_ATTEMPTS", "0"))
PSI_429_BASE_DELAY = float(os.getenv("PSI_429_BASE_DELAY_SEC", "5"))
PSI_HTTP_TIMEOUT = float(os.getenv("PSI_HTTP_TIMEOUT_SEC", "90"))


def _redact_psi_url_for_logs(endpoint: str) -> str:
    if "key=" in endpoint:
        return endpoint.split("key=")[0] + "key=***"
    return endpoint


def _psi_api_key() -> str:
    return (os.getenv("PAGE_SPEED_API_KEY") or "").strip()


def _is_rate_limited(msg: str) -> bool:
    m = msg.lower()
    return (
        "429" in m
        or "too many requests" in m
        or "resource_exhausted" in m
        or "rate limit" in m
    )


async def _fetch_psi_once(url: str, project_id: str = "") -> dict:
    """Single attempt to fetch PageSpeed data."""
    url = ensure_absolute_url(url)
    key = _psi_api_key()
    if not key:
        raise RuntimeError("PAGE_SPEED_API_KEY not set in environment")

    encoded_url = quote(url, safe="")
    endpoint = (
        "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
        f"?url={encoded_url}"
        "&category=performance"
        f"&key={key}"
    )

    analysis_log(project_id, "PSI GET %s", _redact_psi_url_for_logs(endpoint))

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(endpoint, timeout=PSI_HTTP_TIMEOUT)
    except httpx.HTTPError as e:
        raise RuntimeError(
            redact_secrets_for_client(
                f"PageSpeed network error: {type(e).__name__}: {e}"
            )
        ) from e

    if resp.status_code == 429:
        ra = resp.headers.get("Retry-After", "n/a")
        raise RuntimeError(
            f"PageSpeed HTTP 429: Too Many Requests (retry-after header: {ra}). "
            "Google is rate-limiting this API key; space out runs or wait."
        )

    try:
        data = resp.json()
    except Exception:
        snippet = redact_secrets_for_client((resp.text or "")[:400])
        raise RuntimeError(
            f"PageSpeed HTTP {resp.status_code}: non-JSON response. {snippet}"
        )

    if resp.status_code >= 400:
        err = data.get("error") or {}
        msg = err.get("message", (resp.text or "")[:500])
        msg = redact_secrets_for_client(str(msg))
        hint = ""
        if resp.status_code == 400 and "invalid argument" in msg.lower():
            hint = (
                " This often means the URL must include a scheme, e.g. https://your-domain.com "
                "(bare hostnames are invalid for this API)."
            )
        raise RuntimeError(
            f"PageSpeed HTTP {resp.status_code}: {msg}.{hint} "
            "Also verify PAGE_SPEED_API_KEY and PageSpeed Insights API are enabled in GCP."
        )

    err = data.get("error")
    if err:
        msg = redact_secrets_for_client(str(err.get("message", str(err))))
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
    """
    Fetch PSI with retries. Rate limits (429) get backoff; avoid calling this
    in parallel bursts (caller uses sequential requests + gap).
    """
    rate_hits = 0
    soft_hits = 0
    while True:
        try:
            return await _fetch_psi_once(url, project_id)
        except RuntimeError as e:
            err_str = str(e)
            if PSI_429_EXTRA_ATTEMPTS > 0 and _is_rate_limited(err_str) and rate_hits < PSI_429_EXTRA_ATTEMPTS:
                rate_hits += 1
                wait = min(120.0, PSI_429_BASE_DELAY * (1.4**rate_hits))
                analysis_log(
                    project_id,
                    "PSI rate limited for %r; backoff %.1fs (%d/%d)",
                    url,
                    wait,
                    rate_hits,
                    PSI_429_EXTRA_ATTEMPTS,
                )
                await asyncio.sleep(wait)
                continue
            is_retryable = (
                "HTTP 500" in err_str
                or "PROTOCOL_TIMEOUT" in err_str
                or "Unable to process" in err_str
                or "ReadTimeout" in err_str
                or "Read timeout" in err_str
                or "timeout" in err_str.lower()
            )
            if PSI_MAX_RETRIES > 0 and is_retryable and soft_hits < PSI_MAX_RETRIES:
                soft_hits += 1
                wait = PSI_RETRY_DELAY * soft_hits
                analysis_log(
                    project_id,
                    "PSI transient error for %r, retry in %ds: %s",
                    url,
                    wait,
                    e,
                )
                await asyncio.sleep(wait)
                continue
            raise
