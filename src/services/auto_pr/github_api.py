from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

import httpx


@dataclass(frozen=True)
class GitHubRepo:
    owner: str
    repo: str


def normalize_github_token(raw: str | None) -> str:
    """
    Accepts a raw PAT or common paste mistakes, e.g.:
      GITHUB_TOKEN=ghp_xxx
      export GITHUB_TOKEN=ghp_xxx
 "ghp_xxx"
    GitHub only accepts the token value in Authorization.
    """
    if not raw:
        return ""
    t = raw.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'":
        t = t[1:-1].strip()
    t = re.sub(r"^\s*export\s+", "", t, flags=re.IGNORECASE).strip()
    m = re.match(r"^(?:GITHUB_TOKEN|github_token)\s*=\s*(.+)\s*$", t)
    if m:
        t = m.group(1).strip()
    return t


def parse_github_repo(git_url: str) -> GitHubRepo:
    """
    Supports:
      - https://github.com/owner/repo
      - https://github.com/owner/repo.git
      - git@github.com:owner/repo.git
    """
    u = (git_url or "").strip()
    if not u:
        raise ValueError("gitUrl is empty")

    m = re.match(r"^git@github\.com:([^/]+)/(.+?)(?:\.git)?$", u)
    if m:
        return GitHubRepo(owner=m.group(1), repo=m.group(2))

    m = re.match(r"^https?://github\.com/([^/]+)/(.+?)(?:\.git)?/?$", u)
    if m:
        return GitHubRepo(owner=m.group(1), repo=m.group(2))

    raise ValueError("Only GitHub URLs are supported for auto PR right now.")


class GitHubClient:
    def __init__(self, token: str | None = None, *, api_base: str | None = None):
        self.token = normalize_github_token(token or os.getenv("GITHUB_TOKEN") or "")
        if not self.token:
            raise RuntimeError("Missing GITHUB_TOKEN (needed to create branches/commits/PRs).")
        self.api_base = (api_base or os.getenv("GITHUB_API_BASE") or "https://api.github.com").rstrip("/")
        self._client = httpx.Client(
            base_url=self.api_base,
            timeout=60.0,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ShiftAudit-AutoPR",
            },
        )

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, **kwargs) -> Any:
        r = self._client.get(path, **kwargs)
        r.raise_for_status()
        return r.json()

    def _post(self, path: str, json: Any) -> Any:
        r = self._client.post(path, json=json)
        r.raise_for_status()
        return r.json()

    def _patch(self, path: str, json: Any) -> Any:
        r = self._client.patch(path, json=json)
        r.raise_for_status()
        return r.json()

    def get_default_branch(self, repo: GitHubRepo) -> str:
        data = self._get(f"/repos/{repo.owner}/{repo.repo}")
        return data["default_branch"]

    def get_branch_head_sha(self, repo: GitHubRepo, branch: str) -> str:
        data = self._get(f"/repos/{repo.owner}/{repo.repo}/git/ref/heads/{branch}")
        return data["object"]["sha"]

    def create_branch(self, repo: GitHubRepo, branch: str, *, from_sha: str) -> None:
        self._post(
            f"/repos/{repo.owner}/{repo.repo}/git/refs",
            json={"ref": f"refs/heads/{branch}", "sha": from_sha},
        )

    def get_commit(self, repo: GitHubRepo, sha: str) -> Any:
        return self._get(f"/repos/{repo.owner}/{repo.repo}/git/commits/{sha}")

    def create_blob(self, repo: GitHubRepo, content_utf8: str) -> str:
        b64 = base64.b64encode(content_utf8.encode("utf-8")).decode("ascii")
        data = self._post(
            f"/repos/{repo.owner}/{repo.repo}/git/blobs",
            json={"content": b64, "encoding": "base64"},
        )
        return data["sha"]

    def create_tree(
        self,
        repo: GitHubRepo,
        *,
        base_tree_sha: str,
        entries: Iterable[dict[str, Any]],
    ) -> str:
        data = self._post(
            f"/repos/{repo.owner}/{repo.repo}/git/trees",
            json={"base_tree": base_tree_sha, "tree": list(entries)},
        )
        return data["sha"]

    def create_commit(
        self,
        repo: GitHubRepo,
        *,
        message: str,
        tree_sha: str,
        parent_sha: str,
    ) -> str:
        data = self._post(
            f"/repos/{repo.owner}/{repo.repo}/git/commits",
            json={"message": message, "tree": tree_sha, "parents": [parent_sha]},
        )
        return data["sha"]

    def update_branch_head(self, repo: GitHubRepo, branch: str, *, new_sha: str) -> None:
        self._patch(
            f"/repos/{repo.owner}/{repo.repo}/git/refs/heads/{branch}",
            json={"sha": new_sha, "force": False},
        )

    def create_pull_request(
        self,
        repo: GitHubRepo,
        *,
        title: str,
        body: str,
        head: str,
        base: str,
    ) -> str:
        data = self._post(
            f"/repos/{repo.owner}/{repo.repo}/pulls",
            json={"title": title, "body": body, "head": head, "base": base},
        )
        return data["html_url"]

