"""Canonical email and explicit username rules shared by every identity path."""

from __future__ import annotations

import re

from app.core.limits import EMAIL_MAX_LENGTH, USERNAME_MAX_LENGTH

USERNAME_MIN_LENGTH = 3
EMAIL_MIN_LENGTH = 5
USERNAME_PATTERN = r"^[a-zA-Z0-9_-]+$"
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
USERNAME_RE = re.compile(USERNAME_PATTERN)
EMAIL_RE = re.compile(EMAIL_PATTERN)
IDENTIFIER_MAX_LENGTH = max(USERNAME_MAX_LENGTH, EMAIL_MAX_LENGTH)


def canonical_email(value: str) -> str:
    """The single persisted/searched email representation: trimmed lowercase."""
    return value.strip().lower()


def normalize_username(value: str) -> str:
    """Usernames are case-sensitive, but surrounding whitespace is never identity."""
    return value.strip()


def validate_email(value: str) -> str:
    canonical = canonical_email(value)
    if (
        len(canonical) < EMAIL_MIN_LENGTH
        or len(canonical) > EMAIL_MAX_LENGTH
        or not EMAIL_RE.fullmatch(canonical)
    ):
        raise ValueError("Некорректный формат email")
    return canonical


def validate_username(value: str) -> str:
    cleaned = normalize_username(value)
    if (
        len(cleaned) < USERNAME_MIN_LENGTH
        or len(cleaned) > USERNAME_MAX_LENGTH
        or not USERNAME_RE.fullmatch(cleaned)
    ):
        raise ValueError(
            "Имя пользователя должно содержать от 3 до 64 символов a-z, A-Z, 0-9, _ или -"
        )
    return cleaned
