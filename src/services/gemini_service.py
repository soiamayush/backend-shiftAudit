# src/services/gemini_service.py
"""Backward-compatible re-export. Prefer services.llm_service.analyze_with_llm."""

from .llm_service import analyze_with_llm as analyze_with_gemini
