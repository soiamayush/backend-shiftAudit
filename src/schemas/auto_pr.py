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
    # Optional: use this PAT for GitHub API when not using server GITHUB_TOKEN
    githubToken: Optional[str] = Field(
        default=None,
        description="Classic GitHub PAT with `repo` scope (recommended); must be a user with push access to gitUrl's repository",
    )


class AutoPullRequestResponse(BaseModel):
    ok: bool = True
    dryRun: bool
    title: str
    branch: str
    prUrl: Optional[str] = None
    diff: str = Field(default="", description="Unified diff of applied changes")
    changedFiles: list[str] = Field(default_factory=list)
