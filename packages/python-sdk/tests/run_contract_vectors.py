"""Differential runner. Outcomes are computed independently of declared expectations."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from alxprgs_sso import SSOClient, SSOError
from contract_process import ClientIdentity, LocalTransport, error_code, isolated_client


async def _observe(client: SSOClient, case: dict, audience: str) -> str:
    token, bindings = case["token"], case["bindings"]
    try:
        if case["kind"] == "access":
            await client.validate_access_token(token, audience=audience)
        elif case["kind"] == "id":
            await client.validate_id_token(
                token, nonce=bindings["nonce"], max_age=bindings.get("max_age")
            )
        elif case["kind"] == "step_up":
            await client.verify_step_up_proof(
                token,
                expected_subject=bindings["subject"],
                expected_action=bindings["action"],
                expected_payload_hash=bindings["payload_hash"],
                expected_assurance=bindings["assurance"],
                expected_nonce=bindings["nonce"],
            )
        else:
            raise ValueError("Unknown vector kind")
        return "ok"
    except SSOError as exc:
        return error_code(exc)


async def run(path: Path, transport: str) -> dict[str, str]:
    bundle = json.loads(path.read_bytes())
    if bundle["version"] != "1":
        raise ValueError("Unsupported vector version")
    outcomes: dict[str, str] = {}
    async with isolated_client(
        LocalTransport(transport), ClientIdentity(bundle["issuer"], bundle["audience"])
    ) as client:
        await client.discovery()
        for case in bundle["cases"]:
            if case["name"] in outcomes:
                raise ValueError("Duplicate case")
            outcomes[case["name"]] = await _observe(client, case, bundle["audience"])
    return outcomes


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(Path(sys.argv[1]), sys.argv[2]))))
