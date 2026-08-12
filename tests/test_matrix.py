import yaml

from ci_repro.matrix import evaluate_if, expand_matrix, match_combination, substitute


def _load_build_job():
    with open("tests/fixtures/matrix_workflow.yml") as f:
        data = yaml.safe_load(f)
    return data["jobs"]["build"]


def test_expand_matrix_include_only():
    job = _load_build_job()
    combos = expand_matrix(job["strategy"])
    assert len(combos) == 3
    names = {c["name"] for c in combos}
    assert names == {"ubuntu-py310-xdist", "ubuntu-py312", "windows-py311"}


def test_expand_matrix_merges_include_fields():
    job = _load_build_job()
    combos = expand_matrix(job["strategy"])
    combo = next(c for c in combos if c["name"] == "ubuntu-py312")
    assert combo["python"] == "3.12"
    assert combo["os"] == "ubuntu-latest"
    assert combo["use_coverage"] is True


def test_expand_matrix_cartesian_axes():
    strategy = {"matrix": {"python": ["3.10", "3.11"], "os": ["ubuntu-latest", "macos-latest"]}}
    combos = expand_matrix(strategy)
    assert len(combos) == 4
    assert {"python": "3.10", "os": "ubuntu-latest"} in combos


def test_expand_matrix_exclude():
    strategy = {
        "matrix": {
            "python": ["3.10", "3.11"],
            "os": ["ubuntu-latest", "macos-latest"],
            "exclude": [{"python": "3.10", "os": "macos-latest"}],
        }
    }
    combos = expand_matrix(strategy)
    assert len(combos) == 3
    assert {"python": "3.10", "os": "macos-latest"} not in combos


def test_match_combination_by_display_name():
    job = _load_build_job()
    combo = match_combination("build", job["strategy"], "build (ubuntu-py312)")
    assert combo["python"] == "3.12"
    assert combo["tox_env"] == "py312"


def test_match_combination_no_strategy_returns_empty():
    assert match_combination("build", None, "build") == {}


def test_substitute_string():
    assert substitute("py -${{ matrix.python }}-x", {"python": "3.12"}) == "py -3.12-x"


def test_substitute_leaves_unknown_refs_untouched():
    assert substitute("${{ matrix.unknown }}", {"python": "3.12"}) == "${{ matrix.unknown }}"


def test_substitute_nested_structures():
    result = substitute({"with": {"python-version": "${{ matrix.python }}"}}, {"python": "3.10"})
    assert result == {"with": {"python-version": "3.10"}}


def test_evaluate_if_true_default():
    assert evaluate_if(None, {}) is True


def test_evaluate_if_matrix_truthy():
    assert evaluate_if("matrix.use_coverage", {"use_coverage": True}) is True
    assert evaluate_if("matrix.use_coverage", {}) is False


def test_evaluate_if_negation():
    assert evaluate_if("! matrix.use_coverage", {}) is True
    assert evaluate_if("! matrix.use_coverage", {"use_coverage": True}) is False


def test_evaluate_if_unknown_context_defaults_true():
    # can't evaluate github./env./etc. -- must not silently hide the step
    assert evaluate_if("github.event_name == 'push'", {}) is True


def test_evaluate_if_and_or():
    combo = {"xfail": True, "use_coverage": False}
    assert evaluate_if("matrix.xfail && matrix.use_coverage", combo) is False
    assert evaluate_if("matrix.xfail || matrix.use_coverage", combo) is True
