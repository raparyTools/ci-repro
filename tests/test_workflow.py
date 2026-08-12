import pytest

from ci_repro.workflow import parse_workflow, select_job


def _text():
    with open("tests/fixtures/matrix_workflow.yml") as f:
        return f.read()


def test_parse_workflow_requires_jobs():
    with pytest.raises(ValueError):
        parse_workflow("on: push\n")


def test_select_job_matches_matrix_display_name():
    workflow = parse_workflow(_text())
    job = select_job(workflow, job_key_hint="build (ubuntu-py312)", job_display_name="build (ubuntu-py312)")
    assert job.key == "build"
    assert job.runs_on == "ubuntu-latest"
    assert job.matrix_combo["python"] == "3.12"


def test_select_job_filters_steps_by_if():
    workflow = parse_workflow(_text())
    job = select_job(workflow, job_key_hint="build (ubuntu-py310-xdist)", job_display_name="build (ubuntu-py310-xdist)")
    without_cov = next(s for s in job.steps if s.name == "Test without coverage")
    with_cov = next(s for s in job.steps if s.name == "Test with coverage")
    assert without_cov.skipped_by_if is None
    assert with_cov.skipped_by_if == "matrix.use_coverage"


def test_select_job_substitutes_run_command():
    workflow = parse_workflow(_text())
    job = select_job(workflow, job_key_hint="build (ubuntu-py310-xdist)", job_display_name="build (ubuntu-py310-xdist)")
    step = next(s for s in job.steps if s.name == "Test without coverage")
    assert step.run == "tox run -e py310-xdist"


def test_select_job_direct_key_match_no_matrix():
    workflow = parse_workflow(_text())
    job = select_job(workflow, job_key_hint="package", job_display_name="package")
    assert job.key == "package"
    assert job.matrix_combo == {}


def test_select_job_captures_needs():
    workflow = parse_workflow(_text())
    job = select_job(workflow, job_key_hint="build (ubuntu-py312)", job_display_name="build (ubuntu-py312)")
    assert job.needs == ["package"]


def test_select_job_rejects_reusable_workflow_call():
    workflow = parse_workflow(
        "on: push\njobs:\n  call-shared:\n    uses: org/repo/.github/workflows/shared.yml@main\n"
    )
    with pytest.raises(ValueError, match="reusable workflow call"):
        select_job(workflow, job_key_hint="call-shared", job_display_name="call-shared")
