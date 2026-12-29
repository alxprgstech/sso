"""Fresh runners do not have the ignored artifacts directory before CD verification."""

import os
import stat

import pytest

from scripts.backup_db import require_private_directory
from scripts.check_ec2_runtime import prepare_workspace


def test_fresh_checkout_creates_parent_and_owner_only_workspace(tmp_path):
    assert not (tmp_path / "artifacts").exists()
    workspace = prepare_workspace(tmp_path, "sso-ec2-check-fresh")
    assert workspace == tmp_path / "artifacts/sso-ec2-check-fresh"
    assert workspace.is_dir()
    # Actual POSIX permissions or Windows owner-only DACL, not a mocked helper.
    require_private_directory(workspace)
    if os.name != "nt":
        assert stat.S_IMODE(workspace.stat().st_mode) == 0o700


def test_existing_artifacts_preserved_and_workspace_reuse_rejected(tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    marker = artifacts / "preserve.txt"
    marker.write_text("existing evidence", encoding="utf-8")
    workspace = prepare_workspace(tmp_path, "sso-ec2-check-once")
    sentinel = workspace / "preserve.txt"
    sentinel.write_text("private evidence", encoding="utf-8")
    with pytest.raises(FileExistsError):
        prepare_workspace(tmp_path, "sso-ec2-check-once")
    assert marker.read_text("utf-8") == "existing evidence"
    assert sentinel.read_text("utf-8") == "private evidence"


def test_real_operator_preserves_runner_tool_locations_only(tmp_path):
    import importlib.util
    import json
    import secrets
    from unittest.mock import patch

    from scripts.check_ec2_runtime import ROOT, prepare_app_env

    spec = importlib.util.spec_from_file_location("ec2_runtime_test", ROOT / "deploy/ec2/ssoctl.py")
    ctl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ctl)
    ctl.CONFIG = tmp_path / "runtime.env"
    owner_secret = secrets.token_hex(16)
    ctl.CONFIG.write_text(f'POSTGRES_PASSWORD="{owner_secret}"\nENVIRONMENT="production"\n')
    images = {"backend_image": "sha256:" + "a" * 64, "postgres_image": "sha256:" + "b" * 64}
    (tmp_path / "manifest.json").write_text(json.dumps(images))
    runner = {"HOME": str(tmp_path), "PATH": str(tmp_path / "tools")}
    with patch.dict(os.environ, {**runner, "POSTGRES_PASSWORD": secrets.token_hex(16)}):
        prepare_app_env(ctl, tmp_path)
        assert all(os.environ[k] == value for k, value in runner.items())
        assert "POSTGRES_PASSWORD" not in os.environ
        assert os.environ["SSO_POSTGRES_IMAGE"] == images["postgres_image"]
        assert os.environ["SSO_BACKEND_IMAGE"] == images["backend_image"]
    assert (tmp_path / "app.env").read_text() == 'ENVIRONMENT="production"\n'
