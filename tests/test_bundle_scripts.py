"""Regression tests for a real bug: generated shell scripts must always be
valid bash, even when step names/run bodies contain quotes, backticks, or
other characters that break naive string interpolation into a shell command.
"""
import subprocess

import pytest

from ci_repro.bundle import _repro_script, _run_steps_script
from ci_repro.workflow import Job, Step


def _assert_valid_bash(script: str) -> None:
    result = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
    assert result.returncode == 0, f"generated script is not valid bash:\n{result.stderr}\n---\n{script}"


@pytest.mark.parametrize(
    "name,run",
    [
        ("plain", "echo hello"),
        ("has 'single quotes'", "echo 'hello world'"),
        ('has "double quotes"', 'echo "hello"'),
        ("has `backticks`", "echo `date`"),
        ("has $(command substitution)", "echo $(date)"),
        ("has a trailing backslash\\", "echo done"),
        ("multi\nline\nname", "echo multi\necho line\necho command"),
    ],
)
def test_run_steps_script_always_valid_bash(name, run):
    job = Job(key="build", runs_on="ubuntu-latest", steps=[Step(name=name, run=run)])
    script = _run_steps_script(job)
    _assert_valid_bash(script)


def test_run_steps_script_exports_step_env():
    job = Job(key="build", runs_on="ubuntu-latest", steps=[Step(name="s", run="echo $FOO", env={"FOO": "bar's value"})])
    script = _run_steps_script(job)
    _assert_valid_bash(script)
    assert "export FOO=" in script


def test_run_steps_script_notes_unexecuted_uses_steps():
    job = Job(key="build", runs_on="ubuntu-latest", steps=[Step(name="Checkout", uses="actions/checkout@v4")])
    script = _run_steps_script(job)
    _assert_valid_bash(script)
    assert "does not execute" in script


def test_run_steps_script_skips_if_false_steps():
    job = Job(
        key="build",
        runs_on="ubuntu-latest",
        steps=[Step(name="skipped", run="echo should-not-run", skipped_by_if="matrix.x")],
    )
    script = _run_steps_script(job)
    assert "should-not-run" not in script


def test_repro_script_plain_is_valid_bash():
    _assert_valid_bash(_repro_script(use_compose=False))


def test_repro_script_compose_is_valid_bash():
    _assert_valid_bash(_repro_script(use_compose=True))
