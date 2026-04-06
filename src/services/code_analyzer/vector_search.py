# src/services/code_analyzer/vector_search.py

import logging
import re
from typing import Any, Dict, List
from urllib.parse import urlparse

from utils.chroma_client import get_collection, sanitize_collection_name

logger = logging.getLogger(__name__)

_METRIC_THRESHOLDS = {
    "FCP": 1.8,
    "LCP": 2.5,
    "CLS": 0.1,
    "TBT": 200,
}


def _parse_metric_value(raw: str) -> float:
    """Extract a numeric value from strings like '1.2 s', '450 ms', '0.15'."""
    m = re.search(r"([\d.]+)", str(raw))
    if not m:
        return 0.0
    val = float(m.group(1))
    raw_lower = str(raw).lower()
    if "ms" in raw_lower:
        pass  # already in ms
    elif "s" in raw_lower:
        val *= 1000  # convert s → ms
    return val


def _identify_worst_metric(psi_data: Dict[str, Any]) -> str | None:
    """Return the metric name that exceeds its threshold by the largest ratio."""
    metrics = psi_data.get("metrics", {})
    worst: str | None = None
    worst_ratio: float = 0.0

    for metric, threshold in _METRIC_THRESHOLDS.items():
        raw = metrics.get(metric, "")
        if not raw:
            continue
        val = _parse_metric_value(raw)
        if metric in ("FCP", "LCP"):
            val_for_compare = val / 1000 if val > 10 else val  # normalize to seconds
        else:
            val_for_compare = val
        ratio = val_for_compare / threshold if threshold else 0
        if ratio > worst_ratio:
            worst_ratio = ratio
            worst = metric

    return worst if worst_ratio > 1.0 else None


def _build_perf_query(route: str, psi_data: Dict[str, Any]) -> str:
    """Build a search query biased toward performance-critical code."""
    metrics = psi_data.get("metrics", {})
    failing = psi_data.get("failingAudits", [])

    parts = [f"Performance-critical code for route {route}."]

    tbt = metrics.get("TBT", "")
    if tbt and "ms" in str(tbt):
        parts.append(f"Total Blocking Time is {tbt} — find heavy JavaScript, long tasks, blocking scripts.")

    lcp = metrics.get("LCP", "")
    if lcp:
        parts.append(f"LCP is {lcp} — find hero images, large renders, server-side rendering code.")

    fcp = metrics.get("FCP", "")
    if fcp:
        parts.append(f"FCP is {fcp} — find render-blocking CSS, critical path code.")

    cls_val = metrics.get("CLS", "")
    if cls_val:
        parts.append(f"CLS is {cls_val} — find layout shift causes, images without dimensions, dynamic DOM.")

    for audit in failing[:5]:
        parts.append(f"Failing audit: {audit.get('title', '')} ({audit.get('displayValue', '')}).")

    return " ".join(parts)


def _route_slug(route: str) -> str:
    """Extract the last meaningful path segment for fuzzy matching."""
    parsed = urlparse(route)
    path = parsed.path.strip("/")
    if not path:
        return ""
    return path.split("/")[-1].lower()


def query_top_chunks(
    route: str,
    psi_data: Dict[str, Any],
    collection_name: str = "sitesync",
    top_k: int = 5,
) -> List[Dict[str, Any]]:
    query_text = _build_perf_query(route, psi_data)

    parsed = urlparse(route)
    route_path = parsed.path or "/"
    if route_path != "/" and route_path.endswith("/"):
        route_path = route_path.rstrip("/")

    safe_name = sanitize_collection_name(collection_name)
    col = get_collection(safe_name)

    try:
        count = col.count()
    except Exception:
        count = 0
    if count == 0:
        logger.warning("Collection '%s' is empty, skipping vector search", safe_name)
        return []

    actual_k = min(top_k, count)
    seen_ids: set[str] = set()
    results: List[Dict[str, Any]] = []

    # --- Pass 1: metric-targeted search (filter by worst metric) ---
    worst = _identify_worst_metric(psi_data)
    if worst:
        try:
            metric_res = col.query(
                query_texts=[query_text],
                n_results=min(actual_k, count),
                include=["documents", "metadatas", "distances"],
                where={"perf_metrics": {"$contains": worst}},
            )
            if metric_res["documents"] and metric_res["documents"][0]:
                for item in _format_results(metric_res):
                    if item["id"] not in seen_ids:
                        seen_ids.add(item["id"])
                        results.append(item)
        except Exception as e:
            logger.debug("Metric-targeted search failed (field may not exist): %s", e)

    # --- Pass 2: route-scoped search ---
    if route_path != "/":
        try:
            res = col.query(
                query_texts=[query_text],
                n_results=actual_k,
                include=["documents", "metadatas", "distances"],
                where={"route_hint": route_path},
            )
            if res["documents"] and res["documents"][0]:
                for item in _format_results(res):
                    if item["id"] not in seen_ids:
                        seen_ids.add(item["id"])
                        results.append(item)
        except Exception:
            pass

    # --- Pass 3: fuzzy route match (slug in route_hint or relative_path) ---
    slug = _route_slug(route)
    if slug and len(results) < actual_k:
        try:
            fuzzy_res = col.query(
                query_texts=[f"code for {slug} page component route"],
                n_results=actual_k,
                include=["documents", "metadatas", "distances"],
            )
            if fuzzy_res["documents"] and fuzzy_res["documents"][0]:
                for item in _format_results(fuzzy_res):
                    meta = item.get("metadata", {})
                    rh = meta.get("route_hint", "").lower()
                    rp = meta.get("relative_path", "").lower()
                    if slug in rh or slug in rp:
                        if item["id"] not in seen_ids:
                            seen_ids.add(item["id"])
                            results.append(item)
        except Exception:
            pass

    # --- Pass 4: global semantic search to fill remaining slots ---
    if len(results) < actual_k:
        try:
            res = col.query(
                query_texts=[query_text],
                n_results=actual_k,
                include=["documents", "metadatas", "distances"],
            )
            if res["documents"] and res["documents"][0]:
                for item in _format_results(res):
                    if item["id"] not in seen_ids:
                        seen_ids.add(item["id"])
                        results.append(item)
        except Exception as e:
            logger.warning("Vector search failed: %s", e)

    return results[:top_k]


def _format_results(res: dict) -> List[Dict[str, Any]]:
    ids = res["ids"][0]
    docs = res["documents"][0]
    metadatas = res["metadatas"][0]
    distances = res["distances"][0]
    return [
        {
            "id": ids[i],
            "content": docs[i],
            "metadata": metadatas[i],
            "distance": distances[i],
        }
        for i in range(len(ids))
    ]
