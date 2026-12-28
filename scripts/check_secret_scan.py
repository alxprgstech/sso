"""Fail on new detect-secrets findings without logging candidate values.

The provisional baseline contains fingerprints of historical test fixtures and
documentation examples. A new finding is never silently added to it. Each
historical signal still needs private review before full acceptance.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".secrets.baseline"
REVIEWED_CANDIDATE_PATHS = frozenset(
    {
        ".agent-context/audit-state.json",
        ".agent-context/manifest.json",
        ".env.example",
        ".github/workflows/sdk-contract.yml",
        ".github/workflows/ci.yml",
        "backend/app/config.py",
        "backend/app/services/oidc_service.py",
        "backend/app/data/common-passwords-source.json",
        "deploy/ec2/bootstrap.sh",
        "deploy/ec2/nginx.conf",
        "deploy/ec2/operator-provenance.json",
        "deploy/ec2/operator/ssoctl.py",
        "deploy/ec2/shared-deploy.json",
        "docs/06-programmer-guide.md",
        "docs/acceptance-goal-04.md",
        "docs/acceptance-goal-05.md",
        "docs/acceptance-goal-08.json",
        "docs/acceptance-goal-09.json",
        "docs/api.md",
        "docs/testing/defects.md",
        "docs/worklog.md",
        "frontend/e2e/sso.spec.ts",
        "frontend/e2e/email.spec.ts",
        "frontend/e2e/protocol_lifecycle.spec.ts",
        "frontend/e2e/totp.spec.ts",
        "frontend/src/pages/AdminMfaPage.component.test.tsx",
        "frontend/src/utils/security.test.ts",
        "packages/python-sdk/README.md",
        "scripts/manage_test_server.py",
        "scripts/prepare_e2e_data.py",
        "scripts/rotate_keys.py",
        "scripts/run_e2e_suite.py",
        "scripts/run_overnight_stability.py",
        "tests/db_guard.py",
        "tests/integration/test_auth_sessions_pg.py",
        "tests/integration/test_bootstrap_pg.py",
        "tests/integration/test_canonical_email_migration_pg.py",
        "tests/mp_consumer_pin.py",
        "tests/integration/test_concurrency_pg.py",
        "tests/integration/test_admin_mfa_pg.py",
        "tests/integration/test_admin_recovery_pg.py",
        "tests/integration/test_mfa_assurance_pg.py",
        "tests/integration/test_reauthentication_pg.py",
        "tests/integration/test_distributed_rate_limiting_pg.py",
        "tests/integration/test_email_identity_uniqueness_pg.py",
        "tests/integration/test_email_verification_pg.py",
        "tests/integration/test_features_pg.py",
        "tests/integration/test_oidc_contract_remediation_pg.py",
        "tests/integration/test_oidc_pg.py",
        "tests/integration/test_passkey_pg.py",
        "tests/integration/test_registration_pg.py",
        "tests/integration/test_security_event_races_pg.py",
        "tests/integration/test_security_revision_pg.py",
        "tests/integration/test_testmail_email_pg.py",
        "tests/integration/test_totp_key_rotation_pg.py",
        "tests/test_admin_api.py",
        "tests/test_bootstrap_admin.py",
        "tests/test_core_verify.py",
        "tests/test_database_guard.py",
        "tests/test_diagnostic_codes.py",
        "tests/test_g8_sec_regression.py",
        "tests/test_g8_sso_regression.py",
        "tests/test_mfa_features.py",
        "tests/test_oidc_protocol.py",
        "tests/test_ops_safety_unit.py",
        "tests/test_overnight_runner_criteria.py",
        "tests/test_production_keys.py",
        "tests/test_registration.py",
        "tests/test_security_and_negative_scenarios.py",
        "tests/test_shared_deploy.py",
        "tests/test_verification_email.py",
        "tests/test_server_lifecycle.py",
        "tests/test_smtp_tls.py",
        "tests/test_testmail_client.py",
    }
)


def scanner_command() -> list[str]:
    from importlib.metadata import version

    if version("detect-secrets") != "1.5.0":
        raise RuntimeError("detect-secrets 1.5.0 is required")
    return [sys.executable, "-m", "detect_secrets"]


def scanner_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    return environment


def tracked_and_new_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    paths = [item for item in result.stdout.decode("utf-8").split("\0") if item]
    return [path for path in paths if path != ".secrets.baseline"]


def scan(paths: list[str]) -> dict:
    result = subprocess.run(
        [*scanner_command(), "scan", "--no-verify", "--all-files", *paths],
        cwd=ROOT,
        capture_output=True,
        check=True,
        env=scanner_environment(),
    )
    return json.loads(result.stdout)


def normalized(result: dict) -> dict:
    result["results"] = {
        path.replace("\\", "/"): findings for path, findings in result["results"].items()
    }
    for path, findings in result["results"].items():
        for finding in findings:
            finding["filename"] = path
    return result


def fingerprints(result: dict) -> set[tuple[str, str, str]]:
    return {
        (path, item["type"], item["hashed_secret"])
        for path, findings in result["results"].items()
        for item in findings
    }


def self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="sso_secret_control_", dir=ROOT) as directory:
        fixture = Path(directory) / "synthetic.py"
        fixture.write_text(f'password = "{secrets.token_urlsafe(48)}"\n', encoding="utf-8")
        result = subprocess.run(
            [*scanner_command(), "scan", "--no-verify", "--all-files", str(fixture)],
            cwd=ROOT,
            capture_output=True,
            check=True,
            env=scanner_environment(),
        )
        count = sum(map(len, json.loads(result.stdout)["results"].values()))
        if count == 0:
            raise RuntimeError("Synthetic secret control was not detected")
        print("Synthetic secret control: rejected")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--write-reviewed-baseline", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    current = normalized(scan(tracked_and_new_files()))
    current_fingerprints = fingerprints(current)
    if args.write_reviewed_baseline:
        unexpected_paths = set(current["results"]) - REVIEWED_CANDIDATE_PATHS
        if unexpected_paths:
            print(f"Unreviewed candidate files: {len(unexpected_paths)}", file=sys.stderr)
            return 1
        BASELINE.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"Baseline fingerprints written: {len(current_fingerprints)}")
        return 0
    baseline = normalized(json.loads(BASELINE.read_text(encoding="utf-8")))

    # Offline scanning omits only the network-verification filter. All detectors
    # and other filters must still match the untouched historical baseline.
    def offline_filters(result):
        return [
            entry
            for entry in result["filters_used"]
            if entry["path"]
            != "detect_secrets.filters.common.is_ignored_due_to_verification_policies"
        ]

    if (
        current["version"] != baseline["version"]
        or current["plugins_used"] != baseline["plugins_used"]
        or offline_filters(current) != offline_filters(baseline)
    ):
        print("Scanner version or plugins changed; review required", file=sys.stderr)
        return 1
    new = current_fingerprints - fingerprints(baseline)
    print(f"Secret scan: {len(current_fingerprints)} candidates; {len(new)} new")
    if new:
        print("New candidates need private review; values are suppressed", file=sys.stderr)
        for (path, kind), count in sorted(Counter((path, kind) for path, kind, _ in new).items()):
            print(f"Candidate group: {path} [{kind}] ({count})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
