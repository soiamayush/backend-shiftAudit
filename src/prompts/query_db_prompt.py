# src/prompts/query_db_prompt.py

from typing import Any, Dict


def build_query_db_prompt(route: str, psi_data: Dict[str, Any]) -> str:
    metrics = psi_data.get("metrics", {})
    failing = psi_data.get("failingAudits", [])
    opportunities = psi_data.get("opportunities", [])

    opp_lines = "\n".join(
        f"- {o.get('title', o.get('id', ''))}: {o.get('savings', '')}"
        for o in opportunities
    ) or "(none)"

    failing_lines = "\n".join(
        f"- {a.get('title', a.get('id', ''))}: {a.get('displayValue', '')}"
        for a in failing[:8]
    ) or "(none)"

    return f"""Find code most relevant to web performance on route "{route}".

Metrics:
  FCP: {metrics.get("FCP", "N/A")}
  LCP: {metrics.get("LCP", "N/A")}
  CLS: {metrics.get("CLS", "N/A")}
  TBT: {metrics.get("TBT", "N/A")}

Failing audits:
{failing_lines}

Optimization opportunities:
{opp_lines}

Return chunks responsible for these metrics or that could improve them."""
