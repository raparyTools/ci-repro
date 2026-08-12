"""Deterministic, non-LLM classification of why a CI job failed.

Pure pattern matching over the log text. No network calls, no model calls --
this has to stay useful to someone with no API key. Every match carries the
evidence line it fired on so the classification is checkable, not a black box.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .logs import strip_timestamps


@dataclass(frozen=True)
class Finding:
    category: str
    evidence: str
    line_no: int


# Ordered: earlier patterns win when multiple match, because they're more
# specific than the generic ones further down.
_RULES: list[tuple[str, re.Pattern]] = [
    ("missing_secret", re.compile(r"(?:secret|token|credential)s? (?:not found|is empty|was not provided)", re.I)),
    ("missing_secret", re.compile(r"Error: (?:Input required and not supplied|.*?is required)", re.I)),
    ("network_failure", re.compile(r"(?:Could not resolve host|Connection (?:timed out|refused)|ETIMEDOUT|ECONNRESET|Temporary failure in name resolution)", re.I)),
    ("timeout", re.compile(r"(?:The (?:job|step|operation) (?:running|has) exceeded the maximum execution time|Error: The operation was canceled|context deadline exceeded)", re.I)),
    ("cache_corruption", re.compile(r"(?:Cache restore failed|Failed to restore cache|tar.*(?:error|unexpected end of file)|Cache service responded with \d+)", re.I)),
    ("dependency_drift", re.compile(r"(?:Could not find a version that satisfies the requirement|version solving failed|peer dep(?:endency)? .* conflict|ERESOLVE unable to resolve dependency tree|No matching version found for)", re.I)),
    ("architecture_mismatch", re.compile(r"(?:exec format error|wrong ELF class|cannot execute binary file|no matching manifest for)", re.I)),
    ("permission_denied", re.compile(r"(?:Permission denied|EACCES|403 Forbidden|refusing to allow an OAuth App)", re.I)),
    ("disk_space", re.compile(r"(?:No space left on device|ENOSPC)", re.I)),
    ("oom_killed", re.compile(r"(?:Killed\b.*(?:signal 9|OOM)|fatal error: out of memory|javascript heap out of memory)", re.I)),
    ("runner_image_change", re.compile(r"(?:This (?:action|command) requires .*? (?:but|which) (?:is|was) not (?:found|installed)|command not found)", re.I)),
    ("flaky_test", re.compile(r"(?:flaky|retry(?:ing)? (?:test|failed)|\bRERUN\b|passed on retry)", re.I)),
    ("race_condition_candidate", re.compile(r"(?:database is locked|deadlock detected|resource temporarily unavailable|EADDRINUSE)", re.I)),
    ("docker_pull_rate_limit", re.compile(r"(?:toomanyrequests|You have reached your (?:pull rate limit|unauthenticated process|pull request limit))", re.I)),
    ("ssl_certificate_error", re.compile(r"(?:certificate verify failed|SSL certificate problem|unable to get local issuer certificate|self[- ]signed certificate)", re.I)),
    ("submodule_checkout_failure", re.compile(r"(?:fatal: clone of .*? into submodule path .*? failed|No url found for submodule path)", re.I)),
    ("segfault", re.compile(r"(?:Segmentation fault|core dumped|SIGSEGV)", re.I)),
    ("windows_file_lock", re.compile(r"The process cannot access the file because it is being used by another process", re.I)),
    ("github_api_rate_limit", re.compile(r"API rate limit exceeded", re.I)),
    ("signature_verification_failed", re.compile(r"(?:gpg: no valid OpenPGP data found|NO_PUBKEY|signature verification failed|EINTEGRITY)", re.I)),
]

_LABELS = {
    "missing_secret": "Missing or empty secret/input",
    "network_failure": "Network failure reaching an external host",
    "timeout": "Step or job exceeded its time limit",
    "cache_corruption": "actions/cache restore failed or produced a corrupt archive",
    "dependency_drift": "Dependency resolution failed (version drift upstream)",
    "architecture_mismatch": "Binary/architecture mismatch (e.g. arm64 vs amd64)",
    "permission_denied": "Permission denied (filesystem or GitHub API scope)",
    "disk_space": "Runner ran out of disk space",
    "oom_killed": "Process was killed, likely out-of-memory",
    "runner_image_change": "A tool the job expects is missing from the runner image",
    "flaky_test": "Signs of test retry/flakiness rather than a deterministic failure",
    "race_condition_candidate": "Signs of a race condition (lock contention, port already in use)",
    "docker_pull_rate_limit": "Hit Docker Hub's anonymous pull rate limit",
    "ssl_certificate_error": "TLS certificate validation failed reaching an external host",
    "submodule_checkout_failure": "A git submodule failed to check out (bad URL, missing access, or stale .gitmodules)",
    "segfault": "A process crashed with a segmentation fault",
    "windows_file_lock": "Windows runner: a file was locked by another process (antivirus scan, unreleased handle)",
    "github_api_rate_limit": "Hit the GitHub API rate limit -- pass a GITHUB_TOKEN with a higher quota",
    "signature_verification_failed": "Package signature/checksum verification failed (compromised mirror, corrupt download, or missing key)",
}


def diagnose(raw_log: str) -> list[Finding]:
    text = strip_timestamps(raw_log)
    lines = text.splitlines()
    findings: list[Finding] = []
    seen_categories: set[str] = set()

    for category, pattern in _RULES:
        for i, line in enumerate(lines, start=1):
            m = pattern.search(line)
            if m:
                findings.append(Finding(category=category, evidence=line.strip()[:300], line_no=i))
                seen_categories.add(category)
                break  # one representative hit per category is enough

    return findings


def label_for(category: str) -> str:
    return _LABELS.get(category, category)


def format_report(findings: list[Finding]) -> str:
    if not findings:
        return (
            "No deterministic pattern matched. This either means the failure "
            "is application-specific (read the log yourself) or the log wording "
            "isn't covered by ci-repro's rule set yet -- PRs welcome."
        )
    lines = ["Candidate causes (most specific match first):", ""]
    for f in findings:
        lines.append(f"  [{f.category}] {label_for(f.category)}")
        lines.append(f"    line {f.line_no}: {f.evidence}")
        lines.append("")
    return "\n".join(lines)
