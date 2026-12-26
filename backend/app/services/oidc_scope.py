"""Canonical OAuth scope grants; only ASCII SPACE separates RFC 6749 scope tokens."""

import re

from app.core.exceptions import OAuthErrorException

_SCOPE_TOKEN = re.compile(r"[\x21\x23-\x5b\x5d-\x7e]+")


def canonical_scope(raw: str, allowed: str | None) -> str:
    """Preserve first-seen order and never widen the client's current grant."""
    words = dict.fromkeys(word for word in raw.split(" ") if word)
    if (
        len(raw) > 255
        or not words
        or any(not _SCOPE_TOKEN.fullmatch(word) for word in words)
        or not words.keys() <= set((allowed or "").split(" "))
    ):
        raise OAuthErrorException("invalid_scope", "Недопустимый scope для клиента", 400)
    return " ".join(words)
