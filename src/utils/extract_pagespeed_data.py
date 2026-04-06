# src/utils/extract_pagespeed_data.py

from typing import Any, Dict, List

_KEY_AUDIT_IDS = [
    "render-blocking-resources",
    "unused-javascript",
    "unused-css-rules",
    "unminified-javascript",
    "unminified-css",
    "uses-text-compression",
    "uses-responsive-images",
    "offscreen-images",
    "efficient-animated-content",
    "uses-long-cache-ttl",
    "dom-size",
    "largest-contentful-paint-element",
    "layout-shift-elements",
    "long-tasks",
    "third-party-summary",
    "bootup-time",
    "mainthread-work-breakdown",
    "font-display",
    "uses-rel-preconnect",
    "server-response-time",
    "redirects",
    "uses-http2",
    "legacy-javascript",
]


def extract_relevant_pagespeed_data(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract url, overallScore, metrics, diagnostics, opportunities, and
    failing audits from the full PSI response.
    Falls back to CrUX data when lighthouseResult is absent.
    """
    if data.get("_crux_only"):
        m = data.get("_crux_metrics", {})
        return {
            "url": data.get("id"),
            "overallScore": None,
            "metrics": {
                "FCP": m.get("FCP"),
                "LCP": m.get("LCP"),
                "CLS": m.get("CLS"),
                "TBT": m.get("TBT"),
            },
            "diagnostics": {},
            "opportunities": [],
            "failingAudits": [],
            "_note": "Real-user CrUX data only (synthetic Lighthouse blocked for this site)",
        }

    lr = data.get("lighthouseResult", {})
    audits = lr.get("audits", {})
    performance = lr.get("categories", {}).get("performance", {})
    diagnostics_items = (
        audits.get("diagnostics", {}).get("details", {}).get("items", [{}])
    )
    diagnostics = diagnostics_items[0] if diagnostics_items else {}

    opp_refs = [
        r
        for r in performance.get("auditRefs", [])
        if r.get("group") == "load-opportunities"
    ]
    opportunities: List[Dict[str, Any]] = []
    for ref in opp_refs:
        audit_id = ref.get("id", "")
        audit = audits.get(audit_id, {})
        score = audit.get("score")
        if score is not None and score < 1.0:
            opportunities.append(
                {
                    "id": audit_id,
                    "title": audit.get("title", ""),
                    "savings": audit.get("displayValue", ""),
                }
            )

    failing_audits: List[Dict[str, Any]] = []
    for audit_id in _KEY_AUDIT_IDS:
        audit = audits.get(audit_id, {})
        score = audit.get("score")
        if score is not None and score < 0.9:
            failing_audits.append(
                {
                    "id": audit_id,
                    "title": audit.get("title", ""),
                    "displayValue": audit.get("displayValue"),
                }
            )

    _NOISY_DIAG_KEYS = {"rtt", "throughput", "maxRtt", "maxServerLatency"}
    trimmed_diag = {k: v for k, v in diagnostics.items() if k not in _NOISY_DIAG_KEYS}

    return {
        "url": data.get("id"),
        "overallScore": performance.get("score"),
        "metrics": {
            "FCP": audits.get("first-contentful-paint", {}).get("displayValue"),
            "LCP": audits.get("largest-contentful-paint", {}).get("displayValue"),
            "CLS": audits.get("cumulative-layout-shift", {}).get("displayValue"),
            "TBT": audits.get("total-blocking-time", {}).get("displayValue"),
        },
        "diagnostics": trimmed_diag,
        "opportunities": opportunities,
        "failingAudits": failing_audits,
    }
