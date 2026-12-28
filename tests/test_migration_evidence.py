"""Issuer-side evidence is bound to the exact Git tree, not working copy bytes."""

import hashlib
import subprocess

import pytest

from scripts.migration_evidence import CONFIG, evidence


def test_publisher_binds_immutable_history_ini_image_and_outer_digest(tmp_path):
    app = "sso"
    root, package, role, db_role, url = CONFIG[app]
    src = tmp_path / root
    (src / "versions").mkdir(parents=True)
    (tmp_path / package).mkdir(parents=True)
    (tmp_path / package / "__init__.py").write_bytes(b"# application import closure")
    ini = tmp_path / (root + ".ini")
    ini.write_bytes(b"[alembic]\nscript_location=alembic\n")
    (src / "env.py").write_text("# environment")
    (src / "versions/1.py").write_text("revision='first'\ndown_revision=None\n")
    (src / "versions/2.py").write_text("revision='next'\ndown_revision='first'\n")
    pristine = hashlib.sha256()
    for path in sorted(src.rglob("*.py")):
        pristine.update(
            path.relative_to(tmp_path).as_posix().encode()
            + (b"\0" if app == "mp" else b"")
            + path.read_bytes()
        )
    if app == "mp":
        pristine.update(ini.read_bytes())

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path).decode().strip()

    git("init", "-q")
    git("add", ".")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@localhost",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "test",
    )
    sha = git("rev-parse", "HEAD")
    (src / "versions/1.py").write_bytes(
        b"raise RuntimeError('must never import or use a dirty copy')"
    )
    image = "sha256:" + "7" * 64
    report = evidence(tmp_path, app, sha, "next", image, pristine.hexdigest())
    assert report["state"] == "source-described"
    assert report["git_tree"] == git("rev-parse", "HEAD^{tree}")
    assert report["application_tree"] == git("rev-parse", f"HEAD:{package}")
    assert report["ini_sha256"] == hashlib.sha256(ini.read_bytes()).hexdigest()
    assert report["image_config"] == image and report["image_role"] == role
    assert [(r["revision"], r["parent"]) for r in report["graph"]] == [
        ("first", None),
        ("next", "first"),
    ]
    assert report["execution_profile"] == {
        "argv": ["alembic", "upgrade", "next"],
        "db_role": db_role,
        "url_env": url,
        "postcondition": "operator-reviewed/v1",
    }
    assert (
        evidence(tmp_path, app, sha, "first", image, pristine.hexdigest())["state"]
        == "not-qualified"
    )
    with pytest.raises(ValueError, match="committed source"):
        evidence(tmp_path, app, sha, "next", image, "9" * 64)
