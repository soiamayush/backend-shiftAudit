# Build dashboard-shaped insights from Lighthouse/PageSpeed only (when LLM fails).

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Sequence, Tuple

_METRICS = ("FCP", "LCP", "CLS", "TBT")

_KEYWORDS: dict[str, tuple[str, ...]] = {
    "FCP": (
        "first contentful",
        "fcp",
        "render-blocking",
        "stylesheet",
        "css",
        "font",
        "preconnect",
        "critical",
        "server-response",
        "redirect",
    ),
    "LCP": (
        "largest contentful",
        "lcp",
        "preload",
        "image",
        "hero",
        "responsive",
        "offscreen",
        "lazy",
        "text compression",
        "modern image",
    ),
    "CLS": (
        "layout shift",
        "cls",
        "cumulative",
        "dimension",
        "width",
        "height",
        "ad",
        "embed",
        "unsized",
        "layout-shift",
    ),
    "TBT": (
        "blocking",
        "tbt",
        "javascript",
        "main thread",
        "long task",
        "cpu",
        "unused",
        "bootup",
        "third-party",
        "minify",
        "polyfill",
        "bundle",
    ),
}

_GENERIC_TIP: dict[str, str] = {
    "FCP": "Reduce render-blocking CSS and JavaScript and optimize the critical rendering path.",
    "LCP": "Compress and prioritize the LCP image, use a CDN, and consider preloading key resources.",
    "CLS": "Reserve space for images and embeds with explicit dimensions; avoid late-loading content shifts.",
    "TBT": "Reduce JavaScript cost: defer non-critical scripts, code-split, and remove unused code.",
}


def _metric_status(metric: str, display: str | None) -> str:
    if not display or str(display).strip().upper() in ("N/A", "NULL", ""):
        return "Unknown"
    s = str(display).strip().lower()
    num: float | None = None
    m = re.search(r"([\d.]+)", s.replace(",", ""))
    if m:
        try:
            num = float(m.group(1))
        except ValueError:
            num = None
    if metric == "CLS":
        if num is None:
            return "Unknown"
        if "%" in s:
            num = num / 100.0
        if num <= 0.1:
            return "Good"
        if num <= 0.25:
            return "Moderate"
        return "Needs Improvement"
    if metric in ("FCP", "LCP"):
        if num is None:
            return "Unknown"
        if "ms" in s:
            sec = num / 1000.0
        elif num > 45 and "s" not in s:
            sec = num / 1000.0
        else:
            sec = num
        good, mod = (1.8, 3.0) if metric == "FCP" else (2.5, 4.0)
        if sec <= good:
            return "Good"
        if sec <= mod:
            return "Moderate"
        return "Needs Improvement"
    if metric == "TBT":
        if num is None:
            return "Unknown"
        ms = num
        if "s" in s and "ms" not in s:
            ms = num * 1000
        if ms <= 200:
            return "Good"
        if ms <= 600:
            return "Moderate"
        return "Needs Improvement"
    return "Unknown"


def _collect_audits(trimmed: Mapping[str, Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for op in trimmed.get("opportunities") or []:
        if isinstance(op, dict):
            oid = str(op.get("id", ""))
            title = str(op.get("title", "")).strip()
            sav = op.get("savings")
            line = f"{title} ({sav})" if sav else title
            if line:
                out.append((oid, line))
    for fa in trimmed.get("failingAudits") or []:
        if isinstance(fa, dict):
            oid = str(fa.get("id", ""))
            title = str(fa.get("title", "")).strip()
            dv = fa.get("displayValue")
            line = f"{title} ({dv})" if dv else title
            if line:
                out.append((oid, line))
    seen: set[str] = set()
    unique: List[Tuple[str, str]] = []
    for pair in out:
        if pair[1] not in seen:
            seen.add(pair[1])
            unique.append(pair)
    return unique


def _assign_steps(audits: Sequence[Tuple[str, str]]) -> Dict[str, List[str]]:
    buckets: Dict[str, List[str]] = {m: [] for m in _METRICS}
    for aid, text in audits:
        hay = f"{aid} {text}".lower()
        scores = {m: sum(1 for kw in kws if kw in hay) for m, kws in _KEYWORDS.items()}
        best = max(scores.values())
        if best == 0:
            buckets["TBT"].append(text)
            continue
        for m, c in scores.items():
            if c == best:
                buckets[m].append(text)
    return buckets


def _dedupe_cap(steps: List[str], cap: int = 6) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for s in steps:
        s = s.strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= cap:
            break
    return out


def _psi_tips_lines(metric: str, assigned: Mapping[str, List[str]]) -> List[str]:
    tips = _dedupe_cap(list(assigned.get(metric) or []), cap=8)
    if not tips:
        tips = [_GENERIC_TIP[metric]]
    return tips


def _metrics_worst_first(metrics_block: Mapping[str, Any]) -> List[str]:
    metrics = metrics_block if isinstance(metrics_block, dict) else {}
    ranks: List[Tuple[int, str]] = []
    for m in _METRICS:
        raw = metrics.get(m)
        st = _metric_status(m, str(raw).strip() if raw not in (None, "") else None)
        rank = 2 if st == "Needs Improvement" else 1 if st == "Moderate" else 0
        ranks.append((rank, m))
    ranks.sort(key=lambda x: (-x[0], x[1]))
    return [m for _, m in ranks]


def _comment_block_from_tips(tips: Sequence[str]) -> str:
    return "\n".join(f"// {t}" for t in tips)


def _build_code_changes_from_chunks(
    trimmed: Mapping[str, Any],
    assigned: Mapping[str, List[str]],
    top_chunks: List[Any] | None,
    max_per_metric: int = 3,
) -> Dict[str, List[Dict[str, Any]]]:
    if not top_chunks:
        return {}
    order = _metrics_worst_first(trimmed.get("metrics") or {})
    counts = {m: 0 for m in _METRICS}
    out: Dict[str, List[Dict[str, Any]]] = {m: [] for m in _METRICS}
    seen: set[Tuple[str, int, int]] = set()

    for ch in top_chunks:
        if not isinstance(ch, dict):
            continue
        meta = ch.get("metadata") or {}
        path = str(meta.get("relative_path") or meta.get("path") or "").strip()
        if not path or path == "unknown":
            continue
        try:
            start = int(meta.get("start_line", 1))
            end = int(meta.get("end_line", start))
        except (TypeError, ValueError):
            start, end = 1, 1
        key = (path, start, end)
        if key in seen:
            continue
        seen.add(key)

        chosen: str | None = None
        for m in order:
            if counts[m] < max_per_metric:
                chosen = m
                break
        if not chosen:
            break

        content = (ch.get("content") or "").strip()
        if not content:
            continue
        old_lines = content.split("\n")[:24]
        old_code = "\n".join(old_lines)
        tips = _psi_tips_lines(chosen, assigned)
        new_code = _comment_block_from_tips(tips[:6])

        out[chosen].append(
            {
                "file": path,
                "startLine": start,
                "endLine": end,
                "oldCode": old_code,
                "newCode": new_code,
                "explanation": (
                    f"Lighthouse-aligned actions for {chosen} while AI code rewrites are unavailable. "
                    "Use the commented checklist as a guide; adjust the real source to match your stack."
                ),
            }
        )
        counts[chosen] += 1

    return {k: v for k, v in out.items() if v}


def _build_code_changes_audit_only(
    trimmed: Mapping[str, Any],
    assigned: Mapping[str, List[str]],
) -> Dict[str, List[Dict[str, Any]]]:
    """When there are no indexed chunks, still surface actionable rows from PSI."""
    metrics = trimmed.get("metrics") or {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for m in _METRICS:
        raw = metrics.get(m)
        st = _metric_status(m, str(raw).strip() if raw not in (None, "") else None)
        if st == "Good":
            continue
        tips = _psi_tips_lines(m, assigned)
        out[m] = [
            {
                "file": "(No repo chunk - connect a Git URL and re-run for file-level diffs)",
                "startLine": 1,
                "endLine": 1,
                "oldCode": f"// Review {m}: metrics need improvement",
                "newCode": _comment_block_from_tips(tips),
                "explanation": (
                    f"PageSpeed-only run: prioritized {m} fixes from Lighthouse. "
                    "Linking a repository enables matching suggestions to real files."
                ),
            }
        ]
    return out


def _build_code_changes_general(
    trimmed: Mapping[str, Any],
    assigned: Mapping[str, List[str]],
) -> Dict[str, List[Dict[str, Any]]]:
    """When every vital is Good but we still want non-empty codeChanges for the UI."""
    audits = _collect_audits(trimmed)
    lines = _dedupe_cap([p[1] for p in audits], cap=8)
    if not lines:
        lines = [_GENERIC_TIP[m] for m in _METRICS]
    return {
        "TBT": [
            {
                "file": "(Optional: Lighthouse opportunities)",
                "startLine": 1,
                "endLine": 1,
                "oldCode": "// Metrics look good; you can still ship these improvements.",
                "newCode": _comment_block_from_tips(lines),
                "explanation": (
                    "PageSpeed-only run with no AI rewrites. "
                    "These are remaining Lighthouse opportunities or generic best practices."
                ),
            }
        ]
    }


def build_pagespeed_fallback_insight(
    route: str,
    trimmed: Mapping[str, Any],
    top_chunks: List[Any] | None = None,
) -> Dict[str, Any]:
    metrics = trimmed.get("metrics") or {}
    audits = _collect_audits(trimmed)
    assigned = _assign_steps(audits)
    perf_row: Dict[str, Any] = {}

    for m in _METRICS:
        raw_val = metrics.get(m)
        val = str(raw_val).strip() if raw_val not in (None, "") else "N/A"
        status = _metric_status(m, val if val != "N/A" else None)
        steps = _dedupe_cap(assigned.get(m) or [])
        if not steps:
            steps = [_GENERIC_TIP[m]]
        header = f"Status: {status} (from PageSpeed/Lighthouse)."
        perf_row[m] = {"value": val, "recommendedSteps": [header] + steps}

    code_changes = _build_code_changes_from_chunks(trimmed, assigned, top_chunks)
    if not code_changes:
        code_changes = _build_code_changes_audit_only(trimmed, assigned)
    if not code_changes:
        code_changes = _build_code_changes_general(trimmed, assigned)

    return {"route": route, "performanceData": [perf_row], "codeChanges": code_changes}
