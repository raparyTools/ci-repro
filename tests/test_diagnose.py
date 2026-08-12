from ci_repro.diagnose import diagnose, format_report

_TS = "2026-01-01T00:00:00.0000000Z "


def test_diagnose_network_failure():
    log = _TS + "curl: (6) Could not resolve host: registry.npmjs.org\n"
    findings = diagnose(log)
    assert [f.category for f in findings] == ["network_failure"]


def test_diagnose_missing_secret():
    log = _TS + "Error: Input required and not supplied: api-token\n"
    findings = diagnose(log)
    assert "missing_secret" in [f.category for f in findings]


def test_diagnose_dependency_drift():
    log = _TS + "ERROR: Could not find a version that satisfies the requirement foo==9.9.9\n"
    findings = diagnose(log)
    assert "dependency_drift" in [f.category for f in findings]


def test_diagnose_oom():
    log = _TS + "FATAL ERROR: Ineffective mark-compacts near heap limit Allocation failed - JavaScript heap out of memory\n"
    findings = diagnose(log)
    assert "oom_killed" in [f.category for f in findings]


def test_diagnose_no_match_is_explicit_not_a_guess():
    log = _TS + "this application failed for reasons ci-repro has no rule for\n"
    findings = diagnose(log)
    assert findings == []
    assert "No deterministic pattern matched" in format_report(findings)


def test_diagnose_strips_timestamps_before_matching():
    # the ISO timestamp prefix must not prevent line-start-anchored-style reading
    log = "2026-03-14T09:15:22.1234567Z Error: Permission denied\n"
    findings = diagnose(log)
    assert findings[0].category == "permission_denied"
    assert findings[0].evidence == "Error: Permission denied"


def test_diagnose_evidence_is_truncated_and_traceable():
    long_line = _TS + "Could not resolve host: " + "x" * 500
    findings = diagnose(long_line)
    assert len(findings[0].evidence) <= 300
    assert findings[0].line_no == 1
