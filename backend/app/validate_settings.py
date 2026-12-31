"""Изолированная проверка runtime Settings перед развёртыванием (CTL #27)."""
from __future__ import annotations

import contextlib
import json
import os
import sys


def main() -> int:
    result = "invalid"
    if len(sys.argv) == 1:
        try:
            # Settings import/validation only: never application startup, a DB
            # connection, mail transport or a migration. Discard diagnostics:
            # settings errors can contain credentials or multiline key material.
            with open(os.devnull, "w", encoding="utf-8") as sink:
                with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                    from app.config import get_settings

                    if get_settings().ENVIRONMENT == "production":
                        result = "valid"
        except Exception:
            pass
    print(json.dumps({
        "schema": "alxprgs.runtime-settings-validation/v1",
        "application": "sso",
        "status": result,
    }, separators=(",", ":"), sort_keys=True))
    return 0 if result == "valid" else 1


if __name__ == "__main__":
    raise SystemExit(main())
