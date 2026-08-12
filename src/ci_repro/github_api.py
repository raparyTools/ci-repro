"""Thin wrapper around the GitHub REST API endpoints ci-repro needs.

Unauthenticated calls work for public repositories but are capped at 60
requests/hour. Set GITHUB_TOKEN to raise that to 5000/hour.
"""
from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass
from typing import Any

import requests

API_ROOT = "https://api.github.com"

_RUN_URL_RE = re.compile(
    r"github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/actions/runs/(?P<run_id>\d+)"
    r"(?:/job/(?P<job_id>\d+))?"
)


class GitHubApiError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class RunRef:
    owner: str
    repo: str
    run_id: str
    job_id: str | None = None

    @property
    def full_repo(self) -> str:
        return f"{self.owner}/{self.repo}"


def parse_run_url(url: str) -> RunRef:
    """Parse a GitHub Actions run URL into its owner/repo/run_id parts.

    Accepts both the run URL (.../actions/runs/123) and a specific job
    within it (.../actions/runs/123/job/456).
    """
    match = _RUN_URL_RE.search(url.strip())
    if not match:
        raise ValueError(
            f"Not a recognizable GitHub Actions run URL: {url!r}. "
            "Expected something like "
            "https://github.com/OWNER/REPO/actions/runs/123456789"
        )
    return RunRef(
        owner=match.group("owner"),
        repo=match.group("repo"),
        run_id=match.group("run_id"),
        job_id=match.group("job_id"),
    )


class GitHubClient:
    def __init__(self, token: str | None = None, session: requests.Session | None = None):
        self.token = token or os.environ.get("GITHUB_TOKEN")
        self.session = session or requests.Session()
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ci-repro"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.session.headers.update(headers)

    def _get(self, path: str, **kwargs) -> requests.Response:
        resp = self.session.get(f"{API_ROOT}{path}", **kwargs)
        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            raise GitHubApiError(
                "GitHub API rate limit hit. Set GITHUB_TOKEN to raise the "
                "limit from 60/hr to 5000/hr.",
                status_code=403,
            )
        if resp.status_code == 404:
            raise GitHubApiError(f"Not found: {path}", status_code=404)
        resp.raise_for_status()
        return resp

    def get_run(self, ref: RunRef) -> dict[str, Any]:
        return self._get(f"/repos/{ref.full_repo}/actions/runs/{ref.run_id}").json()

    def get_jobs(self, ref: RunRef) -> list[dict[str, Any]]:
        data = self._get(f"/repos/{ref.full_repo}/actions/runs/{ref.run_id}/jobs").json()
        return data.get("jobs", [])

    def get_job_logs(self, owner: str, repo: str, job_id: str) -> str:
        resp = self._get(f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs")
        return resp.text

    def get_file_at_ref(self, owner: str, repo: str, path: str, ref: str) -> str:
        data = self._get(
            f"/repos/{owner}/{repo}/contents/{path}", params={"ref": ref}
        ).json()
        if data.get("encoding") != "base64":
            raise GitHubApiError(f"Unexpected content encoding for {path}: {data.get('encoding')}")
        return base64.b64decode(data["content"]).decode("utf-8")

    def resolve_ref_to_sha(self, owner: str, repo: str, ref: str) -> str:
        """Resolve a tag/branch/short-sha to a full commit SHA for owner/repo."""
        if re.fullmatch(r"[0-9a-f]{40}", ref):
            return ref
        data = self._get(f"/repos/{owner}/{repo}/commits/{ref}").json()
        return data["sha"]
