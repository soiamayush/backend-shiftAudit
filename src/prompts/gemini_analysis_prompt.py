# src/prompts/gemini_analysis_prompt.py

import json
import os
from typing import Any, Dict, List


_EXAMPLE_WITH_CODE = json.dumps(
    {
        "route": "https://example.com",
        "performanceData": [
            {
                "FCP": {
                    "value": "1.2 s",
                    "recommendedSteps": [
                        "Status: Moderate;",
                        "Tips: Defer non-critical CSS using media attributes to unblock first paint.",
                        "Tips: Inline critical above-the-fold CSS directly in the HTML <head>.",
                    ],
                },
                "LCP": {
                    "value": "3.1 s",
                    "recommendedSteps": [
                        "Status: Needs Improvement;",
                        "Tips: Preload the hero image with <link rel='preload'>.",
                        "Tips: Serve images in WebP/AVIF with responsive srcset.",
                    ],
                },
                "CLS": {
                    "value": "0.15",
                    "recommendedSteps": [
                        "Status: Moderate;",
                        "Tips: Add explicit width and height to all images to prevent layout shift.",
                    ],
                },
                "TBT": {
                    "value": "450 ms",
                    "recommendedSteps": [
                        "Status: Moderate;",
                        "Tips: Add async or defer to render-blocking scripts.",
                        "Tips: Remove 200 KB of unused JavaScript.",
                    ],
                },
            }
        ],
        "codeChanges": {
            "CLS": [
                {
                    "file": "/ (images)",
                    "startLine": 1,
                    "endLine": 1,
                    "oldCode": '<img src="/hero.jpg">',
                    "newCode": '<img src="/hero.jpg" width="800" height="400" loading="lazy">',
                    "explanation": "Add explicit dimensions and lazy loading to prevent layout shift",
                }
            ],
            "TBT": [
                {
                    "file": "/ (HTML <head>)",
                    "startLine": 1,
                    "endLine": 1,
                    "oldCode": '<script src="/analytics.js"></script>',
                    "newCode": '<script src="/analytics.js" defer></script>',
                    "explanation": "Defer non-critical script to reduce main-thread blocking",
                }
            ],
        },
    },
    indent=2,
)

# 
_EXAMPLE_NO_CODE = json.dumps(
    {
        "route": "https://example.com",
        "performanceData": [
            {
                "FCP": {
                    "value": "0.9 s",
                    "recommendedSteps": [
                        "Status: Good;",
                        "Tips: Consider using a CDN to reduce latency.",
                    ],
                },
                "LCP": {
                    "value": "2.0 s",
                    "recommendedSteps": [
                        "Status: Good;",
                        "Tips: Preload the LCP image for faster rendering.",
                    ],
                },
                "CLS": {
                    "value": "0",
                    "recommendedSteps": [
                        "Status: Good;",
                        "Tips: Continue setting explicit width/height on images and embeds.",
                    ],
                },
                "TBT": {
                    "value": "350 ms",
                    "recommendedSteps": [
                        "Status: Moderate;",
                        "Tips: Break long JavaScript tasks into smaller async chunks.",
                        "Tips: Defer third-party scripts with async/defer.",
                    ],
                },
            }
        ],
        "codeChanges": {},
    },
    indent=2,
)

_SKELETON_EXAMPLE = '{"route":"URL","performanceData":[{"FCP":{"value":"V","recommendedSteps":["Status: ...;","Tips: ..."]},"LCP":{...},"CLS":{...},"TBT":{...}}],"codeChanges":{"METRIC":[{"file":"F","startLine":N,"endLine":N,"oldCode":"O","newCode":"N","explanation":"E"}]}}'


def _provider() -> str:
    return os.getenv("LLM_PROVIDER", "gemini").strip().lower()


def create_gemini_prompt(
    route: str,
    trimmed_data: Dict[str, Any],
    top_chunks: List[Dict[str, Any]],
) -> str:
    is_bedrock = _provider() == "bedrock"
    max_chunk_lines = 15 if is_bedrock else 25

    psi_section = json.dumps(trimmed_data, indent=2)
    has_code = len(top_chunks) > 0

    chunk_lines: List[str] = []
    for idx, chunk in enumerate(top_chunks, start=1):
        meta = chunk["metadata"]
        start = meta.get("start_line", 1)
        end = meta.get("end_line", start)
        path = meta.get("relative_path", "<unknown>")
        content = chunk.get("content", "")
        lines = content.splitlines()
        snippet = "\n".join(
            f"{start + i}: {line}" for i, line in enumerate(lines[:max_chunk_lines])
        )
        truncated = "\n…(truncated)" if len(lines) > max_chunk_lines else ""
        header = f"--- Chunk {idx}: {path} [lines {start}–{end}] ---"
        chunk_lines.append(f"{header}\n{snippet}{truncated}")
    code_section = "\n\n".join(chunk_lines) if chunk_lines else "No source code available."

    if has_code:
        code_instructions = """5. Populate "codeChanges" with concrete fixes based on the source code above.
   - Group changes by the metric they improve (FCP, LCP, CLS, TBT).
   - Each change: { "file": "<path from chunk>", "startLine": N, "endLine": N, "oldCode": "<exact snippet>", "newCode": "<fixed snippet>", "explanation": "<brief reason>" }
   - Reference REAL code from the snippets — do NOT invent filenames or code that isn't shown above.
   - If a metric has no actionable code fix, use an empty array []."""
    else:
        code_instructions = '5. No source code provided. Set "codeChanges" to {}.'

    if is_bedrock:
        example = _SKELETON_EXAMPLE
    elif has_code:
        example = _EXAMPLE_WITH_CODE
    else:
        example = _EXAMPLE_NO_CODE

    prompt = f"""You are a web performance expert. Analyze the PageSpeed data below and return a JSON performance report.

=== PERFORMANCE DATA for "{route}" ===
{psi_section}

=== METRIC THRESHOLDS ===
FCP: Good ≤ 1.8s | Moderate ≤ 3.0s | Needs Improvement > 3.0s
LCP: Good ≤ 2.5s | Moderate ≤ 4.0s | Needs Improvement > 4.0s
CLS: Good ≤ 0.1 | Moderate ≤ 0.25 | Needs Improvement > 0.25
TBT: Good ≤ 200ms | Moderate ≤ 600ms | Needs Improvement > 600ms

=== SOURCE CODE ===
{code_section}

=== INSTRUCTIONS ===
1. Set each metric "value" from the PSI metrics above (same units as Lighthouse: e.g. seconds for FCP/LCP, unitless for CLS where shown, ms for TBT).
2. First recommendedStep for each metric MUST be exactly one of: "Status: Good;", "Status: Moderate;", or "Status: Needs Improvement;" — use the thresholds below.
3. Add 3–5 more recommendedSteps per metric as short, plain sentences (product-quality copy). Write concrete actions (e.g. "Preload the LCP image", "Defer non-critical scripts"). Do NOT prefix lines with "Tips:"; readers should see clean bullets like a performance report.
4. Tie recommendations to numbers from the PSI data. Spend more steps on the weakest metrics.
{code_instructions}

CRITICAL JSON RULES:
- Return ONLY valid JSON. No text before or after.
- Every opening {{ must have a matching closing }}.
- Every opening [ must have a matching closing ].
- codeChanges must map real issues: for each change, oldCode/newCode must be faithful snippets from SOURCE CODE above when code exists; do not invent files not present in chunks.

=== EXAMPLE OUTPUT ===
{example}

Return the JSON for route "{route}":"""

    return prompt
