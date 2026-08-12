"""Inline local composite actions (`uses: ./.github/actions/foo`).

These aren't hosted anywhere resolvable by SHA -- they live in the same repo
at the commit being reproduced, so the only way to reproduce a job that uses
one is to fetch its action.yml and splice its own `runs.steps` into ours.
Only composite actions are inlined (the common case for repo-local actions);
docker:// and javascript actions are left as-is with a note, since running
them requires the actions/runner toolkit we're not reimplementing here.
"""
from __future__ import annotations

from typing import Any

import yaml

from .github_api import GitHubApiError, GitHubClient
from .workflow import Step


def is_local_action(uses: str) -> bool:
    return uses.startswith("./") or uses.startswith(".\\")


def fetch_composite_steps(
    client: GitHubClient, owner: str, repo: str, ref: str, action_path: str, step_with: dict[str, Any]
) -> tuple[list[Step], str | None]:
    """Returns (inlined_steps, warning). warning is set if we couldn't inline."""
    path = action_path.removeprefix("./").removeprefix(".\\")
    for candidate in (f"{path}/action.yml", f"{path}/action.yaml"):
        try:
            text = client.get_file_at_ref(owner, repo, candidate, ref)
            break
        except GitHubApiError:
            text = None
    if text is None:
        return [], f"local action {action_path!r} has no action.yml/action.yaml at {ref[:7]}"

    action_def = yaml.safe_load(text)
    runs = action_def.get("runs", {})
    if runs.get("using") != "composite":
        return [], f"local action {action_path!r} uses '{runs.get('using')}', not composite -- can't inline, run it manually"

    inputs_defaults = {k: v.get("default") for k, v in (action_def.get("inputs") or {}).items() if isinstance(v, dict)}
    resolved_inputs = {**inputs_defaults, **step_with}

    def sub_inputs(value: str) -> str:
        for key, val in resolved_inputs.items():
            value = value.replace(f"${{{{ inputs.{key} }}}}", str(val))
        return value

    steps: list[Step] = []
    for raw_step in runs.get("steps", []) or []:
        run = raw_step.get("run")
        env = {k: sub_inputs(str(v)) for k, v in (raw_step.get("env", {}) or {}).items()}
        steps.append(
            Step(
                name=raw_step.get("name") or f"[{action_path}] step",
                uses=raw_step.get("uses"),
                run=sub_inputs(run) if run else None,
                with_=raw_step.get("with", {}) or {},
                env=env,
                shell=raw_step.get("shell"),
            )
        )
    return steps, None


def expand_local_actions(
    client: GitHubClient, owner: str, repo: str, ref: str, steps: list[Step]
) -> tuple[list[Step], list[str]]:
    expanded: list[Step] = []
    warnings: list[str] = []
    for step in steps:
        if step.uses and is_local_action(step.uses):
            inlined, warning = fetch_composite_steps(client, owner, repo, ref, step.uses, step.with_)
            if warning:
                warnings.append(warning)
                expanded.append(step)  # keep as a visible placeholder
            else:
                expanded.extend(inlined)
        else:
            expanded.append(step)
    return expanded, warnings
