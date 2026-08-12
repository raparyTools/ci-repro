"""Generate a Dockerfile that approximates a GitHub-hosted ubuntu-latest runner.

Strategy: start from a bare ubuntu base matching the runner's Ubuntu release,
then layer in language runtimes by copying them out of the official upstream
images rather than reinstalling via apt/PPAs, which drift from what the
setup-* actions actually provision.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .resolve_actions import PinnedAction
from .workflow import Job

# language versions come straight from the target repo's workflow YAML
# (with: python-version: ...) and get string-templated into the generated
# Dockerfile below -- unlike the other generated files (workflow-snapshot.yml,
# environment.json, docker-compose.yml), which go through yaml.safe_dump/
# json.dumps and can't be broken this way, a Dockerfile has no equivalent
# safe serializer. A version containing a newline is a Dockerfile-injection
# payload (`RUN curl evil | sh`), so this is validated before use, not
# assumed safe just because it round-tripped through a YAML parser.
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9./+_-]{0,63}$")


class UnsafeVersionError(ValueError):
    pass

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


@dataclass(frozen=True)
class LanguageSpec:
    """How to detect and provision one language runtime."""

    action_repos: tuple[str, ...]  # repo names of setup-* actions that provision it
    version_input: str  # the `with:` key that carries the version/toolchain
    default_version: str
    base_image: str  # format()-ed with version
    copy_instructions: str  # multi-stage COPY + any env/symlink setup needed


_LANGUAGES: dict[str, LanguageSpec] = {
    "python": LanguageSpec(
        action_repos=("setup-python",),
        version_input="python-version",
        default_version="3.12",
        base_image="python:{version}-slim",
        copy_instructions="COPY --from=lang_python /usr/local/ /usr/local/\nRUN ldconfig",
    ),
    "node": LanguageSpec(
        action_repos=("setup-node",),
        version_input="node-version",
        default_version="20",
        base_image="node:{version}-slim",
        copy_instructions="COPY --from=lang_node /usr/local/ /usr/local/\nRUN ldconfig",
    ),
    "go": LanguageSpec(
        action_repos=("setup-go",),
        version_input="go-version",
        default_version="1.22",
        base_image="golang:{version}",
        copy_instructions=(
            "COPY --from=lang_go /usr/local/go/ /usr/local/go/\n"
            'ENV PATH="/usr/local/go/bin:${PATH}"'
        ),
    ),
    "ruby": LanguageSpec(
        action_repos=("setup-ruby",),
        version_input="ruby-version",
        default_version="3.3",
        base_image="ruby:{version}-slim",
        copy_instructions="COPY --from=lang_ruby /usr/local/ /usr/local/\nRUN ldconfig",
    ),
    "php": LanguageSpec(
        action_repos=("setup-php",),
        version_input="php-version",
        default_version="8.3",
        base_image="php:{version}-cli",
        copy_instructions="COPY --from=lang_php /usr/local/ /usr/local/\nRUN ldconfig",
    ),
    "dotnet": LanguageSpec(
        action_repos=("setup-dotnet",),
        version_input="dotnet-version",
        default_version="8.0",
        base_image="mcr.microsoft.com/dotnet/sdk:{version}",
        copy_instructions=(
            "COPY --from=lang_dotnet /usr/share/dotnet/ /usr/share/dotnet/\n"
            'RUN ln -sf /usr/share/dotnet/dotnet /usr/bin/dotnet'
        ),
    ),
    "java": LanguageSpec(
        action_repos=("setup-java",),
        version_input="java-version",
        default_version="21",
        # actions/setup-java defaults to the Temurin distribution
        base_image="eclipse-temurin:{version}-jdk",
        copy_instructions=(
            "COPY --from=lang_java /opt/java/openjdk/ /opt/java/openjdk/\n"
            'ENV JAVA_HOME="/opt/java/openjdk" PATH="/opt/java/openjdk/bin:${PATH}"'
        ),
    ),
    "rust": LanguageSpec(
        # both the unofficial actions-rs org and dtolnay's replacement use a
        # `toolchain:` input rather than `rust-version:`
        action_repos=("rust-toolchain", "toolchain"),
        version_input="toolchain",
        default_version="stable",
        base_image="rust:{version}",
        copy_instructions=(
            "COPY --from=lang_rust /usr/local/cargo/ /usr/local/cargo/\n"
            "COPY --from=lang_rust /usr/local/rustup/ /usr/local/rustup/\n"
            'ENV RUSTUP_HOME="/usr/local/rustup" CARGO_HOME="/usr/local/cargo" '
            'PATH="/usr/local/cargo/bin:${PATH}"'
        ),
    ),
}

_ACTION_REPO_TO_LANGUAGE = {repo: name for name, spec in _LANGUAGES.items() for repo in spec.action_repos}


@dataclass
class DetectedLanguage:
    name: str
    version: str


def detect_languages(job: Job, pinned: list[PinnedAction]) -> list[DetectedLanguage]:
    detected: list[DetectedLanguage] = []
    seen: set[str] = set()
    pinned_by_uses = {p.uses: p for p in pinned}
    for step in job.steps:
        if not step.uses:
            continue
        pin = pinned_by_uses.get(step.uses)
        if not pin:
            continue
        lang_name = _ACTION_REPO_TO_LANGUAGE.get(pin.repo)
        if not lang_name or lang_name in seen:
            continue
        spec = _LANGUAGES[lang_name]
        version = step.with_.get(spec.version_input) or spec.default_version
        detected.append(DetectedLanguage(name=lang_name, version=str(version)))
        seen.add(lang_name)
    return detected


def generate_dockerfile(runs_on: str, languages: list[DetectedLanguage]) -> str:
    ubuntu_version = UBUNTU_LATEST_MAPPING.get(runs_on, UBUNTU_LATEST_MAPPING["ubuntu-latest"])

    stages = []
    copies = []
    for lang in languages:
        if not _SAFE_VERSION_RE.fullmatch(lang.version):
            raise UnsafeVersionError(
                f"refusing to put {lang.name} version {lang.version!r} into the Dockerfile: "
                "it doesn't look like a version string (contains a newline, quote, or other "
                "character outside [A-Za-z0-9./+_-]). This is either a very unusual workflow "
                "or a Dockerfile-injection attempt via the with: input -- either way, not "
                "safe to template in as-is."
            )
        spec = _LANGUAGES[lang.name]
        image = spec.base_image.format(version=lang.version)
        stages.append(f"FROM {image} AS lang_{lang.name}")
        copies.append(spec.copy_instructions)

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
