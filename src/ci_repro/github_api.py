"""Thin wrapper around the GitHub REST API endpoints ci-repro needs.

Unauthenticated calls work for public repositories but are capped at 60
requests/hour, and the job-logs endpoint 403s without auth even for public
repos. Set GITHUB_TOKEN to fix both.

ci-repro never reads another tool's stored credentials on its own -- whoever
runs this may not want it associated with whatever GitHub identity `gh`
happens to be logged in as on this machine, and a tool shouldn't get to make
that call for them. Set CI_REPRO_USE_GH_AUTH=1 to explicitly opt in to
`gh auth token` as a fallback when GITHUB_TOKEN isn't set; without it,
ci-repro just stays unauthenticated and rate-limited.
"""
from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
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


_TRUTHY = {"1", "true", "yes", "on"}


def _env_flag(name: str) -> bool:
    """Parse a boolean env var strictly: only a recognized truthy spelling
    turns it on, everything else (including '0', 'false', 'no', typos) is
    off. `bool(os.environ.get(name))` would get this backwards for exactly
    the values a cautious user would type to mean "no" -- and for an opt-in
    that exists specifically so ci-repro never uses someone's `gh` login
    without clear consent, defaulting an unrecognized value to "on" would be
    the wrong failure mode."""
    return os.environ.get(name, "").strip().lower() in _TRUTHY


def _token_from_gh_cli() -> str | None:
    """Read the token `gh auth login` already stored, for CI_REPRO_USE_GH_AUTH.

    Only ever called when the caller has explicitly opted in (see
    GitHubClient.__init__) -- not a silent default. Whoever's running
    ci-repro might have `gh` logged in as an identity they don't want
    attached to whatever repo they happen to be pointing this at, and a
    printed notice after the fact doesn't fix that; it has to be opt-in.
    """
    try:
        result = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, timeout=5
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    token = result.stdout.strip()
    return token if result.returncode == 0 and token else None


class GitHubClient:
    def __init__(self, token: str | None = None, session: requests.Session | None = None):
        self.token = token or os.environ.get("GITHUB_TOKEN")
        if not self.token and _env_flag("CI_REPRO_USE_GH_AUTH"):
            self.token = _token_from_gh_cli()
            if self.token:
                print(
                    "ci-repro: using the token from `gh auth token` "
                    "(CI_REPRO_USE_GH_AUTH is set).",
                    file=sys.stderr,
                )
        self.session = session or requests.Session()
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ci-repro"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.session.headers.update(headers)

    def _get(self, path: str, **kwargs) -> requests.Response:
        try:
            resp = self.session.get(f"{API_ROOT}{path}", **kwargs)
        except requests.exceptions.RequestException as e:
            raise GitHubApiError(f"Network error calling {path}: {e}") from e

        if resp.status_code == 403:
            if "rate limit" in resp.text.lower():
                reason = "GitHub API rate limit hit"
            elif self.token:
                reason = "Forbidden even with a token set -- it may lack the needed scope"
            else:
                reason = "Forbidden (unauthenticated)"
            raise GitHubApiError(
                f"{reason} calling {path}. Set GITHUB_TOKEN -- some endpoints, "
                "notably job logs, require auth even for public repos. If "
                "you have `gh` logged in and are fine using that identity "
                "for this, set CI_REPRO_USE_GH_AUTH=1 instead of creating a "
                "separate token.",
                status_code=403,
            )
        if resp.status_code == 404:
            raise GitHubApiError(f"Not found: {path}", status_code=404)
        try:
            resp.raise_for_status()
        except requests.exceptions.HTTPError as e:
            raise GitHubApiError(f"GitHub API error calling {path}: {e}", status_code=resp.status_code) from e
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
