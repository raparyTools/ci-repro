"""Assemble the .ci-repro/ reproduction bundle for a run."""
from __future__ import annotations

import json
import stat
from dataclasses import asdict
from pathlib import Path

import yaml

from .composite_actions import expand_local_actions
from .dockerfile import UnsafeVersionError, detect_languages, generate_dockerfile
from .github_api import GitHubApiError, GitHubClient, RunRef
from .logs import LogFacts, extract_facts
from .resolve_actions import resolve_job_actions
from .services import generate_compose
from .workflow import Job, parse_workflow, select_job

BUNDLE_DIR = ".ci-repro"
IMAGE_TAG = "ci-repro-local:latest"


class BundleError(RuntimeError):
    """Raised for problems building the bundle that aren't GitHub API errors."""


def _write(path: Path, content: str, executable: bool = False) -> None:
    path.write_text(content)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _select_job_meta(jobs: list[dict], ref: RunRef) -> dict:
    if ref.job_id:
        job_meta = next((j for j in jobs if str(j["id"]) == ref.job_id), None)
        if job_meta is None:
            raise BundleError(f"job id {ref.job_id} not found in this run")
        return job_meta
    if not jobs:
        raise BundleError("this run has no jobs (it may not have started yet)")
    failed = [j for j in jobs if j.get("conclusion") == "failure"]
    return failed[0] if failed else jobs[0]


def build_bundle(client: GitHubClient, ref: RunRef, dest: Path) -> Path:
    run = client.get_run(ref)
    jobs = client.get_jobs(ref)
    job_meta = _select_job_meta(jobs, ref)

    head_sha = run["head_sha"]
    workflow_path = run["path"]
    try:
        yaml_text = client.get_file_at_ref(ref.owner, ref.repo, workflow_path, head_sha)
    except GitHubApiError as e:
        raise BundleError(
            f"could not fetch workflow file {workflow_path} at {head_sha[:7]}: {e}"
        ) from e

    try:
        workflow = parse_workflow(yaml_text)
        job = select_job(workflow, job_key_hint=job_meta["name"], job_display_name=job_meta["name"])
    except (ValueError, yaml.YAMLError) as e:
        raise BundleError(f"could not parse workflow / locate job: {e}") from e

    warnings: list[str] = []

    job.steps, local_action_warnings = expand_local_actions(
        client, ref.owner, ref.repo, head_sha, job.steps
    )
    warnings.extend(local_action_warnings)

    if job.needs:
        artifact_steps = [s for s in job.steps if s.uses and "download-artifact" in s.uses]
        if artifact_steps:
            warnings.append(
                f"this job depends on {job.needs!r} via `needs:` and downloads an artifact "
                "from it -- that artifact only exists inside the original run. Place the "
                "expected files under the workspace yourself before running repro.sh, or "
                "the download-artifact step will fail."
            )

    for step in job.steps:
        if step.skipped_by_if:
            warnings.append(
                f"step {step.name!r} skipped: if: {step.skipped_by_if!r} "
                "evaluated false for this job's matrix combination"
            )

    pinned = resolve_job_actions(client, job)
    languages = detect_languages(job, pinned)

    try:
        raw_log = client.get_job_logs(ref.owner, ref.repo, str(job_meta["id"]))
    except GitHubApiError as e:
        warnings.append(f"could not fetch job log ({e}) -- environment.json will be missing log-derived facts")
        raw_log = ""
    facts = extract_facts(raw_log) if raw_log else LogFacts()

    unsupported_os = None
    if job.runs_on not in ("ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04", "ubuntu-20.04"):
        unsupported_os = job.runs_on
        warnings.append(
            f"runs-on resolved to {job.runs_on!r} -- ci-repro only builds Linux (ubuntu-*) "
            "images today. The generated Dockerfile approximates an Ubuntu environment, which "
            "will NOT reproduce a macOS- or Windows-specific failure."
        )

    try:
        dockerfile_text = generate_dockerfile(job.runs_on, languages)
    except UnsafeVersionError as e:
        raise BundleError(str(e)) from e

    bundle_dir = dest / BUNDLE_DIR
    bundle_dir.mkdir(parents=True, exist_ok=True)

    _write(bundle_dir / "Dockerfile", dockerfile_text)
    _write(
        bundle_dir / "workflow-snapshot.yml",
        yaml.safe_dump({job.key: workflow["jobs"][job.key]}, sort_keys=False),
    )

    compose_path = None
    if job.services:
        compose_text = generate_compose(IMAGE_TAG, job.services)
        _write(bundle_dir / "docker-compose.yml", compose_text)
        compose_path = "docker-compose.yml"

    _write(bundle_dir / "environment.json", json.dumps(
        {
            "run_id": ref.run_id,
            "job_id": job_meta["id"],
            "job_name": job_meta["name"],
            "head_sha": head_sha,
            "runs_on": job.runs_on,
            "unsupported_os": unsupported_os,
            "workflow_path": workflow_path,
            "matrix_combo": job.matrix_combo,
            "needs": job.needs,
            "services": list(job.services.keys()),
            "detected_languages": [asdict(lang) for lang in languages],
            "pinned_actions": [asdict(p) for p in pinned],
            "log_facts": asdict(facts),
            "warnings": warnings,
        },
        indent=2,
    ) + "\n")
    _write(bundle_dir / "run_steps.sh", _run_steps_script(job), executable=True)
    _write(
        bundle_dir / "repro.sh",
        _repro_script(use_compose=compose_path is not None),
        executable=True,
    )
    _write(bundle_dir / "README.md", _bundle_readme(ref, job_meta, facts, warnings))

    return bundle_dir


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _run_steps_script(job: Job) -> str:
    lines = ["#!/usr/bin/env bash", "set -euo pipefail", ""]
    executable_steps = [s for s in job.steps if not s.skipped_by_if]

    if not executable_steps:
        lines.append("echo 'No steps to run for this job (all were skipped or the job has none).'")
        return "\n".join(lines) + "\n"

    for step in executable_steps:
        label = step.name or (step.run.splitlines()[0][:60] if step.run else "step")
        if step.run:
            lines.append(f"echo {_shell_quote('>>> ' + label)}")
            for key, val in step.env.items():
                lines.append(f"export {key}={_shell_quote(str(val))}")
            lines.append(step.run)
            lines.append("")
        elif step.uses:
            note = (
                f">>> [skipped] {label} runs the action {step.uses!r}, which ci-repro "
                "does not execute -- install its equivalent manually if later steps need it"
            )
            lines.append(f"echo {_shell_quote(note)}")
            lines.append("")

    return "\n".join(lines) + "\n"


def _repro_script(use_compose: bool) -> str:
    if use_compose:
        return """#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

docker compose run --rm runner bash /workspace/.ci-repro/run_steps.sh
docker compose down
"""

    return f"""#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

IMAGE_TAG="{IMAGE_TAG}"
docker build -t "$IMAGE_TAG" .

docker run --rm -it \\
    -v "$(pwd)/../:/workspace" \\
    -w /workspace \\
    "$IMAGE_TAG" \\
    bash /workspace/.ci-repro/run_steps.sh
"""


def _bundle_readme(ref: RunRef, job_meta: dict, facts: LogFacts, warnings: list[str]) -> str:
    warnings_section = ""
    if warnings:
        bullet_list = "\n".join(f"- {w}" for w in warnings)
        warnings_section = f"\n## Things to know before you run this\n\n{bullet_list}\n"

    return f"""# ci-repro bundle

Generated for {ref.owner}/{ref.repo} run {ref.run_id}, job "{job_meta['name']}" (id {job_meta['id']}).

Run `./repro.sh` to build the image and re-run this job's `run:` steps locally.
{warnings_section}
## What ci-repro could confirm from the job log

- Runner image: {facts.runner_image or "not found in log (heuristic parser, see logs.py)"}
- OS: {facts.os_description or "not found in log"}
- Tool versions seen in log: {facts.tool_versions or "none matched"}

These are extracted with regexes over free-text log output GitHub doesn't
guarantee the format of, so treat them as hints to sanity-check the generated
Dockerfile against, not as ground truth.
"""
