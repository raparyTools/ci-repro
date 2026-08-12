"""Best-effort extraction of environment facts from a raw Actions job log.

GitHub doesn't expose "which exact runner image / tool versions were used"
as structured API data -- the only place that's recorded is free-text inside
the job log (the "Set up job" step, and the setup-* actions' own output).
Log wording has changed across runner versions and isn't a stable contract,
so treat everything here as a best-effort hint, not ground truth -- and say
so in the CLI output rather than presenting it as certain.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_RUNNER_IMAGE_RE = re.compile(r"Runner Image:\s*['\"]?([\w.\-]+)")
_OS_RE = re.compile(r"Operating System\s*\n\s*([^\n]+)")
_IMAGE_VERSION_RE = re.compile(r"Image version:\s*['\"]?([\w.\-]+)")

# setup-node / setup-python / setup-go / setup-java typically echo the
# resolved version once they've picked a toolchain.
_TOOL_VERSION_PATTERNS = {
    "node": re.compile(r"Found in cache @ .*node[\\/](v?[\d.]+)", re.IGNORECASE),
    "node_alt": re.compile(r"Version:\s*(\d+\.\d+\.\d+)\s*\n[^\n]*node", re.IGNORECASE),
    "python": re.compile(r"Successfully setup CPython \(?([\d.]+)\)?", re.IGNORECASE),
    "python_alt": re.compile(r"Installed Python version\s*([\d.]+)", re.IGNORECASE),
    "go": re.compile(r"Setup go version spec ([\d.]+)", re.IGNORECASE),
    "java": re.compile(r"Java Version:\s*([\d.]+)", re.IGNORECASE),
}


@dataclass
class LogFacts:
    runner_image: str | None = None
    os_description: str | None = None
    image_version: str | None = None
    tool_versions: dict[str, str] = field(default_factory=dict)
    step_started_at: dict[str, str] = field(default_factory=dict)


def extract_facts(raw_log: str) -> LogFacts:
    facts = LogFacts()

    m = _RUNNER_IMAGE_RE.search(raw_log)
    if m:
        facts.runner_image = m.group(1)

    m = _OS_RE.search(raw_log)
    if m:
        facts.os_description = m.group(1).strip()

    m = _IMAGE_VERSION_RE.search(raw_log)
    if m:
        facts.image_version = m.group(1)

    for name, pattern in _TOOL_VERSION_PATTERNS.items():
        tool = name.split("_")[0]
        if tool in facts.tool_versions:
            continue
        match = pattern.search(raw_log)
        if match:
            facts.tool_versions[tool] = match.group(1)

    return facts


def strip_timestamps(raw_log: str) -> str:
    """Drop the leading ISO-8601 timestamp GitHub prefixes every log line with."""
    return re.sub(r"^\d{4}-\d{2}-\d{2}T[\d:.]+Z\s", "", raw_log, flags=re.MULTILINE)
