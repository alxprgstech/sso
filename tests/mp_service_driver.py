"""Private acceptance fixture on an empty disposable mp_test only."""

import hashlib
import json
import os
import sys
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def require_test_database():
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["MP_CONTRACT_DATABASE_URL"])
    if (url.drivername, url.host, url.port, url.username, url.database) != (
        "postgresql+psycopg",
        "127.0.0.1",
        5440,
        "mp_test",
        "mp_test",
    ) or url.query:
        raise RuntimeError("Only a dedicated local test database is supported")


def load_reviewed_mp(root):
    # -I intentionally omits the script directory; admit only the exact
    # trusted test-helper directory, and remove it before loading the MP wheel.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from mp_consumer_pin import reviewed_wheel
    finally:
        sys.path.pop(0)
    wheel = reviewed_wheel(root)
    sys.path[:0] = [str(wheel), str(root / "src")]


def fixture_runtime(p):
    from types import SimpleNamespace

    from alxprgs_sso import SSOClient
    from mp.config import Settings
    from mp.db.session import Database
    from mp.members.deletion import MemberDeletionService

    if urlsplit(p["base"]).hostname != "127.0.0.1":
        raise RuntimeError("Loopback provider required")
    marker = hashlib.sha256(p["handle"].encode()).hexdigest()[:16]
    target_name = "Синтетический участник " + marker
    cfg = Settings(
        _env_file=None,
        environment="test",
        database_url=os.environ["MP_CONTRACT_DATABASE_URL"],
        session_secret_key=p["sealkey"],
        web_origin="https://mp.example.test",
        sso_server_url=p["base"],
        sso_transport_profile="local",
        sso_expected_issuer=p["issuer"],
        sso_client_id=p["client"],
        sso_client_secret=p["secret"],
        members_delete_step_up_redirect_uri=p["callback"],
    )
    db = Database(cfg)
    sdk = SSOClient(
        p["base"], p["client"], p["secret"], expected_issuer=p["issuer"], transport_profile="local"
    )
    service = MemberDeletionService(db, cfg, sdk)
    return SimpleNamespace(
        cfg=cfg,
        db=db,
        sdk=sdk,
        service=service,
        target_name=target_name,
        payload=p,
    )


def seed_fixture(runtime):
    from mp.auth.service import digest
    from mp.db.base import utc_now
    from mp.members.service import MemberService
    from mp.models import Member, MemberRole, Role, WebSession
    from sqlalchemy import select

    p, db, target_name = runtime.payload, runtime.db, runtime.target_name
    with db.session() as s, s.begin():
        # A fresh DB is mandatory. Never use an existing account or member.
        if s.scalar(select(Member.id).limit(1)) is not None:
            raise RuntimeError("MP database is not fresh")
        MemberService._seed_roles(s)
        admin = s.scalar(select(Role).where(Role.code == "admin"))
        actor = Member(
            full_name="Синтетический оператор",
            issuer=p["issuer"],
            sub=p["subject"],
            application_status="approved",
        )
        target = Member(full_name=target_name, application_status="pending")
        s.add_all([actor, target])
        s.flush()
        s.add(MemberRole(member_id=actor.id, role_id=admin.id))
        s.add(
            WebSession(
                member_id=actor.id,
                session_handle_hash=digest(p["handle"]),
                csrf_token_hash=digest("synthetic"),
                expires_at=utc_now() + timedelta(minutes=10),
                access_expires_at=utc_now(),
            )
        )
        return {"actor": str(actor.id), "target": str(target.id)}


def start_step_up(runtime, actor, target):
    p, service = runtime.payload, runtime.service
    started = service.start(actor, p["handle"], target)
    return {
        "token": urlsplit(started["authorization_url"]).path.split("/")[-1],
        "grant": started["grant_id"],
    }


def complete_callback(runtime, target, grant):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from mp.members.api import router
    from mp.models import Member, MemberDeletionGrant

    p, db, cfg, sdk = runtime.payload, runtime.db, runtime.cfg, runtime.sdk
    app = FastAPI()
    app.include_router(router)
    app.state.settings = cfg
    app.state.database = db
    app.state.auth = SimpleNamespace(sdk=sdk)
    # Actual FastAPI route and service; no external redirect followed.
    resp = TestClient(app).get(
        "/api/v1/members/deletion/callback", params=p["query"], follow_redirects=False
    )
    with db.session() as s:
        row = s.get(MemberDeletionGrant, grant)
        return {
            "http": resp.status_code,
            "status": row.status,
            "target_exists": s.get(Member, target) is not None,
            "code": parse_qs(urlsplit(resp.headers["location"]).query).get("code", [""])[0],
        }


def finish_deletion(runtime, actor, target, grant):
    from mp.domain import Conflict
    from mp.models import AuditEntry, Member, MemberDeletionGrant
    from sqlalchemy import select

    p, db, service, target_name = runtime.payload, runtime.db, runtime.service, runtime.target_name
    with db.session() as s:
        if (
            s.get(Member, target).full_name != target_name
            or s.get(MemberDeletionGrant, grant).status != "verified"
        ):
            raise RuntimeError("Not a verified synthetic target of this run")
    try:
        service.delete(actor, p["handle"], target, grant, "Неверное имя")
    except Conflict:
        pass
    else:
        raise AssertionError("confirmation")
    service.delete(actor, p["handle"], target, grant, target_name)
    with db.session() as s:
        status = s.get(MemberDeletionGrant, grant).status
        return {
            "status": status,
            "absent": s.get(Member, target) is None,
            "audit": s.scalar(
                select(AuditEntry.id).where(
                    AuditEntry.actor_member_id == actor, AuditEntry.action == "member.deleted"
                )
            )
            is not None,
        }


def run(root, p):
    require_test_database()
    load_reviewed_mp(root)
    runtime = fixture_runtime(p)
    operation = p["op"]
    if operation == "seed":
        return seed_fixture(runtime)
    actor, target = uuid.UUID(p["actor"]), uuid.UUID(p["target"])
    if operation == "start":
        return start_step_up(runtime, actor, target)
    grant = uuid.UUID(p["grant"])
    if operation == "callback":
        return complete_callback(runtime, target, grant)
    if operation == "finish":
        return finish_deletion(runtime, actor, target, grant)
    raise ValueError("bad op")


if __name__ == "__main__":
    try:
        result = run(Path(sys.argv[1]).resolve(), json.load(sys.stdin))
    except Exception as exc:
        result = {"driver_failure": type(exc).__name__}
    print(json.dumps(result))
