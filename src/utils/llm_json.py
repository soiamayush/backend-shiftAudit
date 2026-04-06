# Parse LLM replies that mix prose with JSON, or use JS-like object literals in parts of the payload.

from __future__ import annotations

import json
import re
from typing import Any, Dict


def _strip_markdown_json_fence(text: str) -> str:
    s = text.strip()
    if not s.startswith("```"):
        return s
    lines = s.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _repair_body(body: str) -> str:
    """
    Fix the model's most common structural mistake: the metrics dict inside
    performanceData is closed with ] instead of }.

    Broken:   "TBT": {...]}   ]   ],   "codeChanges"
    Fixed:    "TBT": {...]}   }],  "codeChanges"

    The regex targets "]}" (end of last metric value+dict) followed by whitespace
    + "]" (wrong closer for the metrics object) + whitespace + "]," + "codeChanges".
    """
    repaired = re.sub(
        r'(\]\})(\s*)\](\s*\],\s*"codeChanges")',
        r'\1\2}\3',
        body,
        count=1,
    )
    return repaired


def parse_llm_insight_json(raw: str, fallback_route: str) -> Dict[str, Any]:
    """
    Prefer strict JSON of the full object. Attempts in order:
    1. Strict json.loads on the raw body.
    2. Structural repair (insert missing closing brace) then json.loads.
    3. raw_decode to extract just the performanceData array.
    4. Regex extraction of per-metric value + recommendedSteps as last resort.
    """
    first = raw.find("{")
    last = raw.rfind("}")
    body = raw[first : last + 1] if first != -1 and last != -1 else raw
    body = _strip_markdown_json_fence(body)

    # Pass 1 – strict parse
    try:
        obj = json.loads(body)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    # Pass 2 – structural repair then strict parse
    repaired = _repair_body(body)
    if repaired != body:
        try:
            obj = json.loads(repaired)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass

    # Pass 3 – extract only performanceData (usually valid JSON even when rest is broken)
    search_body = repaired if repaired != body else body
    m = re.search(r'"performanceData"\s*:\s*', search_body)
    if m:
        try:
            decoder = json.JSONDecoder()
            perf, _ = decoder.raw_decode(search_body, m.end())
            if isinstance(perf, list):
                return {
                    "route": fallback_route,
                    "performanceData": perf,
                    "codeChanges": {},
                }
        except json.JSONDecodeError:
            pass

    # Pass 4 – last resort: pull value + recommendedSteps per metric via regex.
    result_metrics: Dict[str, Any] = {}
    for metric in ("FCP", "LCP", "CLS", "TBT"):
        # Match the full metric block: "FCP": {"value": "...", "recommendedSteps": [...]}
        block_m = re.search(
            rf'"{metric}"\s*:\s*(\{{[^{{}}]*\}})',
            body,
            re.DOTALL,
        )
        if block_m:
            try:
                result_metrics[metric] = json.loads(block_m.group(1))
                continue
            except json.JSONDecodeError:
                pass
        # Fallback: grab at least the value string
        val_m = re.search(rf'"{metric}"\s*:\s*\{{"value"\s*:\s*"([^"]+)"', body)
        if val_m:
            # Also try to grab recommendedSteps array text
            steps: list[str] = []
            steps_m = re.search(
                rf'"{metric}".*?"recommendedSteps"\s*:\s*(\[[^\]]*\])',
                body,
                re.DOTALL,
            )
            if steps_m:
                try:
                    steps = json.loads(steps_m.group(1))
                except json.JSONDecodeError:
                    pass
            result_metrics[metric] = {
                "value": re.sub(r"\s+", " ", val_m.group(1)).strip(),
                "recommendedSteps": steps,
            }

    if len(result_metrics) >= 2:
        return {
            "route": fallback_route,
            "performanceData": [
                {
                    m: result_metrics.get(m, {"value": "N/A", "recommendedSteps": []})
                    for m in ("FCP", "LCP", "CLS", "TBT")
                }
            ],
            "codeChanges": {},
        }

    return {"route": fallback_route, "error": raw}
