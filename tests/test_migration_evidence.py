"""Issuer-side evidence is bound to the exact Git tree, not working copy bytes."""

import hashlib
import subprocess

import pytest

from scripts import migration_evidence as publisher
from scripts.migration_evidence import CONFIG, _literal_edge, evidence


@pytest.mark.parametrize("app", ["mp", "sso"])
def test_publisher_binds_immutable_history_ini_image_and_outer_digest(tmp_path, app):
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


@pytest.mark.parametrize("app", ["mp", "sso"])
@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("revision='second'\ndown_revision='missing'\n", "nonlinear-or-incomplete-graph"),
        ("revision='second'\ndown_revision='second'\n", "nonlinear-or-incomplete-graph"),
        (
            "revision='second'\ndown_revision='first'\nrevision='third'\n",
            "unsupported-revision-metadata",
        ),
        ("revision='second'\ndown_revision=('first','other')\n", "unsupported-revision-metadata"),
    ],
)
def test_publisher_retains_refusal_reason_for_unqualified_graphs(tmp_path, app, body, reason):
    prefix, package, _, _, _ = CONFIG[app]
    source = tmp_path / prefix
    (source / "versions").mkdir(parents=True)
    (tmp_path / package).mkdir(parents=True)
    (tmp_path / package / "__init__.py").write_text("# fixture")
    ini = tmp_path / (prefix + ".ini")
    ini.write_text("[alembic]\nscript_location=alembic\n")
    (source / "versions/1.py").write_text("revision='first'\ndown_revision=None\n")
    (source / "versions/2.py").write_text(body)
    digest = hashlib.sha256()
    for path in sorted(source.rglob("*.py")):
        digest.update(path.relative_to(tmp_path).as_posix().encode())
        if app == "mp":
            digest.update(b"\0")
        digest.update(path.read_bytes())
    if app == "mp":
        digest.update(ini.read_bytes())
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@localhost",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "test",
        ],
        cwd=tmp_path,
        check=True,
    )
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path).decode().strip()
    report = evidence(tmp_path, app, sha, "second", "sha256:" + "7" * 64, digest.hexdigest())
    assert report["state"] == "not-qualified" and report["reason"] == reason
    assert "graph" not in report and "execution_profile" not in report


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"revision='first'\ndown_revision=None\n", ("first", None)),
        (
            b"revision: str='second'\ndown_revision: str='first'\nbranch_labels=()\n",
            ("second", "first"),
        ),
        (
            b"revision='first'\ndown_revision=None\ndepends_on=[]\nbranch_labels=None\n",
            ("first", None),
        ),
    ],
)
def test_literal_metadata_still_accepts_plain_and_annotated_declarations(body, expected):
    assert _literal_edge(body) == expected


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            b"revision='first'\ndown_revision=None\nrevision='second'\n",
            "ambiguous migration metadata",
        ),
        (b"revision: str\ndown_revision=None\n", "ambiguous migration metadata"),
        (
            b"revision='first'\ndown_revision=None\nif True: revision='second'\n",
            "dynamic migration metadata",
        ),
        (
            b"revision='first'\ndown_revision=None\ndel down_revision\n",
            "dynamic migration metadata",
        ),
        (b"revision=alias='first'\ndown_revision=None\n", "dynamic migration metadata"),
        (b"revision='first'\ndown_revision=('a','b')\n", "unqualified revision graph"),
        (
            b"revision='first'\ndown_revision=None\nbranch_labels=('branch',)\n",
            "unqualified revision graph",
        ),
        (b"revision='bad/rev'\ndown_revision=None\n", "unqualified revision graph"),
    ],
)
def test_literal_metadata_still_refuses_ambiguous_dynamic_or_unqualified_declarations(
    body, message
):
    with pytest.raises(ValueError, match=message):
        _literal_edge(body)


@pytest.mark.parametrize("app", ["mp", "sso"])
def test_checked_source_stream_preserves_transport_order_and_ignores_nonpython_bytes(
    monkeypatch, app
):
    prefix = CONFIG[app][0]
    ini_path = prefix + ".ini"
    sources = {
        prefix + "/versions/1.py": b"revision='one'\ndown_revision=None\n",
        prefix + "/env.py": b"# environment",
        prefix + "/README": b"nonpython inventory is still read and size-checked",
        ini_path: b"[alembic]\nscript_location=alembic\n",
    }
    # Reverse the input to prove pathname-component ordering, not ls-tree order.
    entries = [(name, name, len(raw)) for name, raw in reversed(list(sources.items()))]
    monkeypatch.setattr(publisher, "_git", lambda _root, *args: sources[args[-1]])
    rows, ini, digest = publisher._SourceAccumulator(app, prefix, ini_path).read(None, entries)
    expected = hashlib.sha256()
    for name in sorted(sources, key=lambda value: tuple(value.split("/"))):
        if name.endswith(".py"):
            expected.update(name.encode() + (b"\0" if app == "mp" else b"") + sources[name])
    if app == "mp":
        expected.update(sources[ini_path])
    assert digest == expected.hexdigest() and ini == sources[ini_path]
    assert [row["revision"] for row in rows] == ["one"]


def test_unsupported_revision_stops_stream_before_later_objects(monkeypatch):
    raw = b"revision='one'\ndown_revision=('a','b')\n"
    calls = []

    def read(_root, *args):
        calls.append(args[-1])
        return raw

    monkeypatch.setattr(publisher, "_git", read)
    entries = [("alembic/versions/1.py", "one", len(raw)), ("z/invalid", "later", len(raw))]
    assert publisher._SourceAccumulator("mp", "alembic", "alembic.ini").read(None, entries) is None
    assert calls == ["one"]


@pytest.mark.parametrize(
    ("name", "size", "reason"),
    [
        ("alembic/README", 2, "incomplete Git object"),
        ("unknown/README", 1, "unexpected migration source path"),
    ],
)
def test_checked_stream_refuses_size_and_path_even_for_nonpython(monkeypatch, name, size, reason):
    monkeypatch.setattr(publisher, "_git", lambda *_: b"x")
    with pytest.raises(ValueError, match=reason):
        publisher._SourceAccumulator("mp", "alembic", "alembic.ini").read(
            None, [(name, "blob", size)]
        )
