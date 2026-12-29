from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import re
import secrets
import threading
import time
import uuid
import warnings
from datetime import datetime, timezone
from types import TracebackType
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKSet
from pydantic import ValidationError

from alxprgs_sso.exceptions import (
    AuthorizationError,
    ConfigurationError,
    DiscoveryError,
    InvalidTokenError,
    JwksUnavailableError,
    NetworkError,
    ProtocolError,
    StepUpAuthenticationError,
    StepUpBindingError,
    StepUpExpiredError,
    StepUpPolicyError,
    StepUpProtocolError,
    StepUpReplayError,
    StepUpUnavailableError,
    TokenExpiredError,
)
from alxprgs_sso.models import (
    StepUpProof,
    StepUpProofClaims,
    StepUpRequest,
    TokenResponse,
    UserClaims,
    WebSessionInfo,
)
from alxprgs_sso.token_profiles import _validate_access_profile, validate_claims

from .discovery import DiscoveryDocument
from .flow import AuthorizationFlow, FlowStore

STEP_UP_ASSURANCE = {
    "reauth_basic": ({"pwd"}, {"hwk"}),
    "reauth_mfa": ({"hwk"}, {"pwd", "otp"}),
    "reauth_strict": ({"pwd", "hwk"},),
    "reauth_password_mfa": ({"pwd", "otp"}, {"pwd", "hwk"}),
}
STEP_UP_ACTIONS = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,63}$")
PAYLOAD_HASH = re.compile(r"^[0-9a-f]{64}$")
_JOSE_KID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_JOSE_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


class SSOClient:
    """
    Основной клиент взаимодействия с сервером ALXPRGS SSO.
    """

    JWKS_MAX_BYTES = 65536
    # NumericDate is integral; allow only a bounded callback transit interval for
    # max_age=0. The OP still must perform fresh authentication for this request.
    FRESH_AUTH_TRANSIT_SECONDS = 5

    def __init__(
        self,
        server_url: str,
        client_id: str,
        client_secret: str | None = None,
        jwks_cache_ttl_seconds: int = 3600,
        verify_ssl: bool = True,
        expected_issuer: str | None = None,
        expected_audience: str | None = None,
        max_stale_seconds: int = 300,
        transport_profile: str = "strict",
        *,
        step_up_frontend_url: str | None = None,
    ) -> None:
        if transport_profile not in {"strict", "local"} or verify_ssl is not True:
            raise ConfigurationError("HTTPS certificate verification is mandatory")
        self._validate_base_url(server_url, transport_profile)
        if expected_issuer is not None:
            self._validate_base_url(expected_issuer, transport_profile)
        if step_up_frontend_url is not None:
            self._validate_base_url(step_up_frontend_url, transport_profile)
        self._step_up_frontend = step_up_frontend_url
        if not client_id or len(client_id) > 64:
            raise ConfigurationError("Invalid client ID")
        if type(jwks_cache_ttl_seconds) is not int or not 0 <= jwks_cache_ttl_seconds <= 86400:
            raise ConfigurationError("Invalid JWKS cache TTL")
        if type(max_stale_seconds) is not int or not 0 <= max_stale_seconds <= 86400:
            raise ConfigurationError("Invalid JWKS cache stale window")
        self.server_url = server_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.jwks_cache_ttl_seconds = jwks_cache_ttl_seconds
        self.verify_ssl = verify_ssl
        self.expected_issuer = expected_issuer
        self.expected_audience = expected_audience
        self.max_stale_seconds = max_stale_seconds

        self._cached_jwks: dict[str, Any] | None = None
        self._jwks_expires_at: float = 0.0
        self._last_force_refresh_at: float = -float("inf")
        self._last_jwks_network_failure = False
        self._min_force_refresh_interval: float = 5.0

        self._http: httpx.AsyncClient | None = None
        self._jwks_lock = asyncio.Lock()
        self._jwks_task: asyncio.Task[dict[str, Any]] | None = None
        self._jwks_sync_lock = threading.Lock()
        self._discovery_lock = asyncio.Lock()
        self._metadata: DiscoveryDocument | None = None
        self._metadata_expires = 0.0

    @staticmethod
    def _validate_base_url(server_url: str, transport_profile: str) -> None:
        if (
            not isinstance(server_url, str)
            or any(character.isspace() or ord(character) < 32 for character in server_url)
            or "\\" in server_url
        ):
            raise ConfigurationError("Invalid SSO server URL")
        try:
            parsed = urlsplit(server_url)
            hostname = parsed.hostname
            _ = parsed.port
        except ValueError:
            raise ConfigurationError("Invalid SSO server URL") from None
        if (
            not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ConfigurationError("Invalid SSO server URL")
        local = hostname.lower() == "localhost"
        try:
            local = local or ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            pass
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and transport_profile == "local" and local
        ):
            raise ConfigurationError(
                "SSO requires HTTPS; local HTTP requires an explicit loopback profile"
            )

    def _transport(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                verify=True,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(10.0, connect=5.0),
                headers={"Accept-Encoding": "identity"},
                event_hooks={"request": [self._strip_cookies], "response": [self._discard_cookies]},
            )
        return self._http

    @staticmethod
    async def _strip_cookies(request: httpx.Request) -> None:
        # A pooled RP credential transport is shared across end users; never forward cookies.
        request.headers.pop("Cookie", None)

    async def _discard_cookies(self, response: httpx.Response) -> None:
        if self._http is not None:
            self._http.cookies.clear()

    async def aclose(self) -> None:
        refresh = self._jwks_task
        if refresh is not None and not refresh.done():
            refresh.cancel()
            await asyncio.gather(refresh, return_exceptions=True)
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def __aenter__(self) -> SSOClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def _bounded_request(self, method: str, url: str, **kwargs: Any) -> tuple[int, bytes]:
        try:
            async with asyncio.timeout(15):
                async with self._transport().stream(method, url, **kwargs) as resp:
                    if resp.status_code >= 500 or resp.status_code == 429:
                        raise NetworkError("Upstream unavailable")
                    if resp.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ProtocolError("Unexpected content encoding")
                    body = bytearray()
                    async for chunk in resp.aiter_bytes(chunk_size=8192):
                        if len(body) + len(chunk) > self.JWKS_MAX_BYTES:
                            raise ProtocolError("Response exceeds size limit")
                        body.extend(chunk)
                    return resp.status_code, bytes(body)
        except (httpx.HTTPError, TimeoutError):
            raise NetworkError("Upstream unavailable") from None

    async def discovery(self) -> DiscoveryDocument:
        async with self._discovery_lock:
            if self._metadata is not None and time.monotonic() < self._metadata_expires:
                return self._metadata
            status, body = await self._bounded_request(
                "GET", self.server_url + "/.well-known/openid-configuration"
            )
            if status != 200:
                raise DiscoveryError("Discovery document unavailable")
            try:
                raw = json.loads(body)
            except (ValueError, RecursionError):
                raise DiscoveryError("Invalid discovery document") from None
            self._metadata = DiscoveryDocument.parse(
                raw, self.expected_issuer or self.server_url, self.server_url
            )
            self._metadata_expires = time.monotonic() + min(self.jwks_cache_ttl_seconds, 3600)
            return self._metadata

    async def begin_flow(
        self,
        *,
        store: FlowStore,
        browser: str,
        redirect_uri: str,
        scope: str = "openid profile email",
        prompt: str | None = None,
        max_age: int | None = None,
    ) -> AuthorizationFlow:
        metadata = await self.discovery()
        if "openid" not in scope.split():
            raise ConfigurationError("OIDC flow requires openid scope")
        url, verifier, state, nonce = self.start_authorization(
            redirect_uri,
            scope=scope,
            prompt=prompt,
            max_age=max_age,
        )
        url = metadata.authorization_endpoint + "?" + url.split("?", 1)[1]
        flow = AuthorizationFlow(url, redirect_uri, verifier, state, nonce, max_age)
        await store.put(browser, flow)
        return flow

    async def complete_flow(
        self,
        *,
        store: FlowStore,
        browser: str,
        state: str,
        code: str,
    ) -> WebSessionInfo:
        flow = await store.take(browser, state)
        if flow is None:
            raise InvalidTokenError("Unknown or expired browser flow")
        return await self.handle_web_callback(
            code, state, flow.state, flow.verifier, flow.redirect_uri, flow.nonce, flow.max_age
        )

    # --------------------------------------------------------------------------
    # JWKS кэширование (SDK-02)
    # --------------------------------------------------------------------------

    def _stale_jwks(self, now: float) -> dict[str, Any] | None:
        if self._cached_jwks and now < self._jwks_expires_at + self.max_stale_seconds:
            return self._cached_jwks
        return None

    def _cached_for_request(self, now: float, force: bool) -> dict[str, Any] | None:
        if not force:
            return self._cached_jwks if now < self._jwks_expires_at else None
        if now - self._last_force_refresh_at < self._min_force_refresh_interval:
            cached = (
                self._stale_jwks(now)
                if self._last_jwks_network_failure
                else self._cached_jwks
                if now < self._jwks_expires_at
                else None
            )
            if cached:
                return cached
        self._last_force_refresh_at = now
        return None

    def _append_jwks_chunk(self, body: bytearray, chunk: bytes) -> None:
        if len(body) + len(chunk) > self.JWKS_MAX_BYTES:
            raise ValueError("JWKS exceeds response limit")
        body.extend(chunk)

    def _cache_jwks_body(self, body: bytearray, now: float) -> dict[str, Any]:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("Invalid issuer key set")
        self._parse_jwks(data)
        self._last_jwks_network_failure = False
        self._cached_jwks = data
        self._jwks_expires_at = now + self.jwks_cache_ttl_seconds
        return data

    def _jwks_unavailable(self, now: float) -> dict[str, Any]:
        self._last_jwks_network_failure = True
        cached = self._stale_jwks(now)
        if cached:
            return cached
        raise JwksUnavailableError("Не удалось загрузить JWKS") from None

    def _clear_jwks(self) -> None:
        self._cached_jwks = None
        self._jwks_expires_at = 0.0
        self._last_jwks_network_failure = False

    def get_jwks(self, force_refresh: bool = False) -> dict[str, Any]:
        """Fetch bounded JWKS with the same cache and force-refresh limits."""
        with self._jwks_sync_lock:
            now = time.monotonic()
            cached = self._cached_for_request(now, force_refresh)
            if cached:
                return cached
            try:
                with httpx.Client(
                    verify=True,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=httpx.Timeout(10.0, connect=5.0),
                    headers={"Accept-Encoding": "identity"},
                ) as client:
                    with client.stream("GET", f"{self.server_url}/.well-known/jwks.json") as resp:
                        if resp.status_code >= 500 or resp.status_code == 429:
                            return self._jwks_unavailable(time.monotonic())
                        if resp.status_code != 200:
                            self._clear_jwks()
                            raise JwksUnavailableError("JWKS request refused")
                        if resp.headers.get("content-encoding", "identity").lower() != "identity":
                            raise ValueError("Unexpected content encoding")
                        body = bytearray()
                        for chunk in resp.iter_bytes():
                            if time.monotonic() - now >= 15:
                                raise httpx.ReadTimeout("JWKS response deadline")
                            self._append_jwks_chunk(body, chunk)
                    return self._cache_jwks_body(body, time.monotonic())
            except httpx.RequestError:
                return self._jwks_unavailable(time.monotonic())
            except (InvalidTokenError, ValueError, RecursionError):
                self._clear_jwks()
                raise JwksUnavailableError("Invalid issuer key set") from None

    async def get_jwks_async(self, force_refresh: bool = False) -> dict[str, Any]:
        """Share the in-flight fetch, including failure; cancelling a waiter does not abort peers."""
        async with self._jwks_lock:
            task = self._jwks_task
            if task is None or task.done():
                cached = self._cached_for_request(time.monotonic(), force_refresh)
                if cached:
                    return cached
                task = asyncio.create_task(self._refresh_jwks())
                self._jwks_task = task
                task.add_done_callback(self._finish_refresh)
        return await asyncio.shield(task)

    def _finish_refresh(self, task: asyncio.Task[dict[str, Any]]) -> None:
        if self._jwks_task is task:
            self._jwks_task = None
        # A waiter may have been cancelled. Observe failures even when all leave.
        if not task.cancelled():
            task.exception()

    async def _refresh_jwks(self) -> dict[str, Any]:
        try:
            status, raw = await self._bounded_request(
                "GET", f"{self.server_url}/.well-known/jwks.json"
            )
            if status >= 500:
                return self._jwks_unavailable(time.monotonic())
            if status != 200:
                self._clear_jwks()
                raise JwksUnavailableError("JWKS request refused")
            return self._cache_jwks_body(bytearray(raw), time.monotonic())
        except NetworkError:
            return self._jwks_unavailable(time.monotonic())
        except (ProtocolError, InvalidTokenError, ValueError, RecursionError):
            self._clear_jwks()
            raise JwksUnavailableError("Invalid issuer key set") from None

    def _get_signing_key(self, token_or_header: str | dict[str, Any]) -> Any:
        if isinstance(token_or_header, str):
            if len(token_or_header) > 16384:
                raise InvalidTokenError("Превышен допустимый размер JWT")
            try:
                unverified_header = jwt.get_unverified_header(token_or_header)
            except Exception:
                raise InvalidTokenError("Некорректный заголовок JWT") from None
        else:
            unverified_header = token_or_header

        kid = self._trusted_header_kid(unverified_header)
        jwks_data = self.get_jwks()
        jwk_set = self._parse_jwks(jwks_data)

        signing_key = None
        for key in jwk_set.keys:
            if key.key_id == kid:
                signing_key = key
                break

        if not signing_key:
            # Возможно, ключи были ротированы: попробуем обновить кэш JWKS
            jwks_data = self.get_jwks(force_refresh=True)
            jwk_set = self._parse_jwks(jwks_data)
            for key in jwk_set.keys:
                if key.key_id == kid:
                    signing_key = key
                    break

        if not signing_key:
            raise InvalidTokenError("Ключ подписи с указанным kid не найден в JWKS сервера")
        return signing_key

    async def _get_signing_key_async(self, token_or_header: str | dict[str, Any]) -> Any:
        """Async variant used by the transaction proof flow."""
        if isinstance(token_or_header, str):
            if len(token_or_header) > 16384:
                raise InvalidTokenError("Превышен допустимый размер JWT")
            try:
                unverified_header = jwt.get_unverified_header(token_or_header)
            except Exception:
                raise InvalidTokenError("Некорректный заголовок JWT") from None
        else:
            unverified_header = token_or_header
        kid = self._trusted_header_kid(unverified_header)
        jwks_data = await self.get_jwks_async()
        signing_key = self._signing_key_by_id(jwks_data, kid)
        if signing_key is None:
            jwks_data = await self.get_jwks_async(force_refresh=True)
            signing_key = self._signing_key_by_id(jwks_data, kid)
        if signing_key is None:
            raise InvalidTokenError("Ключ подписи с указанным kid не найден в JWKS сервера")
        return signing_key

    def _signing_key_by_id(self, data: dict[str, Any], kid: str) -> Any | None:
        jwk_set = self._parse_jwks(data)
        for key in jwk_set.keys:
            if key.key_id == kid:
                return key
        return None

    @staticmethod
    def _trusted_header_kid(header: dict[str, Any]) -> str:
        kid = header.get("kid")
        if (
            not isinstance(kid, str)
            or not _JOSE_KID.fullmatch(kid)
            or header.get("alg") != "RS256"
            or {"jwk", "jku", "x5u", "crit", "b64"} & header.keys()
        ):
            raise InvalidTokenError("Unsupported JOSE header")
        return kid

    @staticmethod
    def _jwk_uint(value: Any) -> bytes:
        if not isinstance(value, str) or not _JOSE_BASE64URL.fullmatch(value):
            raise ValueError("Invalid JWK integer")
        result = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        # JOSE uses the minimal unsigned, unpadded representation.
        if (
            not result
            or result[0] == 0
            or base64.urlsafe_b64encode(result).decode().rstrip("=") != value
        ):
            raise ValueError("Invalid JWK integer")
        return result

    @staticmethod
    def _parse_jwks(data: dict[str, Any]) -> PyJWKSet:
        try:
            entries = data["keys"]
            if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
                raise ValueError("Invalid key count")
            identifiers = [entry["kid"] for entry in entries]
            if any(
                not isinstance(kid, str) or not _JOSE_KID.fullmatch(kid) for kid in identifiers
            ) or len(set(identifiers)) != len(identifiers):
                raise ValueError("Invalid identifiers")
            if any(
                entry.get("kty") != "RSA"
                or entry.get("alg") != "RS256"
                or entry.get("use") != "sig"
                for entry in entries
            ):
                raise ValueError("Unsupported key profile")
            for entry in entries:
                if {"d", "p", "q", "dp", "dq", "qi", "oth"} & entry.keys() or (
                    "key_ops" in entry and entry["key_ops"] != ["verify"]
                ):
                    raise ValueError("JWK is not a public verification key")
                modulus = SSOClient._jwk_uint(entry["n"])
                exponent = SSOClient._jwk_uint(entry["e"])
                if (
                    not 256 <= len(modulus) <= 1024
                    or int.from_bytes(modulus, "big").bit_length() < 2048
                    or not 1 <= len(exponent) <= 4
                    or int.from_bytes(exponent, "big") < 3
                    or exponent[-1] % 2 == 0
                ):
                    raise ValueError("Invalid RSA parameters")
            result = PyJWKSet.from_dict(data)
            if len(result.keys) != len(entries) or any(
                not isinstance(key.key, rsa.RSAPublicKey) or key.key.key_size < 2048
                for key in result.keys
            ):
                raise ValueError("Invalid RSA key")
            return result
        except (ValueError, TypeError, KeyError, jwt.PyJWTError):
            raise InvalidTokenError("Недопустимый формат JWKS") from None

    # --------------------------------------------------------------------------
    # Валидация токенов (SDK-02, SSO-03)
    # --------------------------------------------------------------------------

    def verify_access_token(
        self,
        token: str,
        expected_audience: str | None = None,
        expected_issuer: str | None = None,
    ) -> UserClaims:
        """
        Валидирует Access Token:
        - Проверяет заголовок и находит ключ kid в JWKS;
        - Проверяет RS256 подпись;
        - Проверяет exp / nbf / iss / aud;
        - Отклоняет ID Token в качестве Access Token (инвариант SSO-03).
        """
        if not token or not isinstance(token, str):
            raise InvalidTokenError("Токен отсутствует или имеет неверный формат")

        signing_key = self._get_signing_key(token)

        return self._decode_access(token, signing_key, expected_audience, expected_issuer)

    async def validate_access_token(self, token: str, *, audience: str) -> UserClaims:
        if not isinstance(audience, str) or not audience.strip():
            raise ConfigurationError("An explicit audience is required")
        if not isinstance(token, str) or not token:
            raise InvalidTokenError("Missing access token")
        return self._decode_access(token, await self._get_signing_key_async(token), audience, None)

    def _decode_access(
        self,
        token: str,
        signing_key: Any,
        expected_audience: str | None,
        expected_issuer: str | None,
    ) -> UserClaims:
        target_issuer = expected_issuer or self.expected_issuer or self.server_url
        target_audience = expected_audience or self.expected_audience or self.client_id
        decode_options: Any = {
            "verify_signature": True,
            "verify_exp": True,
            "verify_nbf": True,
            "verify_iat": True,
            "verify_aud": True,
            "verify_iss": bool(target_issuer),
            "require": ["exp", "iat", "sub", "aud", "iss", "token_use"],
        }

        try:
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                options=decode_options,
                audience=target_audience,
                issuer=target_issuer,
            )
            if payload.get("token_use") == "id_token":
                raise InvalidTokenError("Недопустимо использовать ID Token в качестве Access Token")
            validate_claims(payload, target_audience, "access_token")
        except jwt.ExpiredSignatureError:
            raise TokenExpiredError("Срок действия токена истёк") from None
        except (jwt.InvalidTokenError, ValueError, TypeError):
            raise InvalidTokenError("Недействительная подпись или атрибуты токена") from None

        return UserClaims(
            sub=payload["sub"],
            preferred_username=payload.get("preferred_username"),
            email=payload.get("email"),
            email_verified=bool(payload.get("email_verified", False)),
            roles=list(payload.get("roles", [])),
            scope=payload["scope"],
            amr=payload.get("amr", []),
            acr=payload.get("acr"),
            auth_time=payload.get("auth_time"),
            security_revision=payload.get("security_revision"),
        )

    # --------------------------------------------------------------------------
    # Авторизационный поток Web Application (SDK-04, PKCE S256)
    # --------------------------------------------------------------------------

    def start_authorization(
        self,
        redirect_uri: str,
        scope: str = "openid profile email",
        state: str | None = None,
        nonce: str | None = None,
        prompt: str | None = None,
        max_age: int | None = None,
    ) -> tuple[str, str, str, str]:
        """
        Формирует URL перенаправления пользователя на OIDC Authorization Server (SDK-03, RFC 7636).
        Генерирует PKCE code_verifier, S256 code_challenge, state для защиты от CSRF
        и nonce для криптографической привязки ID токена к сессии браузера.

        Возвращает: (authorization_url, code_verifier, state, nonce)
        """
        code_verifier = secrets.token_urlsafe(64)[:96]
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

        actual_state = state or secrets.token_urlsafe(24)
        actual_nonce = nonce or secrets.token_urlsafe(24)

        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": actual_state,
            "nonce": actual_nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        params.update(self._prompt_parameters(prompt))
        params.update(self._max_age_parameters(max_age))
        url = f"{self.server_url}/oauth/authorize?{urlencode(params)}"
        return url, code_verifier, actual_state, actual_nonce

    @staticmethod
    def _prompt_parameters(prompt: str | None) -> dict[str, str]:
        if prompt is None:
            return {}
        if prompt not in {"login", "none"}:
            raise ConfigurationError("Поддерживаются prompt=login и prompt=none")
        return {"prompt": prompt}

    @staticmethod
    def _max_age_parameters(max_age: int | None) -> dict[str, str]:
        if max_age is None:
            return {}
        if type(max_age) is not int or max_age < 0:
            raise ConfigurationError("max_age должен быть неотрицательным integer")
        return {"max_age": str(max_age)}

    def generate_authorization_url(
        self,
        redirect_uri: str,
        scope: str = "openid profile email",
        state: str | None = None,
    ) -> tuple[str, str, str]:
        """
        Устаревший метод для обратной совместимости. Рекомендуется использовать start_authorization().
        """
        warnings.warn(
            "Use start_authorization or begin_flow with nonce", DeprecationWarning, stacklevel=2
        )
        auth_url, verifier, state_val, _ = self.start_authorization(
            redirect_uri=redirect_uri,
            scope=scope,
            state=state,
        )
        return auth_url, verifier, state_val

    def verify_id_token(
        self,
        id_token: str,
        expected_nonce: str | None = None,
        max_age: int | None = None,
    ) -> dict[str, Any]:
        """
        Валидирует OIDC ID Token (OpenID Connect Core 1.0, SDK-03):
        - Проверка подписи асимметричным ключом RSA через JWKS;
        - Проверка срока действия exp, nbf, iat;
        - Проверка token_use == 'id_token';
        - Проверка соответствия nonce ожидаемому значению из сессии браузера.
        """
        if not id_token or not isinstance(id_token, str):
            raise InvalidTokenError("ID токен отсутствует или имеет неверный формат")

        signing_key = self._get_signing_key(id_token)

        return self._decode_id(id_token, signing_key, expected_nonce, max_age)

    async def validate_id_token(
        self, token: str, *, nonce: str, max_age: int | None = None
    ) -> dict[str, Any]:
        if not isinstance(nonce, str) or not nonce:
            raise ConfigurationError("An explicit nonce is required")
        if not isinstance(token, str) or not token:
            raise InvalidTokenError("Missing ID token")
        return self._decode_id(token, await self._get_signing_key_async(token), nonce, max_age)

    def _decode_id(
        self,
        id_token: str,
        signing_key: Any,
        expected_nonce: str | None,
        max_age: int | None,
    ) -> dict[str, Any]:
        decode_options: Any = {
            "verify_signature": True,
            "verify_exp": True,
            "verify_nbf": True,
            "verify_iat": True,
            "verify_aud": True,
            "verify_iss": True,
            "require": ["exp", "iat", "sub", "aud", "iss", "token_use"],
        }
        target_issuer = self.expected_issuer or self.server_url
        try:
            payload = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
                options=decode_options,
                audience=self.client_id,
                issuer=target_issuer,
            )
            validate_claims(payload, self.client_id, "id_token")
            self._require_id_token_age(payload, max_age)
        except jwt.ExpiredSignatureError:
            raise TokenExpiredError("Срок действия ID токена истёк") from None
        except (jwt.InvalidTokenError, ValueError, TypeError):
            raise InvalidTokenError("Недействительный ID токен") from None

        if payload.get("token_use") != "id_token":
            raise InvalidTokenError("Токен не является валидным ID Token (token_use != 'id_token')")

        if expected_nonce is not None:
            token_nonce = payload.get("nonce")
            if not token_nonce or not secrets.compare_digest(
                token_nonce.encode(), expected_nonce.encode()
            ):
                raise InvalidTokenError(
                    "Значение claim 'nonce' в ID токене не совпадает с ожидаемым"
                )

        return payload

    def _require_id_token_age(self, payload: dict[str, Any], max_age: int | None) -> None:
        if max_age is None:
            return
        if type(max_age) is not int or max_age < 0 or type(payload.get("auth_time")) is not int:
            raise ValueError("Invalid max_age/auth_time")
        transit = self.FRESH_AUTH_TRANSIT_SECONDS if max_age == 0 else 0
        if int(time.time()) - payload["auth_time"] > max_age + transit:
            raise ValueError("Authentication is too old")

    async def handle_web_callback(
        self,
        code: str,
        state: str,
        expected_state: str,
        code_verifier: str,
        redirect_uri: str,
        expected_nonce: str | None = None,
        max_age: int | None = None,
    ) -> WebSessionInfo:
        """
        Завершает авторизационный callback веб-приложения (SDK-03/06):
        1. Сверяет state с ожидаемым для защиты от CSRF.
        2. Обменивает authorization code и code_verifier на токены.
        3. Валидирует полученный ID Token и значение nonce.
        4. Валидирует Access Token и извлекает типизированные UserClaims.
        """
        if not expected_nonce:
            raise InvalidTokenError("Для OIDC callback требуется ожидаемый nonce")
        if (
            not state
            or not expected_state
            or not secrets.compare_digest(state.encode(), expected_state.encode())
        ):
            raise InvalidTokenError("Неверный параметр state: возможна попытка CSRF-атаки")

        tokens = await self.exchange_code_for_tokens(
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )

        if not tokens.id_token:
            raise InvalidTokenError("OIDC token response не содержит обязательный ID Token")
        id_token_claims = await self.validate_id_token(
            tokens.id_token,
            nonce=expected_nonce,
            max_age=max_age,
        )

        claims = await self.validate_access_token(
            tokens.access_token, audience=self.expected_audience or self.client_id
        )
        if claims.sub != id_token_claims["sub"]:
            raise InvalidTokenError("Access and ID token subjects differ")

        return WebSessionInfo(
            user=claims,
            access_token=tokens.access_token,
            id_token=tokens.id_token,
            refresh_token=tokens.refresh_token,
            expires_in=tokens.expires_in,
            id_token_claims=id_token_claims,
        )

    def create_logout_url(
        self,
        id_token_hint: str,
        post_logout_redirect_uri: str | None = None,
        state: str | None = None,
    ) -> str:
        """
        Формирует URL выхода RP-Initiated Logout (SSO-07).
        """
        base = f"{self.server_url}/oauth/logout"
        if not id_token_hint:
            raise ConfigurationError("Для RP logout требуется ID Token текущей сессии")
        params: dict[str, str] = {"id_token_hint": id_token_hint}
        if post_logout_redirect_uri:
            params["post_logout_redirect_uri"] = post_logout_redirect_uri
        if state:
            params["state"] = state
        if params:
            return f"{base}?{urlencode(params)}"
        return base

    async def exchange_code_for_tokens(
        self,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> TokenResponse:
        """
        Обменивает авторизационный код и code_verifier на Access/ID/Refresh токены.
        """
        token_url = f"{self.server_url}/oauth/token"
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
            "client_id": self.client_id,
        }
        if self.client_secret:
            data["client_secret"] = self.client_secret

        return await self._token_response(token_url, data)

    async def _token_response(self, url: str, data: dict[str, str]) -> TokenResponse:
        status, body = await self._bounded_request("POST", url, data=data)
        if status >= 500:
            raise NetworkError("Token endpoint unavailable")
        if status != 200:
            raise ProtocolError(f"Token request rejected (HTTP {status})")
        try:
            raw = json.loads(body)
            if not isinstance(raw, dict):
                raise ValueError("Invalid token object")
            if (
                not isinstance(raw.get("token_type"), str)
                or raw["token_type"].lower() != "bearer"
                or type(raw.get("expires_in")) is not int
                or not 0 < raw["expires_in"] <= 2**64 - 1
            ):
                raise ValueError("Invalid token metadata")
            for name in ("access_token", "id_token", "refresh_token"):
                value = raw.get(name)
                if name != "access_token" and value is None:
                    continue
                if not isinstance(value, str) or not 1 <= len(value.encode("utf-8")) <= 16384:
                    raise ValueError("Invalid token credential")
            if raw.get("scope") is not None:
                _validate_access_profile({"scope": raw["scope"]})
            return TokenResponse.model_validate(raw)
        except (ValidationError, ValueError, RecursionError):
            raise ProtocolError("Invalid token response") from None

    async def refresh_token(self, refresh_token: str) -> TokenResponse:
        """
        Выполняет ротацию Refresh Token.
        """
        token_url = f"{self.server_url}/oauth/token"
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": self.client_id,
        }
        if self.client_secret:
            data["client_secret"] = self.client_secret

        return await self._token_response(token_url, data)

    async def refresh(
        self, refresh_token: str, *, expected_subject: str | None = None
    ) -> TokenResponse:
        """Rotate and verify the replacement grants before accepting the new identity.

        On any failure, the RP must not reuse the previous grant optimistically;
        the remote rotation may already have completed.
        """
        tokens = await self.refresh_token(refresh_token)
        access = await self.validate_access_token(
            tokens.access_token, audience=self.expected_audience or self.client_id
        )
        if expected_subject is not None and access.sub != expected_subject:
            raise InvalidTokenError("Refresh changed the authenticated subject")
        if tokens.id_token is not None:
            # Refresh ID tokens need not carry the original nonce. Their issuer,
            # audience, token use and subject remain mandatory.
            signing_key = await self._get_signing_key_async(tokens.id_token)
            claims = self._decode_id(tokens.id_token, signing_key, None, None)
            if claims["sub"] != access.sub:
                raise InvalidTokenError("Refresh ID and access subjects differ")
        return tokens

    async def userinfo(self, access_token: str) -> UserClaims:
        """Fetch current OP claims, after local verification; never trusts an ID token."""
        local = await self.validate_access_token(
            access_token, audience=self.expected_audience or self.client_id
        )
        status, body = await self._bounded_request(
            "GET",
            self.server_url + "/oauth/userinfo",
            headers={"Authorization": "Bearer " + access_token},
        )
        if status == 401:
            raise InvalidTokenError("UserInfo rejected the access token")
        if status == 403:
            raise AuthorizationError("UserInfo access denied")
        if status != 200:
            raise ProtocolError(f"UserInfo request refused (HTTP {status})")
        try:
            user = UserClaims.model_validate_json(body)
        except ValidationError:
            raise ProtocolError("Invalid UserInfo response") from None
        if user.sub != local.sub:
            raise InvalidTokenError("UserInfo subject mismatch")
        return user

    async def revoke_token(self, token: str, token_type_hint: str = "refresh_token") -> bool:
        """
        Отзыв токена по RFC 7009.
        """
        revoke_url = f"{self.server_url}/oauth/revoke"
        data = {
            "token": token,
            "token_type_hint": token_type_hint,
            "client_id": self.client_id,
        }
        if self.client_secret:
            data["client_secret"] = self.client_secret

        status, _ = await self._bounded_request("POST", revoke_url, data=data)
        return status == 200

    # --------------------------------------------------------------------------
    # Cross-application transaction step-up (external hosted confirmation)
    # --------------------------------------------------------------------------

    def _require_confidential_for_step_up(self) -> None:
        if not self.client_secret:
            raise ConfigurationError(
                "Для внешнего step-up требуется confidential client с client_secret"
            )

    @staticmethod
    def _step_up_error(status_code: int, payload: dict[str, Any]) -> Exception:
        error = payload.get("error")
        error = error if isinstance(error, str) else "request_rejected"
        details: dict[str, object] = {"status": status_code}
        if error in {
            "proof_replayed",
            "step_up_expired",
            "proof_expired",
            "step_up_not_enabled",
            "feature_disabled",
            "step_up_client_inactive",
            "step_up_policy_denied",
            "assurance_unavailable",
            "step_up_factor_unavailable",
            "step_up_method_not_allowed",
        }:
            details["error"] = error
        if error in {"proof_replayed"}:
            return StepUpReplayError("Подтверждение уже использовано", details)
        if error in {"step_up_expired", "proof_expired"}:
            return StepUpExpiredError("Срок действия подтверждения истёк", details)
        if error in {"step_up_not_enabled", "feature_disabled", "step_up_client_inactive"}:
            return StepUpUnavailableError("Внешнее подтверждение недоступно", details)
        if error in {
            "step_up_policy_denied",
            "assurance_unavailable",
            "step_up_factor_unavailable",
            "step_up_method_not_allowed",
        }:
            return StepUpPolicyError("Сервер не разрешает выбранный способ", details)
        if status_code == 401:
            return StepUpAuthenticationError("Клиент или сессия не прошли проверку", details)
        if status_code == 404:
            return StepUpUnavailableError("Внешнее подтверждение недоступно", details)
        if status_code == 410:
            return StepUpExpiredError("Срок действия подтверждения истёк", details)
        return StepUpProtocolError("Подтверждение отклонено", details)

    async def _post_step_up(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        status, body = await self._bounded_request(
            "POST",
            self.server_url + path,
            auth=(self.client_id, self.client_secret or ""),
            json=data,
        )
        if status >= 500:
            raise NetworkError("Step-up endpoint unavailable")
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise StepUpProtocolError("Invalid step-up response") from None
        if not isinstance(payload, dict):
            raise StepUpProtocolError("Invalid step-up response")
        if status not in {200, 201}:
            raise self._step_up_error(status, payload)
        return payload

    async def create_step_up_request(
        self,
        *,
        action: str,
        payload_hash: str,
        subject: str,
        assurance: str,
        redirect_uri: str,
        description: str,
        ttl_seconds: int = 300,
        state: str | None = None,
        nonce: str | None = None,
    ) -> StepUpRequest:
        """Create a server-owned challenge for one exact sensitive action.

        The caller must persist the returned ``StepUpRequest`` server-side until
        the browser returns.  It contains the PKCE verifier, state and nonce.
        """
        self._require_confidential_for_step_up()
        if not STEP_UP_ACTIONS.fullmatch(action):
            raise ConfigurationError("Недопустимый идентификатор действия")
        if not PAYLOAD_HASH.fullmatch(payload_hash):
            raise ConfigurationError("payload_hash должен быть SHA-256 hex")
        try:
            subject_value = str(uuid.UUID(subject))
        except (ValueError, AttributeError, TypeError):
            raise ConfigurationError("subject должен быть UUID") from None
        if assurance not in STEP_UP_ASSURANCE:
            raise ConfigurationError("Недопустимый уровень подтверждения")
        if type(ttl_seconds) is not int or not 30 <= ttl_seconds <= 300:
            raise ConfigurationError("ttl_seconds должен быть от 30 до 300")
        if (
            not description
            or len(description) > 280
            or any(ord(character) < 32 or ord(character) == 127 for character in description)
            or "<" in description
            or ">" in description
        ):
            raise ConfigurationError("Описание действия должно быть безопасным текстом")
        if not redirect_uri or len(redirect_uri) > 512:
            raise ConfigurationError("Некорректный redirect_uri")

        actual_state = state or secrets.token_urlsafe(24)
        actual_nonce = nonce or secrets.token_urlsafe(24)
        if not 16 <= len(actual_state) <= 128 or not re.fullmatch(
            r"[A-Za-z0-9._~-]+", actual_state
        ):
            raise ConfigurationError("state должен содержать 16-128 безопасных символов")
        if not 16 <= len(actual_nonce) <= 128 or not re.fullmatch(
            r"[A-Za-z0-9._~-]+", actual_nonce
        ):
            raise ConfigurationError("nonce должен содержать 16-128 безопасных символов")

        code_verifier = secrets.token_urlsafe(64)[:96]
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        body = {
            "subject": subject_value,
            "action": action,
            "payload_hash": payload_hash,
            "description": description,
            "assurance": assurance,
            "redirect_uri": redirect_uri,
            "state": actual_state,
            "nonce": actual_nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "ttl_seconds": ttl_seconds,
        }
        data = await self._post_step_up("/api/v1/step-up/requests", body)
        try:
            req = StepUpRequest(
                **data,
                redirect_uri=redirect_uri,
                state=actual_state,
                nonce=actual_nonce,
                code_verifier=code_verifier,
            )
        except (ValidationError, TypeError):
            raise StepUpProtocolError("Invalid step-up request") from None
        if (
            req.assurance != assurance
            or req.action != action
            or req.payload_hash != payload_hash
            or not self._trusted_step_url(req.authorization_url, req.request_token)
        ):
            raise StepUpBindingError("Unexpected step-up request binding")
        return req

    def _trusted_step_url(self, url: str, request_token: str) -> bool:
        if not re.fullmatch(r"[a-zA-Z0-9._~-]{1,2048}", request_token):
            return False
        base = self._step_up_frontend
        trusted = (
            (base,)
            if base is not None
            else (self.server_url, self.expected_issuer or self.server_url)
        )
        return url in {origin.rstrip("/") + "/step-up/" + request_token for origin in trusted}

    def build_step_up_url(self, request: StepUpRequest, redirect_uri: str | None = None) -> str:
        """Return the trusted SSO-hosted confirmation URL."""
        if redirect_uri is not None and redirect_uri != request.redirect_uri:
            raise ConfigurationError("redirect_uri не совпадает с созданным запросом")
        if not self._trusted_step_url(request.authorization_url, request.request_token):
            raise StepUpBindingError("Unexpected step-up URL")
        return request.authorization_url

    async def consume_step_up_proof(
        self,
        *,
        code: str,
        request: StepUpRequest,
        state: str,
        expected_action: str | None = None,
        expected_payload_hash: str | None = None,
        expected_subject: str,
        expected_assurance: str | None = None,
    ) -> StepUpProof:
        """Redeem one proof and verify the returned transaction-bound JWT.

        Server-side redemption supplies one-time semantics.  Local JWT checks
        additionally prove issuer, audience, subject, action, payload, nonce and
        assurance before the caller performs the action.
        """
        self._require_confidential_for_step_up()
        if not isinstance(request, StepUpRequest):
            raise ConfigurationError("Для redemption требуется сохранённый StepUpRequest")
        if not state or not secrets.compare_digest(state.encode(), request.state.encode()):
            raise StepUpBindingError("state не совпадает с исходным запросом")
        if request.expires_at <= datetime.now(timezone.utc):
            raise StepUpExpiredError("Срок действия запроса истёк")
        target_action = expected_action or request.action
        target_payload = expected_payload_hash or request.payload_hash
        target_assurance = expected_assurance or request.assurance
        if target_assurance not in STEP_UP_ASSURANCE:
            raise ConfigurationError("Недопустимый ожидаемый уровень подтверждения")
        if target_action != request.action or target_payload != request.payload_hash:
            raise StepUpBindingError("Ожидаемая операция не совпадает с запросом")
        if target_assurance != request.assurance:
            raise StepUpBindingError("Уровень подтверждения не совпадает с запросом")
        body = {
            "code": code,
            "code_verifier": request.code_verifier,
            "redirect_uri": request.redirect_uri,
        }
        data = await self._post_step_up("/api/v1/step-up/redeem", body)
        proof = data.get("proof")
        if not isinstance(proof, str) or not proof:
            raise StepUpProtocolError("Сервер не вернул step-up proof")
        claims = await self.verify_step_up_proof(
            proof,
            expected_nonce=request.nonce,
            expected_subject=expected_subject,
            expected_action=target_action,
            expected_payload_hash=target_payload,
            expected_assurance=target_assurance,
        )
        return StepUpProof(proof=proof, claims=claims)

    async def verify_step_up_proof(
        self,
        proof: str,
        *,
        expected_nonce: str,
        expected_subject: str,
        expected_action: str,
        expected_payload_hash: str,
        expected_assurance: str,
    ) -> StepUpProofClaims:
        if not isinstance(proof, str) or not proof:
            raise StepUpBindingError("Missing proof")
        if (
            expected_assurance not in STEP_UP_ASSURANCE
            or not expected_nonce
            or not STEP_UP_ACTIONS.fullmatch(expected_action)
            or not PAYLOAD_HASH.fullmatch(expected_payload_hash)
            or not expected_subject
        ):
            raise ConfigurationError("Invalid expected step-up binding")
        signing_key = await self._get_signing_key_async(proof)
        target_issuer = self.expected_issuer or self.server_url
        decode_options: Any = {
            "verify_signature": True,
            "verify_exp": True,
            "verify_nbf": True,
            "verify_iat": True,
            "verify_aud": True,
            "verify_iss": True,
            "require": [
                "exp",
                "iat",
                "sub",
                "aud",
                "iss",
                "token_use",
                "transaction_id",
                "action",
                "payload_hash",
                "acr",
                "amr",
                "nonce",
                "auth_time",
                "security_revision",
                "jti",
            ],
        }
        try:
            payload = jwt.decode(
                proof,
                signing_key.key,
                algorithms=["RS256"],
                options=decode_options,
                audience=self.client_id,
                issuer=target_issuer,
            )
        except jwt.ExpiredSignatureError:
            raise StepUpExpiredError("Срок действия step-up proof истёк") from None
        except (jwt.InvalidTokenError, ValueError, TypeError):
            raise StepUpBindingError("Недействительный step-up proof") from None

        if (
            any(
                type(payload.get(k)) is not int or payload[k] < 0
                for k in ("exp", "iat", "auth_time")
            )
            or payload["exp"] <= payload["iat"]
        ):
            raise StepUpBindingError("Invalid proof dates")
        if "nbf" in payload and (type(payload["nbf"]) is not int or payload["nbf"] < 0):
            raise StepUpBindingError("Invalid proof nbf")
        if not isinstance(payload["jti"], str) or not 1 <= len(payload["jti"]) <= 255:
            raise StepUpBindingError("Invalid proof ID")
        if payload.get("token_use") != "external_step_up_proof":
            raise StepUpBindingError("Неверный token_use step-up proof")
        if payload.get("aud") != self.client_id:
            raise StepUpBindingError("Неверная audience step-up proof")
        if payload.get("sub") != str(expected_subject):
            raise StepUpBindingError("Подтверждение относится к другому subject")
        if payload.get("action") != expected_action:
            raise StepUpBindingError("Подтверждение относится к другому действию")
        if payload.get("payload_hash") != expected_payload_hash:
            raise StepUpBindingError("Payload изменился после подтверждения")
        if payload.get("acr") != expected_assurance:
            raise StepUpBindingError("Уровень подтверждения не совпадает")
        if not isinstance(payload.get("nonce"), str) or not secrets.compare_digest(
            payload["nonce"].encode(), expected_nonce.encode()
        ):
            raise StepUpBindingError("nonce не совпадает с запросом")
        if (
            not isinstance(payload.get("transaction_id"), str)
            or not 1 <= len(payload["transaction_id"]) <= 255
        ):
            raise StepUpBindingError("Отсутствует transaction_id")
        if type(payload.get("security_revision")) is not int or payload["security_revision"] < 0:
            raise StepUpBindingError("Некорректная security revision")
        if type(payload.get("auth_time")) is not int:
            raise StepUpBindingError("Некорректный auth_time")
        if payload["auth_time"] > payload.get("iat", 0):
            raise StepUpBindingError("auth_time позже выдачи proof")
        if int(time.time()) - payload["auth_time"] > 300:
            raise StepUpExpiredError("Подтверждение слишком старое")
        amr = payload.get("amr")
        if (
            not isinstance(amr, list)
            or not amr
            or len(amr) > 3
            or any(
                not isinstance(method, str) or method not in {"pwd", "otp", "hwk"} for method in amr
            )
            or len(set(amr)) != len(amr)
        ):
            raise StepUpBindingError("Некорректный amr")
        if not any(set(amr) == required for required in STEP_UP_ASSURANCE[expected_assurance]):
            raise StepUpBindingError("Факторы не соответствуют уровню подтверждения")
        try:
            return StepUpProofClaims.model_validate(payload)
        except Exception:
            raise StepUpBindingError("Некорректные claims step-up proof") from None
