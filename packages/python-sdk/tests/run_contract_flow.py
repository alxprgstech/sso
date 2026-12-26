"""One private JSON request/response per process; no logging. Isolated OP only."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from alxprgs_sso import ProtocolError, SSOError, StepUpRequest
from contract_process import error_code, isolated_client


async def run(r: dict[str, Any]) -> dict[str, Any]:
    async with isolated_client(
        r["transport"], r["issuer"], r["audience"], r.get("secret"), r.get("frontend_url")
    ) as c:
        op = r["op"]
        if op == "authorize":
            await c.discovery()
            url, verifier, state, nonce = c.start_authorization(
                r["redirect_uri"], scope=r.get("scope", "openid profile email")
            )
            return dict(url=url, state=state, nonce=nonce, verifier=verifier)
        if op == "exchange":
            info = await c.handle_web_callback(
                r["code"],
                r["state"],
                r.get("expected_state", r["state"]),
                r["verifier"],
                r["redirect_uri"],
                r["nonce"],
                r.get("max_age"),
            )
            return {
                "access_token": info.access_token,
                "id_token": info.id_token,
                "refresh_token": info.refresh_token,
                "expires_in": info.expires_in,
            }
        if op == "refresh":
            return (
                await c.refresh(r["refresh_token"], expected_subject=r.get("expected_subject"))
            ).model_dump()
        if op == "revoke":
            if not await c.revoke_token(r["token"], r.get("token_type_hint", "refresh_token")):
                raise ProtocolError("Revocation refused")
            return {}
        if op == "userinfo":
            return {"sub": (await c.userinfo(r["access_token"])).sub}
        if op == "step_create":
            req = await c.create_step_up_request(
                subject=r["subject"],
                action=r["action"],
                assurance=r["assurance"],
                payload_hash=r["payload_hash"],
                redirect_uri=r["redirect_uri"],
                description=r["description"],
                ttl_seconds=r.get("ttl_seconds", 300),
            )
            return {
                "request_token": req.request_token,
                "state": req.state,
                "request": req.model_dump(mode="json"),
            }
        if op == "step_redeem":
            verified = await c.consume_step_up_proof(
                code=r["code"],
                state=r["state"],
                request=StepUpRequest.model_validate(r["request"]),
                expected_subject=r["subject"],
            )
            return {"sub": verified.claims.sub, "action": verified.claims.action}
        if op == "logout":
            return {
                "url": c.create_logout_url(
                    r["id_token"], r.get("post_logout_redirect_uri"), r.get("state")
                )
            }
        raise ValueError("Unrecognized operation")


if __name__ == "__main__":
    try:
        result = asyncio.run(run(json.load(sys.stdin)))
    except SSOError as exc:
        result = {"error": error_code(exc)}
    print(json.dumps(result))
