"""Fail-closed consumer gate proof without a production signature or key."""

import json
import subprocess
import sys

import pytest

from scripts import check_ctl_signed_pin as gate


def test_rejects_non_main_checkout_before_export(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-qb", "review")
    git("remote", "add", "origin", "https://github.com/alxprgstech/ctl.git")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@localhost",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-qm",
        "fixture",
    )
    sha = git("rev-parse", "HEAD")
    trust = gate.TrustedInput(tmp_path, sha, tmp_path / "absent-key.der", "1" * 64)
    output = tmp_path / "output"
    with pytest.raises(gate.GateError, match="checkout must be on main"):
        gate.export_and_test(trust, output)
    assert not output.exists()


def test_rejects_untracked_source_before_export(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-qb", "main")
    git("remote", "add", "origin", "https://github.com/alxprgstech/ctl.git")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@localhost",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-qm",
        "fixture",
    )
    sha = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", sha)
    (tmp_path / "shadow.py").write_text("# untracked source")
    trust = gate.TrustedInput(tmp_path, sha, tmp_path / "absent-key.der", "1" * 64)
    with pytest.raises(gate.GateError, match="ignored and untracked"):
        trust.require_main()


def test_unsigned_receipt_does_not_authorize_candidate(tmp_path):
    (tmp_path / "receipt.json").write_text(json.dumps({"state": "UNSIGNED_SIGNING_INPUT"}))
    trust = gate.TrustedInput(tmp_path, "a" * 40, tmp_path / "absent.der", "1" * 64)
    with pytest.raises(gate.GateError, match="signed pin receipt"):
        gate.validate_export(trust, tmp_path)


def test_export_failure_never_runs_consumer_tests(tmp_path, monkeypatch):
    trust = gate.TrustedInput(tmp_path, "a" * 40, tmp_path / "absent.der", "1" * 64)
    monkeypatch.setattr(gate.TrustedInput, "require_main", lambda self: None)
    called = []

    def fail_export(args, **kwargs):
        called.append(args)
        return subprocess.CompletedProcess(args, 1, b"", b"")

    monkeypatch.setattr(gate.subprocess, "run", fail_export)
    output = tmp_path.parent / f"{tmp_path.name}-export"
    with pytest.raises(gate.GateError, match="export failed"):
        gate.export_and_test(trust, output)
    assert len(called) == 1 and "export-pin" in called[0]
    assert called[0][:4] == [
        sys.executable,
        "-I",
        "-B",
        str(trust.checkout / "scripts/release-candidate.py"),
    ]
    assert called[0][called[0].index("--expected-main") + 1] == trust.expected_main
    assert called[0][called[0].index("--public-key-sha256") + 1] == trust.fingerprint
    assert not output.exists()


@pytest.mark.parametrize("mutation", ["missing", "skip", "failure", "unexpected"])
def test_report_must_prove_exact_six_accepted_cases(tmp_path, mutation):
    names = list(gate.CASES)
    if mutation == "missing":
        names.pop()
    if mutation == "unexpected":
        names[0] = "different_case"
    children = ""
    if mutation in {"skip", "failure"}:
        children = "<skipped/>" if mutation == "skip" else "<failure/>"
    report = tmp_path / "report.xml"
    report.write_text(
        "<testsuites><testsuite>"
        + "".join(f'<testcase name="{name}">{children}</testcase>' for name in names)
        + "</testsuite></testsuites>"
    )
    with pytest.raises(gate.GateError, match="test report"):
        gate.require_test_report(report)
