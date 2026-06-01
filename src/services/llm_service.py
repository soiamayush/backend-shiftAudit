# src/services/llm_service.py
"""LLM calls: Google Gemini (default, Google AI Studio key) or AWS Bedrock (Llama)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError
from google import genai
from google.genai.types import Schema, Type


def _provider() -> str:
    return os.getenv("LLM_PROVIDER", "gemini").strip().lower()


def _resolve_gemini_api_key() -> str:
    """
    Google AI Studio (free tier) keys work with the Gemini API. The GenAI SDK
    commonly documents GOOGLE_API_KEY; we accept aliases for compatibility.
    First non-empty wins.
    """
    for env_name in (
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_GENAI_API_KEY",
    ):
        value = (os.getenv(env_name) or "").strip()
        if value:
            return value
    return ""


def _gemini_models_to_try() -> list[str]:
    primary = (os.getenv("GEMINI_MODEL") or "gemini-3-flash-preview").strip()
    extra = os.getenv("GEMINI_MODEL_FALLBACKS") or ""
    fallbacks = [m.strip() for m in extra.split(",") if m.strip()]
    seen: set[str] = set()
    ordered: list[str] = []
    for m in [primary, *fallbacks]:
        if m and m not in seen:
            seen.add(m)
            ordered.append(m)
    return ordered


def _is_gemini_quota_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg or "quota" in msg


def _is_gemini_model_not_found(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "404" in msg and ("not_found" in msg or "not found" in msg)


def _bedrock_client():
    region = os.getenv("AWS_REGION", "us-east-1")
    kwargs: dict[str, Any] = {"service_name": "bedrock-runtime", "region_name": region}
    key = os.getenv("AWS_ACCESS_KEY_ID")
    secret = os.getenv("AWS_SECRET_ACCESS_KEY")
    if key and secret:
        kwargs["aws_access_key_id"] = key
        kwargs["aws_secret_access_key"] = secret
    return boto3.client(**kwargs)


def _bedrock_analyze_sync(prompt: str) -> str:
    model_id = os.getenv(
        "BEDROCK_MODEL_ID",
        "meta.llama3-8b-instruct-v1:0",
    )
    client = _bedrock_client()
    try:
        resp = client.converse(
            modelId=model_id,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={
                # Llama 3 8B on Bedrock: output cap is 2048; use a margin below the cap.
                "maxTokens": int(os.getenv("BEDROCK_MAX_TOKENS", "2000")),
                "temperature": float(os.getenv("BEDROCK_TEMPERATURE", "0.2")),
            },
        )
    except ClientError as e:
        raise RuntimeError(
            f"Bedrock converse failed (model={model_id}, region={os.getenv('AWS_REGION')}): {e}"
        ) from e

    parts = resp.get("output", {}).get("message", {}).get("content") or []
    out: list[str] = []
    for p in parts:
        if isinstance(p, dict) and "text" in p:
            out.append(p["text"])
    return "".join(out)


def _gemini_schema() -> Schema:
    return {
        "type": Type.OBJECT,
        "properties": {
            "route": {"type": Type.STRING},
            "performanceData": {
                "type": Type.ARRAY,
                "minItems": 1,
                "maxItems": 1,
                "items": {
                    "type": Type.OBJECT,
                    "properties": {
                        metric: {
                            "type": Type.OBJECT,
                            "properties": {
                                "value": {"type": Type.STRING},
                                "recommendedSteps": {
                                    "type": Type.ARRAY,
                                    "items": {"type": Type.STRING},
                                },
                            },
                            "required": ["value", "recommendedSteps"],
                        }
                        for metric in ("FCP", "LCP", "CLS", "TBT")
                    },
                    "required": ["FCP", "LCP", "CLS", "TBT"],
                },
            },
            "codeChanges": {
                "type": Type.OBJECT,
                "properties": {
                    metric: {
                        "type": Type.ARRAY,
                        "items": {
                            "type": Type.OBJECT,
                            "properties": {
                                "file": {"type": Type.STRING},
                                "startLine": {"type": Type.INTEGER},
                                "endLine": {"type": Type.INTEGER},
                                "oldCode": {"type": Type.STRING},
                                "newCode": {"type": Type.STRING},
                                "explanation": {"type": Type.STRING},
                            },
                            "required": [
                                "file",
                                "startLine",
                                "endLine",
                                "oldCode",
                                "newCode",
                                "explanation",
                            ],
                        },
                    }
                    for metric in ("FCP", "LCP", "CLS", "TBT")
                },
                "required": ["FCP", "LCP", "CLS", "TBT"],
            },
        },
        "required": ["route", "performanceData", "codeChanges"],
    }


def _gemini_response_body(resp: Any) -> str:
    parsed = getattr(resp, "parsed", None)
    if isinstance(parsed, dict) and parsed:
        return json.dumps(parsed, ensure_ascii=False)
    text = (resp.text or "").strip()
    if text:
        return text
    raise RuntimeError("Gemini returned empty content (no text/parsed).")


def _gemini_analyze_sync(prompt: str) -> str:
    api_key = _resolve_gemini_api_key()
    if not api_key:
        raise RuntimeError(
            "No Gemini API key set (LLM_PROVIDER=gemini). Add one from Google AI Studio "
            "(https://aistudio.google.com/apikey): set GOOGLE_API_KEY (preferred), or "
            "GEMINI_API_KEY, or GOOGLE_GENAI_API_KEY."
        )
    client = genai.Client(api_key=api_key)
    models = _gemini_models_to_try()
    last_err: BaseException | None = None

    for model in models:
        for attempt in range(4):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "response_schema": _gemini_schema(),
                    },
                )
                return _gemini_response_body(resp)
            except Exception as e:
                last_err = e
                if _is_gemini_model_not_found(e):
                    break
                if _is_gemini_quota_error(e):
                    if attempt < 3:
                        delay = min(45.0, 3.0 * (2**attempt))
                        time.sleep(delay)
                        continue
                    break
                raise RuntimeError(
                    f"Gemini generate_content failed (model={model!r}). "
                    f"Check GOOGLE_API_KEY / model name / permissions. {e}"
                ) from e

    raise RuntimeError(
        f"Gemini unavailable after trying models={models!r}. "
        f"Set GEMINI_MODEL / GEMINI_MODEL_FALLBACKS or wait for quota. Last error: {last_err}"
    ) from last_err


async def analyze_with_llm(prompt: str) -> str:
    """Route analysis prompts to Gemini (default) or Bedrock Llama based on LLM_PROVIDER."""
    p = _provider()
    if p == "gemini":
        return await asyncio.to_thread(_gemini_analyze_sync, prompt)
    if p == "bedrock":
        return await asyncio.to_thread(_bedrock_analyze_sync, prompt)
    raise ValueError(f"Unknown LLM_PROVIDER={p!r}; use 'gemini' or 'bedrock'")


def _gemini_generate_sync(
    prompt: str,
    *,
    response_schema: Schema | None = None,
    response_mime_type: str | None = None,
) -> str:
    api_key = _resolve_gemini_api_key()
    if not api_key:
        raise RuntimeError(
            "No Gemini API key set (LLM_PROVIDER=gemini). Add one from Google AI Studio "
            "(https://aistudio.google.com/apikey): set GOOGLE_API_KEY (preferred), or "
            "GEMINI_API_KEY, or GOOGLE_GENAI_API_KEY."
        )
    client = genai.Client(api_key=api_key)
    models = _gemini_models_to_try()
    last_err: BaseException | None = None

    cfg: dict[str, Any] = {}
    if response_mime_type:
        cfg["response_mime_type"] = response_mime_type
    if response_schema:
        cfg["response_schema"] = response_schema

    for model in models:
        for attempt in range(4):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=cfg or None,
                )
                return _gemini_response_body(resp)
            except Exception as e:
                last_err = e
                if _is_gemini_model_not_found(e):
                    break
                if _is_gemini_quota_error(e):
                    if attempt < 3:
                        delay = min(45.0, 3.0 * (2**attempt))
                        time.sleep(delay)
                        continue
                    break
                raise RuntimeError(
                    f"Gemini generate_content failed (model={model!r}). "
                    f"Check GOOGLE_API_KEY / model name / permissions. {e}"
                ) from e

    raise RuntimeError(
        f"Gemini unavailable after trying models={models!r}. "
        f"Set GEMINI_MODEL / GEMINI_MODEL_FALLBACKS or wait for quota. Last error: {last_err}"
    ) from last_err


async def generate_with_llm(
    prompt: str,
    *,
    response_schema: Schema | None = None,
    response_mime_type: str | None = None,
    provider_override: str | None = None,
) -> str:
    """
    Generic LLM generation helper for non-analysis tasks (e.g., code patch generation).
    - Gemini: supports optional JSON schema + mime type
    - Bedrock: schema is ignored (best-effort JSON is still possible via prompt)
    """
    p = (provider_override or _provider()).strip().lower()
    if p == "gemini":
        return await asyncio.to_thread(
            _gemini_generate_sync,
            prompt,
            response_schema=response_schema,
            response_mime_type=response_mime_type,
        )
    if p == "bedrock":
        return await asyncio.to_thread(_bedrock_analyze_sync, prompt)
    raise ValueError(f"Unknown LLM_PROVIDER={p!r}; use 'gemini' or 'bedrock'")
