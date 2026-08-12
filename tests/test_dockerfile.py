from ci_repro.dockerfile import detect_languages, generate_dockerfile
from ci_repro.resolve_actions import PinnedAction
from ci_repro.workflow import Job, Step


def test_detect_languages_from_setup_python():
    pinned = [PinnedAction(uses="actions/setup-python@v5", owner="actions", repo="setup-python", ref="v5", sha="a" * 40)]
    job = Job(
        key="build",
        runs_on="ubuntu-latest",
        steps=[Step(name="Set up Python", uses="actions/setup-python@v5", with_={"python-version": "3.12"})],
    )
    langs = detect_languages(job, pinned)
    assert len(langs) == 1
    assert langs[0].name == "python"
    assert langs[0].version == "3.12"


def test_detect_languages_defaults_when_no_version_pinned():
    pinned = [PinnedAction(uses="actions/setup-node@v4", owner="actions", repo="setup-node", ref="v4", sha="a" * 40)]
    job = Job(key="build", runs_on="ubuntu-latest", steps=[Step(name="Set up Node", uses="actions/setup-node@v4")])
    langs = detect_languages(job, pinned)
    assert langs[0].name == "node"
    assert langs[0].version == "20"


def test_generate_dockerfile_maps_ubuntu_latest():
    text = generate_dockerfile("ubuntu-latest", [])
    assert "FROM ubuntu:24.04" in text


def test_generate_dockerfile_layers_language_via_multistage_copy():
    from ci_repro.dockerfile import DetectedLanguage

    text = generate_dockerfile("ubuntu-latest", [DetectedLanguage(name="python", version="3.11")])
    assert "FROM python:3.11-slim AS lang_python" in text
    assert "COPY --from=lang_python /usr/local/ /usr/local/" in text


def test_generate_dockerfile_unknown_runs_on_falls_back():
    text = generate_dockerfile("self-hosted", [])
    assert "FROM ubuntu:24.04" in text
