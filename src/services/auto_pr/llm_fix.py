from __future__ import annotations

import json
from typing import Any

from google.genai.types import Type

from services.llm_service import generate_with_llm


_FIX_SCHEMA = {
    "type": Type.OBJECT,
    "properties": {
        "title": {"type": Type.STRING},
        "summary": {"type": Type.STRING},
        "changes": {
            "type": Type.ARRAY,
            "minItems": 1,
            "items": {
                "type": Type.OBJECT,
                "properties": {
                    "file": {"type": Type.STRING},
                    "oldCode": {"type": Type.STRING},
                    "newCode": {"type": Type.STRING},
                },
                "required": ["file", "oldCode", "newCode"],
            },
        },
    },
    "required": ["title", "summary", "changes"],
}


async def propose_fix_edits(
    *,
    route: str,
    metric: str,
    issue_context: str,
    code_context: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Ask the LLM for a minimal, safe edit set: string-replace patches scoped to specific files.
    `code_context` should include a few excerpts plus file paths to anchor the patch.
    """
    ctx_json = json.dumps(code_context, ensure_ascii=False)
    prompt = (
        "You are a senior frontend performance engineer.\n"
        "Goal: generate a minimal code change that improves the requested web performance metric.\n\n"
        f"Route: {route}\n"
        f"Metric: {metric}\n"
        f"Issue context (from PageSpeed / audit):\n{issue_context}\n\n"
        "Code context (snippets/excerpts):\n"
        f"{ctx_json}\n\n"
        "Return ONLY valid JSON following this schema:\n"
        '{ "title": "string", "summary": "string", "changes": [ { "file": "string", "oldCode": "string", "newCode": "string" } ] }\n\n'
        "Constraints:\n"
        "- Keep changes minimal (1-2 files if possible).\n"
        "- Use exact file paths as shown in context.\n"
        "- oldCode must be an exact substring found in the file.\n"
        "- Prefer improving LCP for hero images: add next/image priority, set width/height, preload critical image, reduce render-blocking.\n"
    )

    raw = await generate_with_llm(
        prompt,
        response_schema=_FIX_SCHEMA,
        response_mime_type="application/json",
        provider_override="bedrock",
    )

    try:
        obj = json.loads(raw)
    except Exception as e:
        raise RuntimeError(f"LLM returned non-JSON fix payload: {e}. Raw: {raw[:500]!r}") from e
    return obj

