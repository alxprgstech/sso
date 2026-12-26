"""RP-owned browser correlation; the SDK never stores flows implicitly."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

from .exceptions import ConfigurationError


@dataclass(frozen=True, slots=True)
class AuthorizationFlow:
    # Even the authorization URL includes the browser's state/nonce.
    url: str = field(repr=False)
    redirect_uri: str
    verifier: str = field(repr=False)
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    max_age: int | None = None


class FlowStore(Protocol):
    async def put(self, browser: str, flow: AuthorizationFlow) -> None: ...

    async def take(self, browser: str, state: str) -> AuthorizationFlow | None:
        """Atomically fetch and delete one unexpired flow for this browser."""
        ...


class InMemoryFlowStore:
    """Single event loop, single process, development only. No implicit eviction."""

    def __init__(self, *, capacity: int = 1024, ttl_seconds: int = 300) -> None:
        if not 1 <= capacity <= 10000 or not 1 <= ttl_seconds <= 600:
            raise ConfigurationError("Invalid development flow store bounds")
        self._data: dict[tuple[str, str], tuple[float, AuthorizationFlow]] = {}
        self._capacity = capacity
        self._ttl = ttl_seconds

    async def put(self, browser: str, flow: AuthorizationFlow) -> None:
        if not browser or not flow.state:
            raise ConfigurationError("Missing browser binding")
        now = time.monotonic()
        self._data = {k: v for k, v in self._data.items() if v[0] > now}
        key = (browser, flow.state)
        if key in self._data or len(self._data) >= self._capacity:
            raise ConfigurationError("Development flow store collision or full")
        self._data[key] = (now + self._ttl, flow)

    async def take(self, browser: str, state: str) -> AuthorizationFlow | None:
        record = self._data.pop((browser, state), None)
        return record[1] if record and record[0] > time.monotonic() else None
