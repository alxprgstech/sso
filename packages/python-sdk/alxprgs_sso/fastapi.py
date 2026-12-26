from __future__ import annotations

from typing import Awaitable, Callable

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from alxprgs_sso.client import SSOClient
from alxprgs_sso.exceptions import ConfigurationError, DiscoveryError, NetworkError, SSOError
from alxprgs_sso.models import UserClaims

http_bearer = HTTPBearer(auto_error=False)


class SSOFastAPISecurity:
    """
    Интеграционный компонент для защиты FastAPI сервисов токенами ALXPRGS SSO (SDK-03).
    """

    def __init__(self, client: SSOClient) -> None:
        self.client = client

    def get_current_user(
        self,
        credentials: HTTPAuthorizationCredentials | None = Depends(http_bearer),
    ) -> UserClaims:
        """
        Зависимость FastAPI для извлечения и валидации Bearer Access Token.
        """
        if not credentials or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer-токен авторизации не предоставлен",
                headers={"WWW-Authenticate": "Bearer"},
            )

        token = credentials.credentials
        try:
            claims = self.client.verify_access_token(token)
            return claims
        except (ConfigurationError, NetworkError, DiscoveryError):
            raise HTTPException(503, detail="Проверка токена временно недоступна") from None
        except SSOError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer-токен недействителен",
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )

    def require_user(
        self,
    ) -> Callable[[HTTPAuthorizationCredentials | None], Awaitable[UserClaims]]:
        """Async bearer dependency; no blocking network reads in the event loop."""

        async def current(
            credentials: HTTPAuthorizationCredentials | None = Depends(http_bearer),
        ) -> UserClaims:
            if not credentials or not credentials.credentials:
                raise HTTPException(
                    401, "Bearer-токен не предоставлен", headers={"WWW-Authenticate": "Bearer"}
                )
            try:
                return await self.client.validate_access_token(
                    credentials.credentials,
                    audience=self.client.expected_audience or self.client.client_id,
                )
            except (ConfigurationError, NetworkError, DiscoveryError):
                raise HTTPException(503, "Проверка токена временно недоступна") from None
            except SSOError:
                raise HTTPException(
                    401,
                    "Bearer-токен недействителен",
                    headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
                ) from None

        return current

    def require_role(self, role: str) -> Callable[[UserClaims], UserClaims]:
        """
        Зависимость FastAPI для проверки наличия необходимой роли (серверный RBAC).
        """

        def _role_checker(user: UserClaims = Depends(self.require_user())) -> UserClaims:
            if role not in user.roles and "admin" not in user.roles:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Для доступа требуется роль '{role}'",
                )
            return user

        return _role_checker

    def require_scope(self, scope: str) -> Callable[[UserClaims], UserClaims]:
        def check(user: UserClaims = Depends(self.require_user())) -> UserClaims:
            if scope not in user.scopes:
                raise HTTPException(
                    403,
                    detail="Недостаточно scope для этой операции",
                    headers={"WWW-Authenticate": 'Bearer error="insufficient_scope"'},
                )
            return user

        return check
