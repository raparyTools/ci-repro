"""Parse a workflow YAML file and pick out the job a specific run/job used."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from .matrix import evaluate_if, match_combination, substitute


@dataclass
class Step:
    name: str | None
    uses: str | None = None
    run: str | None = None
    with_: dict[str, Any] = field(default_factory=dict)
    env: dict[str, Any] = field(default_factory=dict)
    shell: str | None = None
    skipped_by_if: str | None = None


@dataclass
class Job:
    key: str
    runs_on: str
    steps: list[Step]
    env: dict[str, Any] = field(default_factory=dict)
    services: dict[str, Any] = field(default_factory=dict)
    matrix_combo: dict[str, Any] = field(default_factory=dict)
    needs: list[str] = field(default_factory=list)


def parse_workflow(yaml_text: str) -> dict[str, Any]:
    data = yaml.safe_load(yaml_text)
    if not isinstance(data, dict) or "jobs" not in data:
        raise ValueError("Workflow file has no top-level 'jobs:' mapping")
    return data


def _normalize_runs_on(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list) and raw:
        return str(raw[0])
    if isinstance(raw, dict):
        # runs-on: { group: ... } or self-hosted label matrices
        return str(raw)
    return "ubuntu-latest"


def select_job(workflow: dict[str, Any], job_key_hint: str, job_display_name: str | None = None) -> Job:
    """Pick the job matching the API job's key/name out of the parsed workflow.

    GitHub's Jobs API gives a human-readable `name` (e.g. "test (3.12)" for
    matrix jobs) that does not always match the YAML job key. We try the key
    first, then fall back to matching the job's own `name:` field, then to
    the only job present if there's just one.
    """
    jobs: dict[str, Any] = workflow.get("jobs", {})
    if job_key_hint in jobs:
        raw_job = jobs[job_key_hint]
        key = job_key_hint
    else:
        base_name = (job_display_name or job_key_hint).split(" (")[0].strip()
        match = None
        for k, v in jobs.items():
            if isinstance(v, dict) and v.get("name") == base_name:
                match = (k, v)
                break
            if k == base_name:
                match = (k, v)
                break
        if match is None and len(jobs) == 1:
            match = next(iter(jobs.items()))
        if match is None:
            raise ValueError(
                f"Could not match job {job_display_name or job_key_hint!r} to any "
                f"job in the workflow (available: {list(jobs)})"
            )
        key, raw_job = match

    if "uses" in raw_job:
        raise ValueError(
            f"job {key!r} is a reusable workflow call (uses: {raw_job['uses']!r}), not a "
            "job with its own steps -- ci-repro doesn't follow reusable workflows yet. "
            "Find the actual failing job inside that called workflow and point ci-repro "
            "at it directly."
        )

    strategy = raw_job.get("strategy")
    combo = match_combination(key, strategy, job_display_name or job_key_hint)
    raw_job = substitute(raw_job, combo) if combo else raw_job

    steps = []
    for raw_step in raw_job.get("steps", []) or []:
        if_expr = raw_step.get("if")
        runs = evaluate_if(if_expr, combo)
        steps.append(
            Step(
                name=raw_step.get("name"),
                uses=raw_step.get("uses"),
                run=raw_step.get("run"),
                with_=raw_step.get("with", {}) or {},
                env=raw_step.get("env", {}) or {},
                shell=raw_step.get("shell"),
                skipped_by_if=None if runs else if_expr,
            )
        )

    needs = raw_job.get("needs", [])
    if isinstance(needs, str):
        needs = [needs]

    return Job(
        key=key,
        runs_on=_normalize_runs_on(raw_job.get("runs-on", "ubuntu-latest")),
        steps=steps,
        env=raw_job.get("env", {}) or {},
        services=raw_job.get("services", {}) or {},
        matrix_combo=combo,
        needs=list(needs or []),
    )
