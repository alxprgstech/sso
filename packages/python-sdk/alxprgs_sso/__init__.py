from __future__ import annotations

from alxprgs_sso.client import SSOClient
from alxprgs_sso.discovery import DiscoveryDocument
from alxprgs_sso.exceptions import (
    AuthorizationError,
    ConfigurationError,
    DiscoveryError,
    InsufficientPermissionsError,
    InvalidTokenError,
    JwksUnavailableError,
    NetworkError,
    ProtocolError,
    SSOError,
    StepUpAuthenticationError,
    StepUpBindingError,
    StepUpError,
    StepUpExpiredError,
    StepUpPolicyError,
    StepUpProtocolError,
    StepUpRejectedError,
    StepUpReplayError,
    StepUpUnavailableError,
    TokenExpiredError,
)
from alxprgs_sso.flow import AuthorizationFlow, FlowStore, InMemoryFlowStore
from alxprgs_sso.models import (
    StepUpPlan,
    StepUpProof,
    StepUpProofClaims,
    StepUpRequest,
    TokenResponse,
    UserClaims,
    WebSessionInfo,
)

__version__ = "0.3.0"

__all__ = [
    "SSOClient",
    "AuthorizationFlow",
    "DiscoveryDocument",
    "FlowStore",
    "InMemoryFlowStore",
    "DiscoveryError",
    "JwksUnavailableError",
    "NetworkError",
    "ProtocolError",
    "AuthorizationError",
    "UserClaims",
    "TokenResponse",
    "WebSessionInfo",
    "StepUpPlan",
    "StepUpRequest",
    "StepUpProof",
    "StepUpProofClaims",
    "SSOError",
    "ConfigurationError",
    "InvalidTokenError",
    "TokenExpiredError",
    "InsufficientPermissionsError",
    "StepUpError",
    "StepUpUnavailableError",
    "StepUpPolicyError",
    "StepUpProtocolError",
    "StepUpAuthenticationError",
    "StepUpRejectedError",
    "StepUpExpiredError",
    "StepUpReplayError",
    "StepUpBindingError",
]
