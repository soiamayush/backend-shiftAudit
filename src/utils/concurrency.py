# src/utils/concurrency.py
import asyncio
import logging
from typing import Any, Callable, List, Optional

logger = logging.getLogger(__name__)


async def run_with_concurrency(
    items: List[Any],
    concurrency: int,
    fn: Callable[[Any], Any],
    *,
    project_id: str = "",
    op_label: str = "task",
) -> List[Optional[Any]]:
    """
    Fire off at most `concurrency` simultaneous tasks over `items`.
    Returns list of results or None on error (exceptions are logged, not swallowed silently).
    """
    results: List[Optional[Any]] = [None] * len(items)
    sem = asyncio.Semaphore(concurrency)

    async def worker(i: int, item: Any):
        async with sem:
            try:
                results[i] = await fn(item)
            except Exception as e:
                logger.exception("%s[%s] failed for item=%r", op_label, i, item)
                if project_id:
                    try:
                        from utils.analysis_logging import analysis_log

                        analysis_log(
                            project_id,
                            "%s[%s] failed: %s: %s",
                            op_label,
                            i,
                            type(e).__name__,
                            e,
                        )
                    except Exception:
                        pass
                results[i] = None

    await asyncio.gather(*(worker(i, it) for i, it in enumerate(items)))
    return results
