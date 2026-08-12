import base64

import responses

from ci_repro.composite_actions import expand_local_actions, is_local_action
from ci_repro.github_api import GitHubClient
from ci_repro.workflow import Step


def test_is_local_action():
    assert is_local_action("./.github/actions/setup-tox")
    assert not is_local_action("actions/checkout@v4")


@responses.activate
def test_expand_local_actions_inlines_composite_steps():
    with open("tests/fixtures/setup-tox-action.yml", "rb") as f:
        action_yaml = f.read()

    responses.add(
        responses.GET,
        "https://api.github.com/repos/o/r/contents/.github/actions/setup-tox/action.yml",
        json={"encoding": "base64", "content": base64.b64encode(action_yaml).decode()},
        status=200,
    )

    steps = [Step(name="Set up tox", uses="./.github/actions/setup-tox", with_={"python-version": "3.11"})]
    client = GitHubClient()
    expanded, warnings = expand_local_actions(client, "o", "r", "deadbeef", steps)

    assert warnings == []
    names = [s.name for s in expanded]
    assert names == ["Install uv", "Install tox"]
    install_tox = expanded[1]
    assert install_tox.env["PYTHON_VERSION"] == "3.11"
    assert "uv tool install --python" in install_tox.run


@responses.activate
def test_expand_local_actions_missing_file_warns_and_keeps_placeholder():
    responses.add(
        responses.GET,
        "https://api.github.com/repos/o/r/contents/.github/actions/missing/action.yml",
        status=404,
    )
    responses.add(
        responses.GET,
        "https://api.github.com/repos/o/r/contents/.github/actions/missing/action.yaml",
        status=404,
    )

    steps = [Step(name="Missing", uses="./.github/actions/missing")]
    client = GitHubClient()
    expanded, warnings = expand_local_actions(client, "o", "r", "deadbeef", steps)

    assert len(warnings) == 1
    assert "missing" in warnings[0]
    assert expanded == steps  # kept as visible placeholder, not dropped


def test_non_local_actions_pass_through_untouched():
    steps = [Step(name="Checkout", uses="actions/checkout@v4")]
    client = GitHubClient()
    expanded, warnings = expand_local_actions(client, "o", "r", "deadbeef", steps)
    assert expanded == steps
    assert warnings == []
