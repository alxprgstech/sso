"""Private subprocess driver; use the MP checkout's pinned wheel, not the current SDK."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit


async def run(root, params):
    # -I intentionally omits the script directory; admit only the exact
    # trusted test-helper directory, and remove it before loading the MP wheel.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from mp_consumer_pin import reviewed_wheel
    finally:
        sys.path.pop(0)
    wheel = reviewed_wheel(root)
    sys.path[:0] = [str(wheel), str(root / "src")]
    import alxprgs_sso
    from alxprgs_sso import SSOClient, StepUpReplayError, StepUpRequest
    from mp.reset import step_up

    if not Path(alxprgs_sso.__file__).is_relative_to(wheel):
        raise ValueError("Did not load the consumer's wheel")
    base = params["base"]
    if urlsplit(base).hostname != "127.0.0.1" or urlsplit(base).scheme != "http":
        raise ValueError("Disposable loopback provider required")
    sso = SSOClient(
        base,
        params["client"],
        params["secret"],
        expected_issuer=params["issuer"],
        transport_profile="local",
    )
    operation = {
        "subject": params["subject"],
        "action": "members.delete",
        "payload_hash": step_up.intent_hash(params["intent"]),
        "assurance": step_up.REQUIRED_ASSURANCE,
    }
    if params["op"] == "start":
        request = await sso.create_step_up_request(
            redirect_uri=params["callback"],
            description="Подтверждение удаления профиля",
            ttl_seconds=120,
            **operation,
        )
        return request.model_dump(mode="json")
    request = StepUpRequest.model_validate(params["request"])
    try:
        proof = await sso.consume_step_up_proof(
            request=request,
            code=params["code"],
            state=params["state"],
            expected_action=operation["action"],
            expected_subject=operation["subject"],
            expected_payload_hash=operation["payload_hash"],
            expected_assurance=operation["assurance"],
        )
    except StepUpReplayError:
        return {"result": "already_redeemed"}
    claims = step_up.validate_claims(
        proof,
        expected_action=operation["action"],
        expected_subject=operation["subject"],
        expected_payload_hash=operation["payload_hash"],
    )
    return {"result": "verified", "amr": claims["amr"], "acr": claims["acr"]}


if __name__ == "__main__":
    try:
        result = asyncio.run(run(Path(sys.argv[1]).resolve(), json.load(sys.stdin)))
    except Exception as exc:
        # Never serialize exception messages (which may contain tokens or a URL).
        result = {"driver_failure": type(exc).__name__}
    print(json.dumps(result))
