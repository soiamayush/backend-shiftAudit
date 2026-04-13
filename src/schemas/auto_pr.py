from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Literal, Optional


MetricName = Literal["LCP", "FCP", "CLS", "TBT"]


class AutoPullRequestRequest(BaseModel):
    projectId: str
    route: str
    metric: MetricName = "LCP"
    dryRun: bool = False
    baseBranch: Optional[str] = None


class AutoPullRequestResponse(BaseModel):
    ok: bool = True
    dryRun: bool
    title: str
    branch: str
    prUrl: Optional[str] = None
    diff: str = Field(default="", description="Unified diff of applied changes")
    changedFiles: list[str] = Field(default_factory=list)
