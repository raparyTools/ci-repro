import responses

from ci_repro.github_api import GitHubClient
from ci_repro.resolve_actions import resolve_job_actions
from ci_repro.workflow import Job, Step


@responses.activate
def test_resolve_job_actions_pins_to_full_sha():
    responses.add(
        responses.GET,
        "https://api.github.com/repos/actions/checkout/commits/v4",
        json={"sha": "b4ffde65f46336ab88eb53be808477a3936bae11"},
        status=200,
    )
    job = Job(key="build", runs_on="ubuntu-latest", steps=[Step(name="Checkout", uses="actions/checkout@v4")])
    client = GitHubClient()
    pinned = resolve_job_actions(client, job)

    assert len(pinned) == 1
    assert pinned[0].sha == "b4ffde65f46336ab88eb53be808477a3936bae11"
    assert pinned[0].owner == "actions"
    assert pinned[0].repo == "checkout"


def test_resolve_job_actions_skips_local_and_docker_uses():
    job = Job(
        key="build",
        runs_on="ubuntu-latest",
        steps=[
            Step(name="local", uses="./.github/actions/foo"),
            Step(name="docker", uses="docker://alpine:3.19"),
        ],
    )
    client = GitHubClient()
    pinned = resolve_job_actions(client, job)
    assert pinned == []


@responses.activate
def test_resolve_job_actions_already_full_sha_skips_api_call():
    sha = "9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0"
    job = Job(key="build", runs_on="ubuntu-latest", steps=[Step(name="Checkout", uses=f"actions/checkout@{sha}")])
    client = GitHubClient()
    pinned = resolve_job_actions(client, job)
    assert pinned[0].sha == sha
    assert len(responses.calls) == 0


@responses.activate
def test_resolve_job_actions_deduplicates_repeated_uses():
    responses.add(
        responses.GET,
        "https://api.github.com/repos/actions/checkout/commits/v4",
        json={"sha": "b4ffde65f46336ab88eb53be808477a3936bae11"},
        status=200,
    )
    job = Job(
        key="build",
        runs_on="ubuntu-latest",
        steps=[
            Step(name="a", uses="actions/checkout@v4"),
            Step(name="b", uses="actions/checkout@v4"),
        ],
    )
    client = GitHubClient()
    pinned = resolve_job_actions(client, job)
    assert len(pinned) == 1
    assert len(responses.calls) == 1
