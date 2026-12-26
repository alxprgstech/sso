"""One corpus, three implementations; exact coverage and result equality are mandatory."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from generate import ROOT, generate, read, write_private
from http_cases import http_results
from provider import mock_provider
from reference import verify


def check_results(expected: dict[str, str], actual: dict[str, str], implementation: str) -> None:
    if not isinstance(actual, dict):
        raise SystemExit(f"{implementation}: adapter did not produce an object")
    missing, extra = expected.keys() - actual.keys(), actual.keys() - expected.keys()
    wrong = [k for k in expected.keys() & actual.keys() if actual[k] != expected[k]]
    if missing or extra or wrong:
        # Never log adapter-supplied values which might accidentally contain credentials.
        raise SystemExit(
            f"{implementation}: missing={sorted(missing)}, extra_count={len(extra)}, mismatched={sorted(wrong)}"
        )


def run_adapter(name: str, cmd: list[str], env: dict[str, str]) -> dict[str, str]:
    p = subprocess.run(cmd, check=False, capture_output=True, timeout=300, cwd=ROOT, env=env)
    if p.returncode:
        raise SystemExit(f"{name}: adapter failed (exit {p.returncode}); output withheld")
    try:
        return json.loads(p.stdout)
    except ValueError:
        raise SystemExit(f"{name}: adapter did not return valid JSON") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", choices=["all", "python", "rust", "reference"], default="all")
    parser.add_argument("--report", type=Path)
    opt = parser.parse_args()
    bundle = generate()
    expected = {c["name"]: c["expected"] for c in bundle["cases"]}
    if len(expected) != len(bundle["cases"]):
        raise SystemExit("duplicate vector names")
    passed = []
    check_results(expected, {c["name"]: verify(bundle, c) for c in bundle["cases"]}, "SSO")
    passed.append("server")
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "packages/python-sdk"), str(ROOT / "backend")])
    with tempfile.TemporaryDirectory() as tmp, mock_provider(bundle) as (base, state):
        path = Path(tmp) / "bundle.json"
        write_private(path, bundle)
        if opt.adapter in {"all", "python"}:
            cmd = [
                sys.executable,
                "packages/python-sdk/tests/run_contract_vectors.py",
                str(path),
                base,
            ]
            check_results(expected, run_adapter("python", cmd, env), "python")
            passed.append("python")
        if opt.adapter in {"all", "rust"}:
            cmd = [
                "cargo",
                "run",
                "--quiet",
                "--locked",
                "--manifest-path",
                "packages/rust-sdk/Cargo.toml",
                "--example",
                "contract_vectors",
                "--",
                str(path),
                base,
            ]
            check_results(expected, run_adapter("rust", cmd, env), "rust")
            passed.append("rust")
        http_expected = {c["name"]: c["expected"] for c in read("http.json")["cases"]}
        for lang in passed:
            if lang != "server":
                check_results(
                    http_expected, http_results(lang, bundle, base, state, env), lang + "/HTTP"
                )
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    # A local materialized checkout can have a synthetic base HEAD and pending
    # source edits. Never label that HEAD as the revision verified by the suite.
    source_dirty = bool(
        subprocess.check_output(
            [
                "git",
                "status",
                "--porcelain=v1",
                "--untracked-files=normal",
                "--",
                "backend",
                "packages",
                "vectors",
                "scripts/sdk_contract",
                "tests/sdk_contract_live.py",
            ],
            cwd=ROOT,
            text=True,
        ).strip()
    )
    report = {
        "vectors_version": bundle["version"],
        "sso_sha": None if source_dirty else sha,
        "checkout_head_sha": sha,
        "source_dirty": source_dirty,
        "passed_implementations": passed,
        "case_count": len(expected),
        "http_errors_per_sdk": len(read("http.json")["cases"]) if len(passed) > 1 else 0,
        "scenario": "synthetic mock HTTP; not a live SSO run",
    }
    if opt.report:
        opt.report.parent.mkdir(parents=True, exist_ok=True)
        opt.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
