"""Differential runner. Outcomes are computed independently of declared expectations."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from alxprgs_sso import SSOError
from contract_process import error_code, isolated_client


async def run(path: Path, transport: str) -> dict[str, str]:
    bundle = json.loads(path.read_bytes())
    if bundle["version"] != "1":
        raise ValueError("Unsupported vector version")
    outcomes: dict[str, str] = {}
    async with isolated_client(transport, bundle["issuer"], bundle["audience"]) as client:
        await client.discovery()
        for case in bundle["cases"]:
            if case["name"] in outcomes:
                raise ValueError("Duplicate case")
            token, b = case["token"], case["bindings"]
            try:
                if case["kind"] == "access":
                    await client.validate_access_token(token, audience=bundle["audience"])
                elif case["kind"] == "id":
                    await client.validate_id_token(
                        token, nonce=b["nonce"], max_age=b.get("max_age")
                    )
                elif case["kind"] == "step_up":
                    await client.verify_step_up_proof(
                        token,
                        expected_subject=b["subject"],
                        expected_action=b["action"],
                        expected_payload_hash=b["payload_hash"],
                        expected_assurance=b["assurance"],
                        expected_nonce=b["nonce"],
                    )
                else:
                    raise ValueError("Unknown vector kind")
                outcome = "ok"
            except SSOError as exc:
                outcome = error_code(exc)
            outcomes[case["name"]] = outcome
    return outcomes


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(Path(sys.argv[1]), sys.argv[2]))))
