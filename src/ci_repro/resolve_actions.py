"""Pin every `uses:` step in a job to an exact commit SHA of the action repo."""
from __future__ import annotations

from dataclasses import dataclass

from .github_api import GitHubClient
from .workflow import Job


@dataclass(frozen=True)
class PinnedAction:
    uses: str
    owner: str
    repo: str
    ref: str
    sha: str
    subpath: str | None = None


def _split_uses(uses: str) -> tuple[str, str, str, str | None]:
    """Split 'owner/repo/sub/path@ref' into (owner, repo, ref, subpath)."""
    if "@" not in uses:
        raise ValueError(f"Action ref has no @version: {uses!r}")
    path_part, ref = uses.rsplit("@", 1)
    parts = path_part.split("/")
    if len(parts) < 2:
        raise ValueError(f"Cannot parse action reference: {uses!r}")
    owner, repo = parts[0], parts[1]
    subpath = "/".join(parts[2:]) if len(parts) > 2 else None
    return owner, repo, ref, subpath


def resolve_job_actions(client: GitHubClient, job: Job) -> list[PinnedAction]:
    pinned: list[PinnedAction] = []
    seen: set[str] = set()
    for step in job.steps:
        if not step.uses or step.uses in seen:
            continue
        seen.add(step.uses)
        # Local actions (./.github/actions/foo) and docker://-style uses
        # aren't hosted on a resolvable owner/repo ref; skip them.
        if step.uses.startswith("./") or step.uses.startswith("docker://"):
            continue
        owner, repo, ref, subpath = _split_uses(step.uses)
        sha = client.resolve_ref_to_sha(owner, repo, ref)
        pinned.append(
            PinnedAction(uses=step.uses, owner=owner, repo=repo, ref=ref, sha=sha, subpath=subpath)
        )
    return pinned
