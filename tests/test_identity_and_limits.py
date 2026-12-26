"""Shared identity rules and schema limits stay aligned with PostgreSQL columns."""

from __future__ import annotations

import pytest
from app.core.identity import canonical_email, validate_email, validate_username
from app.core.limits import (
    EMAIL_MAX_LENGTH,
    OIDC_CLIENT_NAME_MAX_LENGTH,
    OIDC_REDIRECT_URI_MAX_LENGTH,
    PASSKEY_NAME_MAX_LENGTH,
    ROLE_NAME_MAX_LENGTH,
    USERNAME_MAX_LENGTH,
)
from app.models.mfa import EmailVerificationToken, WebAuthnCredential
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.models.user import Role, User
from app.schemas.admin import (
    AdminClientCreateRequest,
    AdminUserCreateRequest,
    AdminUserUpdateRequest,
)
from app.schemas.auth import LoginRequest, RegisterRequest
from app.schemas.mfa import (
    EmailVerificationCodeConfirmRequest,
    EmailVerificationRequest,
    PasskeyRegistrationVerifyRequest,
)
from pydantic import ValidationError

PASSWORD = "SyntheticIdentityPassword2026!"  # pragma: allowlist secret -- synthetic fixture


def email_of_length(length: int, *, mixed_case: bool = False) -> str:
    domain = "@example.test"
    local = "a" * (length - len(domain))
    value = local + domain
    assert len(value) == length
    return value.upper() if mixed_case else value


def test_shared_limit_constants_match_orm_columns():
    assert User.__table__.c.username.type.length == USERNAME_MAX_LENGTH == 64
    assert User.__table__.c.email.type.length == EMAIL_MAX_LENGTH == 255
    assert Role.__table__.c.name.type.length == ROLE_NAME_MAX_LENGTH == 50
    assert OIDCClient.__table__.c.client_name.type.length == OIDC_CLIENT_NAME_MAX_LENGTH == 128
    assert OIDCRedirectUri.__table__.c.uri.type.length == OIDC_REDIRECT_URI_MAX_LENGTH == 512
    assert WebAuthnCredential.__table__.c.name.type.length == PASSKEY_NAME_MAX_LENGTH == 128
    assert EmailVerificationToken.__table__.c.email.type.length == EMAIL_MAX_LENGTH == 255


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("  User@Example.Test  ", "user@example.test"),
        ("ALICE@ALXPRGS.TECH", "alice@alxprgs.tech"),
    ],
)
def test_canonical_email_trims_and_lowercases(raw, expected):
    assert canonical_email(raw) == expected
    assert validate_email(raw) == expected


def test_identity_validators_enforce_limits_and_patterns():
    assert validate_username("  Mixed_Case-1  ") == "Mixed_Case-1"
    assert validate_email(email_of_length(255)) == email_of_length(255)
    with pytest.raises(ValueError):
        validate_email(email_of_length(256))
    with pytest.raises(ValueError):
        validate_email("bad")
    with pytest.raises(ValueError):
        validate_username("ab")
    with pytest.raises(ValueError):
        validate_username("a" * 65)
    with pytest.raises(ValueError):
        validate_username("bad name")


def test_login_identifier_accepts_full_email_length_without_changing_username_case():
    long_email = email_of_length(255, mixed_case=True)
    payload = LoginRequest(username=long_email, password="x")
    assert len(payload.username) == 255
    with pytest.raises(ValidationError):
        LoginRequest(username="x" * 256, password="x")
    with pytest.raises(ValidationError):
        LoginRequest(username="", password="x")


def test_registration_schema_canonicalizes_email_and_preserves_username_case():
    payload = RegisterRequest(
        username="Mixed_Case",
        email="  ".strip() + "Mixed.Case@Example.Test",
        password=PASSWORD,
        confirm_password=PASSWORD,
        terms_accepted=True,
        data_processing_consent=True,
        legal_versions={"terms": "v1"},
    )
    assert payload.username == "Mixed_Case"
    assert payload.email == "mixed.case@example.test"
    boundary = RegisterRequest(
        username="Valid_User",
        email=email_of_length(255),
        password=PASSWORD,
        confirm_password=PASSWORD,
        terms_accepted=True,
        data_processing_consent=True,
        legal_versions={"terms": "v1"},
    )
    assert len(boundary.email) == 255
    with pytest.raises(ValidationError):
        RegisterRequest(
            username="Valid_User",
            email=email_of_length(256),
            password=PASSWORD,
            confirm_password=PASSWORD,
            terms_accepted=True,
            data_processing_consent=True,
            legal_versions={"terms": "v1"},
        )


def test_admin_user_schemas_validate_identity_and_role_items():
    created = AdminUserCreateRequest(
        username="Admin_Case",
        email="Admin@Example.Test",
        password=PASSWORD,
        roles=["x" * ROLE_NAME_MAX_LENGTH],
    )
    assert created.username == "Admin_Case"
    assert created.email == "admin@example.test"
    assert len(created.roles[0]) == 50
    with pytest.raises(ValidationError):
        AdminUserCreateRequest(
            username="Admin_User",
            email="admin@example.test",
            password=PASSWORD,
            roles=["x" * 51],
        )
    with pytest.raises(ValidationError):
        AdminUserCreateRequest(
            username="Bad Name",
            email="admin@example.test",
            password=PASSWORD,
        )
    with pytest.raises(ValidationError):
        AdminUserCreateRequest(
            username="Admin_User",
            email="not-an-email",
            password=PASSWORD,
        )
    updated = AdminUserUpdateRequest(email="New@Example.Test")
    assert updated.email == "new@example.test"
    with pytest.raises(ValidationError):
        AdminUserUpdateRequest(roles=["x" * 51])
    with pytest.raises(ValidationError):
        AdminUserUpdateRequest(email=email_of_length(256))


def test_redirect_uris_and_client_name_match_postgresql_limits():
    uri = "https://app.example.test/" + "a" * (OIDC_REDIRECT_URI_MAX_LENGTH - 25)
    assert len(uri) == 512
    created = AdminClientCreateRequest(
        client_name="c" * OIDC_CLIENT_NAME_MAX_LENGTH,
        redirect_uris=[uri],
    )
    assert len(created.redirect_uris[0]) == 512
    with pytest.raises(ValidationError):
        AdminClientCreateRequest(
            client_name="client",
            redirect_uris=["https://app.example.test/" + "a" * 500],
        )
    with pytest.raises(ValidationError):
        AdminClientCreateRequest(
            client_name="c" * 129,
            redirect_uris=["https://app.example.test/callback"],
        )


def test_passkey_name_and_email_verification_match_postgresql_limits():
    assert (
        PasskeyRegistrationVerifyRequest(credential={}, name="p" * PASSKEY_NAME_MAX_LENGTH).name
        == "p" * 128
    )
    with pytest.raises(ValidationError):
        PasskeyRegistrationVerifyRequest(credential={}, name="p" * 129)

    request = EmailVerificationRequest(email="User@Example.Test")
    assert request.email == "user@example.test"
    assert EmailVerificationRequest(email=email_of_length(255)).email == email_of_length(255)
    assert EmailVerificationRequest(email=None).email is None
    with pytest.raises(ValidationError):
        EmailVerificationRequest(email=email_of_length(256))
    with pytest.raises(ValidationError):
        EmailVerificationCodeConfirmRequest(email=email_of_length(256), code="123456")
    with pytest.raises(ValidationError):
        EmailVerificationRequest(email="not-an-email")
