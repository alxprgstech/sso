"""Canonical OAuth scope grants; only ASCII SPACE separates RFC 6749 scope tokens."""

import re

from app.core.exceptions import OAuthErrorException

_SCOPE_TOKEN = re.compile(r"[\x21\x23-\x5b\x5d-\x7e]+")


def _invalid_scope() -> OAuthErrorException:
    return OAuthErrorException("invalid_scope", "Недопустимый scope для клиента", 400)


def _scope_token(word: str) -> str:
    if not _SCOPE_TOKEN.fullmatch(word):
        raise _invalid_scope()
    return word


def _parse_scope(raw: str) -> dict[str, None]:
    # Refuse oversized input before allocating tokens or validating them.
    if len(raw) > 255:
        raise _invalid_scope()
    words = dict.fromkeys(_scope_token(word) for word in raw.split(" ") if word)
    if not words:
        raise _invalid_scope()
    return words


def canonical_scope(raw: str, allowed: str | None) -> str:
    """Preserve first-seen order and never widen the client's current grant."""
    words = _parse_scope(raw)
    if not words.keys() <= set((allowed or "").split(" ")):
        raise _invalid_scope()
    return " ".join(words)
