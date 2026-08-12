import pytest

from ci_repro.github_api import parse_run_url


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
