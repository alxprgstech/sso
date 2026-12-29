"""One private JSON request/response per process; no logging. Isolated OP only."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from alxprgs_sso import ProtocolError, SSOClient, SSOError, StepUpRequest
from contract_process import ClientIdentity, LocalTransport, error_code, isolated_client


async def _authorize(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    await client.discovery()
    url, verifier, state, nonce = client.start_authorization(
        request["redirect_uri"], scope=request.get("scope", "openid profile email")
    )
    return dict(url=url, state=state, nonce=nonce, verifier=verifier)


async def _exchange(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    info = await client.handle_web_callback(
        request["code"],
        request["state"],
        request.get("expected_state", request["state"]),
        request["verifier"],
        request["redirect_uri"],
        request["nonce"],
        request.get("max_age"),
    )
    return {
        "access_token": info.access_token,
        "id_token": info.id_token,
        "refresh_token": info.refresh_token,
        "expires_in": info.expires_in,
    }


async def _refresh(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    return (
        await client.refresh(
            request["refresh_token"], expected_subject=request.get("expected_subject")
        )
    ).model_dump()


async def _revoke(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    if not await client.revoke_token(
        request["token"], request.get("token_type_hint", "refresh_token")
    ):
        raise ProtocolError("Revocation refused")
    return {}


async def _userinfo(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    return {"sub": (await client.userinfo(request["access_token"])).sub}


async def _step_create(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    result = await client.create_step_up_request(
        subject=request["subject"],
        action=request["action"],
        assurance=request["assurance"],
        payload_hash=request["payload_hash"],
        redirect_uri=request["redirect_uri"],
        description=request["description"],
        ttl_seconds=request.get("ttl_seconds", 300),
    )
    return {
        "request_token": result.request_token,
        "state": result.state,
        "request": result.model_dump(mode="json"),
    }


async def _step_redeem(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    verified = await client.consume_step_up_proof(
        code=request["code"],
        state=request["state"],
        request=StepUpRequest.model_validate(request["request"]),
        expected_subject=request["subject"],
    )
    return {"sub": verified.claims.sub, "action": verified.claims.action}


async def _logout(client: SSOClient, request: dict[str, Any]) -> dict[str, Any]:
    return {
        "url": client.create_logout_url(
            request["id_token"], request.get("post_logout_redirect_uri"), request.get("state")
        )
    }


_OPERATIONS = {
    "authorize": _authorize,
    "exchange": _exchange,
    "refresh": _refresh,
    "revoke": _revoke,
    "userinfo": _userinfo,
    "step_create": _step_create,
    "step_redeem": _step_redeem,
    "logout": _logout,
}


async def run(request: dict[str, Any]) -> dict[str, Any]:
    async with isolated_client(
        LocalTransport(request["transport"], request.get("frontend_url")),
        ClientIdentity(request["issuer"], request["audience"], request.get("secret")),
    ) as client:
        name = request["op"]
        operation = _OPERATIONS.get(name) if isinstance(name, str) else None
        if operation is None:
            raise ValueError("Unrecognized operation")
        return await operation(client, request)


if __name__ == "__main__":
    try:
        result = asyncio.run(run(json.load(sys.stdin)))
    except SSOError as exc:
        result = {"error": error_code(exc)}
    print(json.dumps(result))
