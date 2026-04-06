"""Structured logging for the website analysis pipeline (RQ worker + analyze_website)."""

from __future__ import annotations

import logging
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
ANALYSIS_LOG_PATH: Path = _ROOT / "logs" / "analysis.log"

_LOG = logging.getLogger("sitesync.analysis")


def ensure_analysis_logging() -> None:
    """
    Log to stderr (RQ worker terminal) and to logs/analysis.log so you can
    `tail -f` from any terminal while uvicorn runs elsewhere.
    """
    if _LOG.handlers:
        return
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-5s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)

    _LOG_DIR = _ROOT / "logs"
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(ANALYSIS_LOG_PATH, encoding="utf-8")
    fh.setFormatter(fmt)

    _LOG.addHandler(sh)
    _LOG.addHandler(fh)
    _LOG.setLevel(logging.INFO)
    _LOG.propagate = False


def analysis_log(project_id: str, msg: str, *args: object) -> None:
    """Every line is prefixed with project_id so you can grep one run."""
    pid = project_id or "?"
    _LOG.info("[project_id=%s] " + msg, pid, *args)


def analysis_log_exception(project_id: str, msg: str) -> None:
    """Call from an ``except`` block; logs stack trace with project_id prefix."""
    pid = project_id or "?"
    _LOG.exception("[project_id=%s] %s", pid, msg)
