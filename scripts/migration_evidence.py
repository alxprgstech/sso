"""Non-executable migration source evidence. Does not authorize live DDL.

Build from immutable Git objects, not ignored/untracked checkout files. The
outer verified artifact binds this declaration to a Docker archive config ID.
Validation of the loaded image, role grants, live history, backup and recovery
is a separate operator duty. This file is deliberately dependency-free.
"""

from __future__ import annotations

import ast
import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "alxprgs.migration-evidence/v1"
REV = re.compile(r"[A-Za-z0-9_]{1,128}")
HEX = re.compile("[0-9a-f]{40}")
CONFIG = {
    "mp": ("alembic", "src/mp", "app", "mp_migrator", "DATABASE_URL"),
    "sso": ("backend/alembic", "backend/app", "backend", "sso_migrator", "DATABASE_URL_SYNC"),
}


def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-replace-objects", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=30
    )


_METADATA_KEYS = frozenset({"revision", "down_revision", "depends_on", "branch_labels"})


def _direct_assignment_target(stmt):
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        return stmt.targets[0]
    if isinstance(stmt, ast.AnnAssign):
        return stmt.target
    return None


def _literal_declarations(tree):
    declarations = {}
    seen = set()
    for stmt in tree.body:
        target = _direct_assignment_target(stmt)
        if not isinstance(target, ast.Name) or target.id not in _METADATA_KEYS:
            continue
        if target.id in declarations or stmt.value is None:
            raise ValueError("ambiguous migration metadata")
        declarations[target.id] = ast.literal_eval(stmt.value)
        seen.add(id(target))
    return declarations, seen


def _metadata_write(node):
    return (
        isinstance(node, ast.Name)
        and isinstance(node.ctx, (ast.Store, ast.Del))
        and node.id in _METADATA_KEYS
    )


def _reject_dynamic_metadata(tree, seen):
    for node in ast.walk(tree):
        if _metadata_write(node) and id(node) not in seen:
            raise ValueError("dynamic migration metadata")


def _valid_revision(value):
    return isinstance(value, str) and REV.fullmatch(value) is not None


def _required_revision(value):
    if not _valid_revision(value):
        raise ValueError("unqualified revision graph")
    return value


def _require_linear_metadata(declarations):
    if any(declarations.get(k) not in (None, (), []) for k in ("depends_on", "branch_labels")):
        raise ValueError("unqualified revision graph")


def _revision_pair(declarations):
    rev, parent = declarations["revision"], declarations["down_revision"]
    rev = _required_revision(rev)
    if parent is not None:
        parent = _required_revision(parent)
    _require_linear_metadata(declarations)
    return rev, parent


def _literal_edge(blob: bytes):
    """Only direct top-level literal declarations; never import a migration."""
    tree = ast.parse(blob)
    declarations, seen = _literal_declarations(tree)
    _reject_dynamic_metadata(tree, seen)
    return _revision_pair(declarations)


def _inventory_entry(entry: bytes) -> tuple[str, str, int] | None:
    meta, name = entry.split(b"\t", 1)
    mode, kind, oid, size = meta.split()
    path = name.decode("utf-8")
    if mode not in (b"100644", b"100755") or kind != b"blob":
        return None
    object_id = oid.decode()
    if not HEX.fullmatch(object_id):
        return None
    object_size = int(size)
    if object_size > 2 * 1024**2:
        return None
    return path, object_id, object_size


def _source_inventory(root: Path, commit: str, prefix: str, ini_path: str):
    """Check Git modes, object sizes and cumulative inventory before reading blobs."""
    total = 0
    data = _git(root, "ls-tree", "-r", "-l", "-z", commit, "--", prefix, ini_path)
    entries = []
    for entry in data.rstrip(b"\0").split(b"\0"):
        source = _inventory_entry(entry)
        if source is None or len(entries) >= 1024:
            return None
        total += source[2]
        if total > 32 * 1024**2:
            return None
        entries.append(source)
    return entries


def _revision_row(name: str, raw: bytes):
    if name.endswith("/__init__.py") and not ast.parse(raw).body:
        return None
    rev, parent = _literal_edge(raw)
    return {
        "revision": rev,
        "parent": parent,
        "path": name,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _source_kind(name: str, prefix: str, ini_path: str) -> str:
    if name == ini_path:
        return "configuration"
    if not name.startswith(prefix + "/"):
        raise ValueError("unexpected migration source path")
    if not name.endswith(".py"):
        return "other"
    return "revision" if name.startswith(prefix + "/versions/") else "python"


def _checked_sources(root: Path, prefix: str, ini_path: str, entries):
    # pathlib.Path ordering used by both transport publishers compares path components.
    for name, oid, size in sorted(entries, key=lambda row: tuple(row[0].split("/"))):
        raw = _git(root, "cat-file", "blob", oid)
        if len(raw) != size:
            raise ValueError("incomplete Git object")
        yield _source_kind(name, prefix, ini_path), name, raw


def _record_revision(rows, name: str, raw: bytes) -> bool:
    try:
        row = _revision_row(name, raw)
    except (ValueError, KeyError, TypeError, SyntaxError, RecursionError):
        return False
    if row is not None:
        rows.append(row)
    return True


class _SourceAccumulator:
    """Read one publisher-specific source stream and collect its graph and digests."""

    def __init__(self, app: str, prefix: str, ini_path: str):
        self.app = app
        self.prefix = prefix
        self.ini_path = ini_path
        self.separator = b"\0" if app == "mp" else b""
        self.published = hashlib.sha256()
        self.rows = []
        self.ini = None

    def _record_python(self, kind: str, name: str, raw: bytes) -> bool:
        self.published.update(name.encode() + self.separator + raw)
        if kind == "revision":
            return _record_revision(self.rows, name, raw)
        return True

    def accept(self, kind: str, name: str, raw: bytes) -> bool:
        if kind == "configuration":
            self.ini = raw
            return True
        if kind == "other":
            return True
        return self._record_python(kind, name, raw)

    def finish(self):
        if self.ini is None:
            raise ValueError("alembic.ini missing")
        if self.app == "mp":
            self.published.update(self.ini)
        return self.rows, self.ini, self.published.hexdigest()

    def read(self, root: Path, entries):
        """Stream only bounded, verified Git objects, in the transport digest order."""
        for kind, name, raw in _checked_sources(root, self.prefix, self.ini_path, entries):
            if not self.accept(kind, name, raw):
                return None
        return self.finish()


def _source_tree_digest(entries, ini_path: str) -> str:
    complete = hashlib.sha256()
    for name, oid, _size in sorted(entries):
        if name != ini_path:
            complete.update(name.encode() + b"\0" + oid.encode() + b"\0")
    return complete.hexdigest()


def _walk_parent_chain(parents, head: str):
    """Return reached revisions only when the chain terminates at a root."""
    seen = set()
    current = head
    while current is not None:
        if current not in parents:
            return None
        if current in seen:
            return None
        seen.add(current)
        current = parents[current]
    return seen


def _linear_history(rows, head: str) -> bool:
    parents = {r["revision"]: r["parent"] for r in rows}
    seen = _walk_parent_chain(parents, head)
    if seen is None:
        return False
    if not rows:
        return False
    return len(seen) == len(rows)


@dataclass(frozen=True, slots=True)
class _MigrationIdentity:
    """Immutable outer artifact identity, before inspecting any migration source."""

    app: str
    commit: str
    head: str
    image: str
    transport_digest: str

    def validate(self) -> None:
        checks = (
            (HEX, self.commit),
            (REV, self.head),
            (re.compile("sha256:[0-9a-f]{64}"), self.image),
            (re.compile("[0-9a-f]{64}"), self.transport_digest),
        )
        if not all(pattern.fullmatch(value) for pattern, value in checks):
            raise ValueError("invalid outer migration identity")


def _bind_source_identity(root: Path, identity: _MigrationIdentity) -> dict:
    _, python_path, role, _, _ = CONFIG[identity.app]
    identity.validate()
    root_tree = _git(root, "rev-parse", identity.commit + "^{tree}").decode().strip()
    app_tree = _git(root, "rev-parse", identity.commit + ":" + python_path).decode().strip()
    if not HEX.fullmatch(root_tree) or not HEX.fullmatch(app_tree):
        raise ValueError("invalid source tree binding")
    return {
        "schema": SCHEMA,
        "app": identity.app,
        "commit": identity.commit,
        "head": identity.head,
        "git_tree": root_tree,
        "application_tree": app_tree,
        "image_role": role,
        "image_config": identity.image,
        "migrations": identity.transport_digest,
    }


def _qualify_source(root: Path, identity: _MigrationIdentity) -> dict:
    """Describe a verified, linear graph or a specific fail-closed refusal."""
    prefix, _, _, db_role, url_name = CONFIG[identity.app]
    ini_path = prefix + ".ini"
    entries = _source_inventory(root, identity.commit, prefix, ini_path)
    if entries is None:
        return {"state": "not-qualified", "reason": "unsupported-source-inventory"}
    sources = _SourceAccumulator(identity.app, prefix, ini_path).read(root, entries)
    if sources is None:
        return {"state": "not-qualified", "reason": "unsupported-revision-metadata"}
    rows, ini, published_digest = sources
    if published_digest != identity.transport_digest:
        raise ValueError("published migration digest is not the committed source")
    if not _linear_history(rows, identity.head):
        return {"state": "not-qualified", "reason": "nonlinear-or-incomplete-graph"}
    return {
        "state": "source-described",
        "source_tree_digest": _source_tree_digest(entries, ini_path),
        "ini_sha256": hashlib.sha256(ini).hexdigest(),
        "graph": sorted(rows, key=lambda r: r["revision"]),
        "execution_profile": {
            "argv": ["alembic", "upgrade", identity.head],
            "db_role": db_role,
            "url_env": url_name,
            "postcondition": "operator-reviewed/v1",
        },
    }


def evidence(
    root: Path, app: str, commit: str, head: str, image: str, transport_digest: str
) -> dict:
    identity = _MigrationIdentity(app, commit, head, image, transport_digest)
    common = _bind_source_identity(root, identity)
    return {**common, **_qualify_source(root, identity)}
