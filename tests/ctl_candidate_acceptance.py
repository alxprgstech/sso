"""Explicit candidate-only CTL 1.4.7 consumer scenarios; no production host.

The signed gate in scripts/check_ctl_signed_pin.py supplies the independently
verified export. Direct invocation with a separately built unsigned candidate
is a behavioral precheck only; a passing test here is not a signature check.
There are no automatic skips for a missing candidate or non-Linux runner.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy/ec2"
EC2_ONLY = {"configure", "test-alert", "admin", "enable-mfa", "recover-admin", "deploy"}
ALX3_ONLY = {
    "backup-status",
    "check",
    "doctor",
    "logs",
    "migration-recovery",
    "resources",
    "restart",
    "version",
}
SHARED = {
    "status",
    "renew",
    "update",
    "self-update",
    "backup",
    "verify-backup",
    "maintenance",
    "resume",
    "admin-status",
    "mfa-status",
}


def required_candidate_path(variable: str) -> Path:
    value = os.environ.get(variable)
    if not value:
        pytest.fail(f"Missing explicit {variable}; this suite is not default CI", pytrace=False)
    path = Path(value)
    if path.is_symlink() or not path.is_file():
        pytest.fail(f"{variable} must be a regular candidate file", pytrace=False)
    return path


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    if not sys.platform.startswith("linux"):
        pytest.fail("CTL consumer acceptance requires Linux POSIX filesystem semantics")
    data = required_candidate_path("SSO_CTL_CANDIDATE_ARTIFACT").read_bytes()
    record = json.loads(required_candidate_path("SSO_CTL_CANDIDATE_RECORD").read_bytes())
    assert record["ctl_version"] == "1.4.7"
    assert record["target"] == "sso" and record["ctl_repository"] == "alxprgstech/ctl"
    assert hashlib.sha256(data).hexdigest() == record["sha256"]
    stage = tmp_path_factory.mktemp("consumer-entry")
    (stage / "operator").mkdir()
    (stage / "operator/ssoctl.py").write_bytes(data)
    (stage / "operator-provenance.json").write_text(json.dumps(record), encoding="utf-8")
    entry = stage / "ssoctl.py"
    shutil.copyfile(DEPLOY / "ssoctl.py", entry)
    # Use the SSO consumer's actual digest-checking entry point, not ctl source.
    spec = importlib.util.spec_from_file_location("sso_signed_candidate", entry)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.CTL_PROVENANCE["target"] == "sso"
    assert module.CTL_PROVENANCE["version"] == record["ctl_version"]
    assert module.CTL_PROVENANCE["source_commit"] == record["ctl_source_commit"]
    assert module.CTL_PROVENANCE["content_sha256"] == record["content_sha256"]
    return module, data, record, entry


@pytest.fixture
def host(candidate, tmp_path, monkeypatch):
    ctl, *_ = candidate
    paths = {
        "ROOT": tmp_path / "legacy/root",
        "STATE": tmp_path / "legacy/state",
        "CONFIG": tmp_path / "legacy/runtime.env",
        "ALX3_AUTHORITY": tmp_path / "alx3/authority",
        "ALX3_OPERATOR_PATH": tmp_path / "alx3/bin/ssoctl",
        "ALX3_OPERATOR_STATE": tmp_path / "alx3/private-state",
        "GITHUB_TOKEN": tmp_path / "alx3/read.token",
        "LEGACY_TOKEN": tmp_path / "legacy/read.token",
    }
    for key, path in paths.items():
        monkeypatch.setattr(ctl, key, path)
    paths["ALX3_AUTHORITY"].parent.mkdir()
    return ctl, paths


def make_alx3(paths):
    paths["ALX3_AUTHORITY"].write_text("alx3\n", encoding="utf-8")


def test_command_matrix_and_consumer_entrypoint(candidate):
    ctl, _, record, entry = candidate
    parser = ctl.build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    assert set(sub.choices) == EC2_ONLY | ALX3_ONLY | SHARED
    assert set(ctl.REQUIRED_COMMANDS) == set(sub.choices)
    assert len(ctl.REQUIRED_COMMANDS) == len(set(ctl.REQUIRED_COMMANDS))
    assert set(ctl.ALX3_SUPPORTED) == ALX3_ONLY | SHARED
    assert ctl.EC2_ONLY_COMMANDS == EC2_ONLY and ctl.ALX3_ONLY_COMMANDS == ALX3_ONLY
    assert ctl.REQUIRED_COMMANDS.count("recover-admin") == 1
    update = sub.choices["self-update"]
    assert {action.dest for action in update._actions} == {"help", "sha", "allow_downgrade"}
    version = subprocess.run(
        [sys.executable, "-I", str(entry), "--version"], capture_output=True, text=True, timeout=30
    )
    assert version.returncode == 0 and not version.stderr
    assert f"source_commit={record['ctl_source_commit']}" in version.stdout
    assert "target=sso" in version.stdout


def test_layout_selected_only_by_regular_marker(host):
    ctl, paths = host
    assert ctl.layout() is ctl._layout.Layout.EC2
    assert ctl.operator_path() == paths["ROOT"] / "tools/ssoctl.py"
    assert ctl.operator_state() == paths["STATE"]
    paths["ALX3_AUTHORITY"].mkdir()
    assert ctl.layout() is ctl._layout.Layout.EC2
    paths["ALX3_AUTHORITY"].rmdir()
    make_alx3(paths)
    assert ctl.layout() is ctl._layout.Layout.ALX3
    assert ctl.operator_path() == paths["ALX3_OPERATOR_PATH"]
    assert ctl.operator_state() == paths["ALX3_OPERATOR_STATE"]
    paths["ALX3_AUTHORITY"].unlink()
    assert ctl.layout() is ctl._layout.Layout.EC2
    assert not paths["ROOT"].exists() and not paths["STATE"].exists()


def test_token_precedence_and_legacy_fallback(host):
    ctl, paths = host
    primary, legacy = paths["GITHUB_TOKEN"], paths["LEGACY_TOKEN"]
    legacy.parent.mkdir()
    # These are path markers, never real access tokens and never sent to GitHub.
    assert ctl._token_path() == primary
    legacy.touch()
    assert ctl._token_path() == legacy
    primary.touch()
    assert ctl._token_path() == primary
    primary.unlink()
    assert ctl._token_path() == legacy


def forbid(*_args, **_kwargs):
    pytest.fail("foreign-layout command reached a mutation or network boundary", pytrace=False)


def set_refusal_guard(ctl, monkeypatch):
    monkeypatch.setattr(ctl.os, "geteuid", lambda: 0)
    monkeypatch.setattr(ctl._proc, "reset_privileged_environment", lambda: None)
    monkeypatch.setattr(ctl._lock, "operator_lock", forbid)
    for name in (
        "locked",
        "operator_state",
        "notify",
        "_dispatch",
        "run",
        "settings",
        "current",
        "github_api",
    ):
        monkeypatch.setattr(ctl, name, forbid)


def command_args(command: str) -> list[str]:
    return {
        "deploy": ["bundle.tar.gz", "1", "a" * 40],
        "recover-admin": [
            "--username",
            "synthetic",
            "--reason",
            "owner_request",
            "--confirm",
            "synthetic",
        ],
        "migration-recovery": ["inspect"],
    }.get(command, [])


def assert_refused_commands(ctl, commands, monkeypatch, capsys):
    set_refusal_guard(ctl, monkeypatch)
    previous_umask = os.umask(0o022)
    try:
        for command in sorted(commands):
            monkeypatch.setattr(sys, "argv", ["ssoctl", command, *command_args(command)])
            assert ctl.main() == 1
            captured = capsys.readouterr()
            assert not captured.out
            assert command in captured.err and "nothing was changed" in captured.err
            assert "ALX-3" in captured.err
    finally:
        os.umask(previous_umask)


def test_ec2_only_commands_refuse_on_alx3_before_mutation(host, monkeypatch, capsys):
    ctl, paths = host
    make_alx3(paths)
    assert_refused_commands(ctl, EC2_ONLY, monkeypatch, capsys)
    assert not paths["ROOT"].parent.exists()
    assert not paths["ALX3_OPERATOR_STATE"].exists()
    assert list(paths["ALX3_AUTHORITY"].parent.iterdir()) == [paths["ALX3_AUTHORITY"]]


def test_alx3_only_commands_refuse_on_ec2_before_mutation(host, monkeypatch, capsys):
    ctl, paths = host
    assert_refused_commands(ctl, ALX3_ONLY, monkeypatch, capsys)
    assert not paths["ROOT"].parent.exists()
    assert not paths["ALX3_OPERATOR_STATE"].exists()
    assert list(paths["ALX3_AUTHORITY"].parent.iterdir()) == []


def test_real_alx3_self_update_uses_isolated_state_and_path(host, candidate, monkeypatch, capsys):
    ctl, paths = host
    _, data, record, _ = candidate
    make_alx3(paths)
    installed, state = paths["ALX3_OPERATOR_PATH"], paths["ALX3_OPERATOR_STATE"]
    installed.parent.mkdir()
    state.mkdir()
    # Keep the actual old operator immutable even after the consumer pin advances.
    previous = gzip.decompress((ROOT / "tests/fixtures/ctl-1.0.0/ssoctl.py.gz").read_bytes())
    assert hashlib.sha256(previous).hexdigest() == (
        "f66c7a77c1505361fc8c6eeaa231df12a497b06e5e94347dd0334f319375a11d"
    )
    assert previous != data
    installed.write_bytes(previous)
    installed.chmod(0o755)
    monkeypatch.setattr(ctl, "ROOT_UID", os.getuid())
    monkeypatch.setattr(ctl, "ROOT_GID", os.getgid())
    monkeypatch.setattr(ctl, "SYSTEM_PYTHON", Path(sys.executable))
    revision = record["ctl_delivery_commit"]
    # Only the download boundary is substituted. The actual generated
    # operator performs the Linux file transaction and subprocess verification.
    delivery = ctl._delivery.Delivery(
        revision=revision,
        artifact=data,
        version=record["ctl_version"],
        source_commit=record["ctl_source_commit"],
        content_sha256=record["content_sha256"],
        target="sso",
    )
    monkeypatch.setattr(ctl, "resolve_revision", lambda requested: revision)
    monkeypatch.setattr(
        ctl, "download_delivery", lambda actual: delivery if actual == revision else forbid()
    )
    for name in ("run", "settings", "current", "notify", "github_api"):
        monkeypatch.setattr(ctl, name, forbid)
    ctl.self_update(revision)
    assert installed.read_bytes() == data
    assert stat.S_IMODE(installed.stat().st_mode) == 0o755
    assert (installed.stat().st_uid, installed.stat().st_gid) == (os.getuid(), os.getgid())
    backups = list((state / "operator-backups").glob("*.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == previous
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    assert (backups[0].stat().st_uid, backups[0].stat().st_gid) == (os.getuid(), os.getgid())
    floor = state / "operator-high-water.json"
    assert stat.S_IMODE(floor.stat().st_mode) == 0o600
    floor_data = json.loads(floor.read_bytes())
    assert floor_data["artifact_sha256"] == record["sha256"]
    assert floor_data["source_commit"] == record["ctl_source_commit"]
    assert "Application and configuration were not changed." in capsys.readouterr().out
    before = installed.stat()
    ctl.self_update(revision)
    assert "already current" in capsys.readouterr().out
    assert installed.stat().st_ino == before.st_ino
    assert list((state / "operator-backups").glob("*.bak")) == backups
    assert not list(installed.parent.glob(".ssoctl-candidate-*"))
    assert not paths["ROOT"].parent.exists()
