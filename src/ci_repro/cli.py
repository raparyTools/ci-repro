from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .bundle import BundleError, build_bundle
from .diagnose import diagnose, format_report
from .github_api import GitHubApiError, GitHubClient, parse_run_url


def _cmd_pull(args: argparse.Namespace) -> int:
    ref = parse_run_url(args.run_url)
    client = GitHubClient()
    try:
        bundle_dir = build_bundle(client, ref, Path.cwd())
    except (GitHubApiError, BundleError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Wrote reproduction bundle to {bundle_dir}/")
    print(f"Run: {bundle_dir}/repro.sh")
    env = json.loads((bundle_dir / "environment.json").read_text())
    for w in env.get("warnings", []):
        print(f"warning: {w}", file=sys.stderr)
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    ref = parse_run_url(args.run_url)
    client = GitHubClient()
    try:
        jobs = client.get_jobs(ref)
        if ref.job_id:
            job_meta = next((j for j in jobs if str(j["id"]) == ref.job_id), None)
        else:
            failed = [j for j in jobs if j.get("conclusion") == "failure"]
            job_meta = failed[0] if failed else (jobs[0] if jobs else None)
        if job_meta is None:
            print("error: could not find a job to diagnose", file=sys.stderr)
            return 1
        raw_log = client.get_job_logs(ref.owner, ref.repo, str(job_meta["id"]))
    except GitHubApiError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    findings = diagnose(raw_log)
    print(f"Job: {job_meta['name']} (conclusion: {job_meta.get('conclusion')})")
    print()
    print(format_report(findings))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    import subprocess

    ref = parse_run_url(args.run_url)
    client = GitHubClient()
    try:
        bundle_dir = build_bundle(client, ref, Path.cwd())
    except (GitHubApiError, BundleError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    script = bundle_dir / "repro.sh"
    print(f"Built bundle at {bundle_dir}/, executing {script}...")
    return subprocess.call([str(script)])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ci-repro", description=__doc__)
    parser.add_argument("--version", action="version", version=f"ci-repro {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pull = sub.add_parser("pull", help="Fetch a run and write the .ci-repro/ bundle (no Docker required)")
    p_pull.add_argument("run_url", help="e.g. https://github.com/OWNER/REPO/actions/runs/123456789")
    p_pull.set_defaults(func=_cmd_pull)

    p_diag = sub.add_parser("diagnose", help="Classify why a run's job failed, from its log, no Docker/LLM required")
    p_diag.add_argument("run_url")
    p_diag.set_defaults(func=_cmd_diagnose)

    p_run = sub.add_parser("run", help="pull + build the Docker image + execute the job's run: steps locally")
    p_run.add_argument("run_url")
    p_run.set_defaults(func=_cmd_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
