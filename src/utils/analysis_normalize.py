# Coerce stored or LLM-shaped analysis dicts into AnalysisInsight-compatible payloads.

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

_METRICS = ("FCP", "LCP", "CLS", "TBT")


def _step_to_str(x: Any) -> str:
    if isinstance(x, str):
        return x
    try:
        return json.dumps(x, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(x)


def _default_metric_block() -> Dict[str, Dict[str, Any]]:
    msg = "Incomplete analysis format"
    return {
        m: {"value": "N/A", "recommendedSteps": [msg]} for m in _METRICS
    }


def _normalize_metric_cell(cell: Any) -> Dict[str, Any]:
    if not isinstance(cell, dict):
        return {
            "value": str(cell) if cell is not None else "N/A",
            "recommendedSteps": [],
        }
    val = cell.get("value", "N/A")
    if val is None:
        val = "N/A"
    val = re.sub(r"\s+", " ", str(val)).strip()
    steps = cell.get("recommendedSteps")
    if steps is None:
        steps = cell.get("recommended_steps", [])
    if not isinstance(steps, list):
        steps = [steps] if steps is not None else []
    steps = [_step_to_str(s) for s in steps]
    return {"value": val, "recommendedSteps": steps}


def normalize_analysis_insight_dict(ins: Any) -> Dict[str, Any]:
    if hasattr(ins, "model_dump") and callable(ins.model_dump):
        try:
            ins = ins.model_dump()
        except Exception:
            ins = None
    if not isinstance(ins, dict):
        return {
            "route": "",
            "performanceData": [_default_metric_block()],
            "codeChanges": {},
        }
    route = ins.get("route") or ""
    pd_raw = ins.get("performanceData")
    if pd_raw is None:
        pd_raw = ins.get("performance_data")
    if pd_raw is None:
        blocks: List[Dict[str, Any]] = []
    elif isinstance(pd_raw, dict):
        blocks = [pd_raw]
    elif isinstance(pd_raw, list):
        blocks = [b for b in pd_raw if isinstance(b, dict)]
    else:
        blocks = []

    normalized_blocks: List[Dict[str, Any]] = []
    for entry in blocks:
        nm = {m: _normalize_metric_cell(entry.get(m)) for m in _METRICS}
        normalized_blocks.append(nm)
    if not normalized_blocks:
        normalized_blocks = [_default_metric_block()]

    cc = ins.get("codeChanges")
    if cc is None:
        cc = ins.get("code_changes")
    if not isinstance(cc, dict):
        cc = {}
    out_cc: Dict[str, List[Dict[str, Any]]] = {}
    for fname, items in cc.items():
        key = fname if isinstance(fname, str) else str(fname)
        if not isinstance(items, list):
            continue
        clean_items: List[Dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                clean_items.append(
                    {
                        "file": str(it.get("file", "")),
                        "startLine": int(it.get("startLine", 0)),
                        "endLine": int(it.get("endLine", 0)),
                        "oldCode": str(it.get("oldCode", "")),
                        "newCode": str(it.get("newCode", "")),
                        "explanation": str(it.get("explanation", "")),
                    }
                )
            except (TypeError, ValueError):
                continue
        if clean_items:
            out_cc[key] = clean_items

    return {
        "route": route,
        "performanceData": normalized_blocks,
        "codeChanges": out_cc,
    }


def coerce_analysis_list(raw: Any) -> List[Any]:
    """DB JSON may be a list of insights, a single dict, or null."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        return raw
    return []
