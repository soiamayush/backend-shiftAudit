# src/services/llm_service.py
"""LLM calls: AWS Bedrock (Meta Llama) or Google Gemini, selected by LLM_PROVIDER."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError
from google import genai
from google.genai.types import Schema, Type


def _provider() -> str:
    return os.getenv("LLM_PROVIDER", "bedrock").strip().lower()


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


def _gemini_analyze_sync(prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set (required when LLM_PROVIDER=gemini)")
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash-001"),
        contents=[{"role": "user", "parts": [{"text": prompt}]}],
        config={
            "responseMimeType": "application/json",
            "responseSchema": _gemini_schema(),
        },
    )
    return resp.text or ""


async def analyze_with_llm(prompt: str) -> str:
    """Route analysis prompts to Bedrock Llama or Gemini based on LLM_PROVIDER."""
    p = _provider()
    if p == "bedrock":
        return await asyncio.to_thread(_bedrock_analyze_sync, prompt)
    if p == "gemini":
        return await asyncio.to_thread(_gemini_analyze_sync, prompt)
    raise ValueError(f"Unknown LLM_PROVIDER={p!r}; use 'bedrock' or 'gemini'")
