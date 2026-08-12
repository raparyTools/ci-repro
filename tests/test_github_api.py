import pytest

from ci_repro.github_api import GitHubClient, parse_run_url


def test_parse_run_url_basic():
    ref = parse_run_url("https://github.com/pytest-dev/pytest/actions/runs/31612461834")
    assert ref.owner == "pytest-dev"
    assert ref.repo == "pytest"
    assert ref.run_id == "31612461834"
    assert ref.job_id is None
    assert ref.full_repo == "pytest-dev/pytest"


def test_parse_run_url_with_job():
    ref = parse_run_url("https://github.com/o/r/actions/runs/123/job/456")
    assert ref.run_id == "123"
    assert ref.job_id == "456"


def test_parse_run_url_rejects_garbage():
    with pytest.raises(ValueError):
        parse_run_url("https://example.com/not-a-run-url")


def test_parse_run_url_strips_whitespace():
    ref = parse_run_url("  https://github.com/o/r/actions/runs/123  \n")
    assert ref.run_id == "123"


def test_client_never_touches_gh_cli_by_default(monkeypatch):
    """Regression guard: without explicit opt-in, ci-repro must not read
    another tool's stored credentials -- see the CI_REPRO_USE_GH_AUTH design
    discussion. Asserts gh is never even invoked, not just that the token
    ends up unset, so a future refactor can't quietly bring this back."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("CI_REPRO_USE_GH_AUTH", raising=False)
    def _unexpected_call(*a, **k):
        raise AssertionError("gh should not be invoked without explicit opt-in")

    monkeypatch.setattr("ci_repro.github_api.subprocess.run", _unexpected_call)
    calls = []

    client = GitHubClient()

    assert client.token is None
    assert calls == []


def test_client_uses_gh_cli_only_with_explicit_opt_in(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("CI_REPRO_USE_GH_AUTH", "1")

    class FakeResult:
        returncode = 0
        stdout = "gho_faketoken123\n"

    monkeypatch.setattr("ci_repro.github_api.subprocess.run", lambda *a, **k: FakeResult())

    client = GitHubClient()

    assert client.token == "gho_faketoken123"


@pytest.mark.parametrize("value", ["0", "false", "False", "no", "off", "", "maybe", "2"])
def test_use_gh_auth_falsy_spellings_stay_off(monkeypatch, value):
    # regression: bool(os.environ.get(...)) treats ANY non-empty string as
    # truthy, so CI_REPRO_USE_GH_AUTH=0 -- exactly what a cautious user would
    # type to mean "disabled" -- previously still enabled the fallback.
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("CI_REPRO_USE_GH_AUTH", value)

    def _unexpected_call(*a, **k):
        raise AssertionError(f"gh should not be invoked for CI_REPRO_USE_GH_AUTH={value!r}")

    monkeypatch.setattr("ci_repro.github_api.subprocess.run", _unexpected_call)

    client = GitHubClient()

    assert client.token is None


@pytest.mark.parametrize("value", ["1", "true", "True", "yes", "on"])
def test_use_gh_auth_truthy_spellings_enable_it(monkeypatch, value):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("CI_REPRO_USE_GH_AUTH", value)

    class FakeResult:
        returncode = 0
        stdout = "gho_faketoken123\n"

    monkeypatch.setattr("ci_repro.github_api.subprocess.run", lambda *a, **k: FakeResult())

    client = GitHubClient()

    assert client.token == "gho_faketoken123"


def test_explicit_token_argument_skips_gh_cli_entirely(monkeypatch):
    monkeypatch.setenv("CI_REPRO_USE_GH_AUTH", "1")
    monkeypatch.setattr(
        "ci_repro.github_api.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not be called when a token is passed directly")),
    )

    client = GitHubClient(token="explicit-token")

    assert client.token == "explicit-token"
