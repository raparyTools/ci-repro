"""Generate a Dockerfile that approximates a GitHub-hosted ubuntu-latest runner.

Strategy: start from a bare ubuntu base matching the runner's Ubuntu release,
then layer in language runtimes by copying them out of the official upstream
images (python:X-slim, node:X-slim, golang:X) rather than reinstalling via
apt/PPAs, which drift from what setup-python/setup-node actually provision.
"""
from __future__ import annotations

from dataclasses import dataclass

from .resolve_actions import PinnedAction
from .workflow import Job

# GitHub's `ubuntu-latest` label has moved Ubuntu versions over time; this is
# necessarily a snapshot, not a live lookup, because GitHub doesn't publish a
# machine-readable "latest -> version" mapping. Update as runner-images
# releases move the default forward -- see actions/runner-images releases.
UBUNTU_LATEST_MAPPING = {
    "ubuntu-latest": "24.04",
    "ubuntu-24.04": "24.04",
    "ubuntu-22.04": "22.04",
    "ubuntu-20.04": "20.04",
}

_SETUP_ACTION_LANGUAGE = {
    "setup-python": "python",
    "setup-node": "node",
    "setup-go": "go",
}

_LANG_BASE_IMAGE = {
    "python": "python:{version}-slim",
    "node": "node:{version}-slim",
    "go": "golang:{version}",
}

_LANG_COPY_INSTRUCTIONS = {
    "python": "COPY --from=lang_python /usr/local/ /usr/local/\nRUN ldconfig",
    "node": "COPY --from=lang_node /usr/local/ /usr/local/\nRUN ldconfig",
    "go": (
        "COPY --from=lang_go /usr/local/go/ /usr/local/go/\n"
        "ENV PATH=\"/usr/local/go/bin:${PATH}\""
    ),
}

_DEFAULT_VERSION = {"python": "3.12", "node": "20", "go": "1.22"}


@dataclass
class DetectedLanguage:
    name: str
    version: str


def detect_languages(job: Job, pinned: list[PinnedAction]) -> list[DetectedLanguage]:
    detected: list[DetectedLanguage] = []
    pinned_by_uses = {p.uses: p for p in pinned}
    for step in job.steps:
        if not step.uses:
            continue
        pin = pinned_by_uses.get(step.uses)
        if not pin:
            continue
        lang = _SETUP_ACTION_LANGUAGE.get(pin.repo)
        if not lang:
            continue
        version = (
            step.with_.get(f"{lang}-version")
            or step.with_.get("version")
            or _DEFAULT_VERSION[lang]
        )
        detected.append(DetectedLanguage(name=lang, version=str(version)))
    return detected


def generate_dockerfile(runs_on: str, languages: list[DetectedLanguage]) -> str:
    ubuntu_version = UBUNTU_LATEST_MAPPING.get(runs_on, UBUNTU_LATEST_MAPPING["ubuntu-latest"])

    stages = []
    copies = []
    for lang in languages:
        image = _LANG_BASE_IMAGE[lang.name].format(version=lang.version)
        stages.append(f"FROM {image} AS lang_{lang.name}")
        copies.append(_LANG_COPY_INSTRUCTIONS[lang.name])

    lines = list(stages)
    lines.append("")
    lines.append(f"FROM ubuntu:{ubuntu_version}")
    lines.append(
        "RUN apt-get update && apt-get install -y --no-install-recommends \\\n"
        "    build-essential curl git ca-certificates ssh \\\n"
        "    && rm -rf /var/lib/apt/lists/*"
    )
    lines.extend(copies)
    lines.append("")
    lines.append("WORKDIR /workspace")
    lines.append('SHELL ["/bin/bash", "-lc"]')
    return "\n".join(lines) + "\n"
