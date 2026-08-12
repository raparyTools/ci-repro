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


def test_diagnose_docker_pull_rate_limit():
    log = _TS + "toomanyrequests: You have reached your pull rate limit\n"
    assert diagnose(log)[0].category == "docker_pull_rate_limit"


def test_diagnose_ssl_certificate_error():
    log = _TS + "curl: (60) SSL certificate problem: unable to get local issuer certificate\n"
    assert diagnose(log)[0].category == "ssl_certificate_error"


def test_diagnose_submodule_checkout_failure():
    log = _TS + "fatal: clone of 'git@github.com:org/priv.git' into submodule path 'vendor/priv' failed\n"
    assert diagnose(log)[0].category == "submodule_checkout_failure"


def test_diagnose_segfault():
    log = _TS + "Segmentation fault (core dumped)\n"
    assert diagnose(log)[0].category == "segfault"


def test_diagnose_windows_file_lock():
    log = _TS + "MSB3021: Unable to copy file. The process cannot access the file because it is being used by another process.\n"
    assert diagnose(log)[0].category == "windows_file_lock"


def test_diagnose_github_api_rate_limit():
    log = _TS + "API rate limit exceeded for installation ID 12345.\n"
    assert diagnose(log)[0].category == "github_api_rate_limit"


def test_diagnose_signature_verification_failed():
    log = _TS + "gpg: no valid OpenPGP data found.\n"
    assert diagnose(log)[0].category == "signature_verification_failed"


def test_all_rule_categories_have_a_label():
    from ci_repro.diagnose import _LABELS, _RULES

    rule_categories = {category for category, _ in _RULES}
    assert rule_categories <= set(_LABELS)
