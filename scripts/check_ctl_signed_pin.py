"""Export and qualify a signed CTL 1.4.1 SSO pin without applying it.

Only run from an owner-reviewed CTL checkout and with the independently
confirmed full main SHA and DER public-key fingerprint. No signing, network,
installation, production connection, consumer pin mutation or deployment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ORIGINS = {
    "https://github.com/alxprgstech/ctl",
    "https://github.com/alxprgstech/ctl.git",
    "git@github.com:alxprgstech/ctl.git",
    "ssh://git@github.com/alxprgstech/ctl.git",
}
CASES = (
    "test_command_matrix_and_consumer_entrypoint",
    "test_layout_selected_only_by_regular_marker",
    "test_token_precedence_and_legacy_fallback",
    "test_ec2_only_commands_refuse_on_alx3_before_mutation",
    "test_alx3_only_commands_refuse_on_ec2_before_mutation",
    "test_real_alx3_self_update_uses_isolated_state_and_path",
)


class GateError(Exception):
    """Fail-closed, sanitized CLI error."""


def clean_environment() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GIT_", "PYTEST_")) and k not in {"PYTHONPATH", "PYTHONHOME"}
    }
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class TrustedInput:
    checkout: Path
    expected_main: str
    public_key: Path
    fingerprint: str

    def git(self, *args: str) -> bytes:
        try:
            return subprocess.run(
                ["git", "--no-replace-objects", *args],
                cwd=self.checkout,
                env=clean_environment(),
                capture_output=True,
                check=True,
                timeout=30,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            raise GateError("Cannot verify the exact CTL checkout or its committed files") from None

    def text(self, *args: str) -> str:
        return self.git(*args).decode("utf-8").strip()

    def committed(self, relative: str) -> bytes:
        path = self.checkout / relative
        if path.is_symlink() or not path.is_file():
            raise GateError("Missing regular CTL delivery file")
        data = self.git("show", f"{self.expected_main}:{relative}")
        if path.read_bytes() != data:
            raise GateError("CTL working file differs from its reviewed commit")
        return data

    def _require_repository_branch(self) -> None:
        if self.text("remote", "get-url", "origin") not in ORIGINS:
            raise GateError("Not the trusted CTL repository")
        if self.text("symbolic-ref", "--short", "HEAD") != "main":
            raise GateError("CTL checkout must be on main")

    def _require_main_revision(self) -> None:
        if self.text("rev-parse", "HEAD") != self.expected_main:
            raise GateError("CTL HEAD differs from owner-confirmed main")
        if self.text("rev-parse", "refs/remotes/origin/main") != self.expected_main:
            raise GateError("CTL origin/main differs from owner-confirmed main")

    def _require_clean_exporter(self) -> None:
        # Do not execute an exporter from a checkout carrying untracked or
        # ignored Python modules, bytecode, or a shadowed build dependency.
        if self.text("status", "--porcelain", "--untracked-files=all", "--ignored"):
            raise GateError("CTL checkout must be clean, including ignored and untracked files")
        self.committed("scripts/release-candidate.py")

    def _require_public_key(self) -> None:
        if self.public_key.is_symlink() or not self.public_key.is_file():
            raise GateError("Independent DER public-key file is required")
        with self.public_key.open("rb") as stream:
            key = stream.read(45)
        if len(key) != 44 or digest(key) != self.fingerprint:
            raise GateError("Independent DER public-key fingerprint mismatch")

    def require_main(self) -> None:
        if not SHA.fullmatch(self.expected_main) or not DIGEST.fullmatch(self.fingerprint):
            raise GateError("Full owner-confirmed main SHA and DER SHA-256 are required")
        self._require_repository_branch()
        self._require_main_revision()
        self._require_clean_exporter()
        self._require_public_key()


def _read_export_documents(output: Path) -> tuple[dict, dict]:
    receipt = json.loads((output / "receipt.json").read_bytes())
    if not isinstance(receipt, dict) or receipt.get("state") != "SIGNED_PIN_EXPORT_ONLY":
        raise GateError("CTL exporter has not produced a signed pin receipt")
    record = json.loads((output / "deploy/ec2/operator-provenance.json").read_bytes())
    if not isinstance(record, dict):
        raise GateError("Invalid signed pin provenance")
    return receipt, record


def _validate_pin_binding(trust: TrustedInput, receipt: dict, record: dict) -> None:
    bindings = {
        "format": 1,
        "target": "sso",
        "tool": "ssoctl.py",
        "project": "sso",
        "ctl_repository": "alxprgstech/ctl",
        "ctl_delivery_commit": trust.expected_main,
        "ctl_version": "1.4.1",
        "artifact_path": "dist/ssoctl",
        "installed_path": "/opt/alxprgs-sso/tools/ssoctl.py",
    }
    if receipt.get("record") != record or any(record.get(k) != v for k, v in bindings.items()):
        raise GateError("CTL signed export is not the expected SSO 1.4.1 pin")
    if receipt.get("public_key_sha256") != trust.fingerprint:
        raise GateError("CTL export trust fingerprint mismatch")


def _validate_manifest_receipt(receipt: dict, manifest: bytes, signature: bytes) -> None:
    if receipt.get("manifest_sha256") != digest(manifest):
        raise GateError("Export manifest digest differs from the committed bytes")
    if len(signature) != 64 or receipt.get("signature_sha256") != digest(signature):
        raise GateError("Export signature differs from the committed bytes")


def _validate_operator_copy(record: dict, artifact: bytes, copied: bytes) -> None:
    if copied != artifact or record.get("sha256") != digest(artifact):
        raise GateError("Exported operator bytes differ from the committed delivery")


def _validate_committed_delivery(
    trust: TrustedInput, receipt: dict, record: dict, output: Path
) -> None:
    # Load all three committed files before comparing receipt evidence, preserving
    # the fixed validation order and independent Git/worktree byte checks.
    manifest = trust.committed("dist/ctl-manifest.json")
    signature = trust.committed("dist/ctl-manifest.json.sig")
    artifact = trust.committed("dist/ssoctl")
    _validate_manifest_receipt(receipt, manifest, signature)
    _validate_operator_copy(
        record, artifact, (output / "deploy/ec2/operator/ssoctl.py").read_bytes()
    )


def validate_export(trust: TrustedInput, output: Path) -> dict:
    receipt, record = _read_export_documents(output)
    _validate_pin_binding(trust, receipt, record)
    _validate_committed_delivery(trust, receipt, record, output)
    return receipt


def require_test_report(path: Path) -> None:
    # The report is created locally by our own explicit pytest subprocess,
    # never accepted as a network or third-party artifact.
    try:
        root = ElementTree.parse(path).getroot()
    except (ElementTree.ParseError, DefusedXmlException, OSError):
        raise GateError("Missing or invalid consumer test report") from None
    cases = root.findall(".//testcase")
    if sorted(case.get("name", "") for case in cases) != sorted(CASES):
        raise GateError("Consumer test report does not contain all six exact acceptance cases")
    if any(len(case) for case in cases):
        raise GateError("Consumer test report contains a failed or skipped acceptance case")


def _require_export_destination(trust: TrustedInput, output: Path) -> None:
    if output.exists() or output.is_symlink():
        raise GateError("Choose a new output directory for the signed export")
    if output.resolve().is_relative_to(trust.checkout) or output.resolve().is_relative_to(ROOT):
        raise GateError("Signed export output must be outside both repositories")


def _run_trusted_exporter(trust: TrustedInput, output: Path, env: dict[str, str]) -> None:
    exporter = trust.checkout / "scripts/release-candidate.py"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(exporter),
            "export-pin",
            "--target",
            "sso",
            "--expected-main",
            trust.expected_main,
            "--public-key",
            str(trust.public_key),
            "--public-key-sha256",
            trust.fingerprint,
            "--output",
            str(output),
        ],
        cwd=trust.checkout,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=240,
    )
    if result.returncode:
        raise GateError("Trusted CTL export failed; no consumer acceptance was performed")


def _run_consumer_acceptance(output: Path, env: dict[str, str]) -> Path:
    env.update(
        {
            "SSO_CTL_CANDIDATE_ARTIFACT": str(output / "deploy/ec2/operator/ssoctl.py"),
            "SSO_CTL_CANDIDATE_RECORD": str(output / "deploy/ec2/operator-provenance.json"),
        }
    )
    junit = output / "consumer-results.xml"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--noconftest",
            "-q",
            "-o",
            "addopts=",
            "--junitxml",
            str(junit),
            *(f"tests/ctl_candidate_acceptance.py::{case}" for case in CASES),
        ],
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=180,
    )
    if result.returncode:
        raise GateError("Signed export exists, but consumer acceptance failed; do not re-pin")
    return junit


def _write_acceptance_report(output: Path, receipt: dict, junit: Path) -> dict:
    report = {
        "state": "SIGNED_CONSUMER_ACCEPTANCE_PASSED",
        "export_receipt": receipt,
        "cases": list(CASES),
        "test_report_sha256": digest(junit.read_bytes()),
        "scope": "isolated consumer acceptance; no installation or production verification",
    }
    with (output / "consumer-acceptance.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    return report


def export_and_test(trust: TrustedInput, output: Path) -> dict:
    trust.require_main()
    _require_export_destination(trust, output)
    env = clean_environment()
    _run_trusted_exporter(trust, output, env)
    trust.require_main()
    receipt = validate_export(trust, output)
    junit = _run_consumer_acceptance(output, env)
    require_test_report(junit)
    trust.require_main()
    if validate_export(trust, output) != receipt:
        raise GateError("Signed export changed during consumer acceptance")
    return _write_acceptance_report(output, receipt, junit)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ctl-checkout", type=Path, required=True)
    parser.add_argument("--expected-main", required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--public-key-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = export_and_test(
            TrustedInput(
                args.ctl_checkout.resolve(),
                args.expected_main,
                args.public_key.absolute(),
                args.public_key_sha256,
            ),
            args.output.absolute(),
        )
    except (GateError, OSError, ValueError, UnicodeError, subprocess.SubprocessError) as error:
        print(
            str(error) if isinstance(error, GateError) else "Signed pin gate could not complete",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
