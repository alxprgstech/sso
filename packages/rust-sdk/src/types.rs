use serde::Deserialize;
use std::{collections::BTreeSet, fmt};
use thiserror::Error;
use zeroize::Zeroizing;

/// Secret material; formatting is always redacted. Explicit access is required.
#[derive(Clone, Deserialize)]
#[serde(from = "String")]
pub struct SecretString(Zeroizing<String>);
impl From<String> for SecretString {
    fn from(v: String) -> Self {
        Self(Zeroizing::new(v))
    }
}
impl SecretString {
    /// Explicitly expose the secret. Never log the returned value.
    pub fn expose(&self) -> &str {
        &self.0
    }
}
impl fmt::Debug for SecretString {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("<redacted>")
    }
}
impl fmt::Display for SecretString {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(self, f)
    }
}

/// Stable error classes. No upstream body, URL, JWT, or secret is retained.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Error)]
#[non_exhaustive]
pub enum SsoError {
    /// Invalid relying-party configuration or arguments.
    #[error("invalid configuration")]
    Configuration,
    /// Discovery metadata invalid, unavailable or inconsistent with the issuer.
    #[error("invalid discovery metadata")]
    Discovery,
    /// No usable trusted JWKS document.
    #[error("signing keys unavailable")]
    JwksUnavailable,
    /// Timeout, transport failure, or temporary server failure.
    #[error("service unavailable")]
    Network,
    /// Unsuccessful OAuth response or malformed response body.
    #[error("protocol error")]
    Protocol,
    /// Signature, issuer, audience, claim profile, or nonce mismatch.
    #[error("invalid token")]
    InvalidToken,
    /// The signed token is expired.
    #[error("token expired")]
    TokenExpired,
    /// The application has not been granted the required authority.
    #[error("not authorized")]
    Authorization,
    /// Step-up service unavailable.
    #[error("step-up unavailable")]
    StepUpUnavailable,
    /// The action does not match the client policy.
    #[error("step-up policy denied")]
    StepUpPolicy,
    /// Step-up client authentication failed.
    #[error("step-up authentication failed")]
    StepUpAuthentication,
    /// The challenge or its proof expired.
    #[error("step-up expired")]
    StepUpExpired,
    /// The step-up code has already been consumed.
    #[error("step-up already used")]
    StepUpReplay,
    /// The proof does not bind to the stored request.
    #[error("step-up binding mismatch")]
    StepUpBinding,
}
impl SsoError {
    /// Stable language-neutral error identifier.
    pub fn code(self) -> &'static str {
        match self {
            Self::Configuration => "configuration",
            Self::Discovery => "discovery",
            Self::JwksUnavailable => "jwks_unavailable",
            Self::Network => "network",
            Self::Protocol => "protocol",
            Self::InvalidToken => "invalid_token",
            Self::TokenExpired => "token_expired",
            Self::Authorization => "authorization",
            Self::StepUpUnavailable => "step_up_unavailable",
            Self::StepUpPolicy => "step_up_policy",
            Self::StepUpAuthentication => "step_up_authentication",
            Self::StepUpExpired => "step_up_expired",
            Self::StepUpReplay => "step_up_replay",
            Self::StepUpBinding => "step_up_binding",
        }
    }
}
/// An exact, nonempty expected resource or client audience.
#[derive(Clone, Debug)]
pub struct Audience(String);
impl Audience {
    /// Create an exact required audience.
    pub fn exact(value: impl Into<String>) -> Result<Self, SsoError> {
        let v = value.into();
        if v.is_empty() || v.len() > 255 {
            Err(SsoError::Configuration)
        } else {
            Ok(Self(v))
        }
    }
    /// Expected audience string.
    pub fn as_str(&self) -> &str {
        &self.0
    }
}
/// A validated canonical OAuth scope string.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Scope(String);
impl Scope {
    /// Parse the RFC 6749 token grammar. Repeated/internal empty fields are invalid.
    pub fn parse(raw: &str) -> Result<Self, SsoError> {
        if raw.len() > 255
            || raw.split(' ').any(|s| {
                s.is_empty() || !s.bytes().all(|c| matches!(c,0x21|0x23..=0x5b|0x5d..=0x7e))
            })
        {
            return Err(SsoError::InvalidToken);
        }
        Ok(Self(raw.into()))
    }
    /// Return the canonical wire representation.
    pub fn as_str(&self) -> &str {
        &self.0
    }
    /// Return true for a complete granted scope token.
    pub fn contains(&self, s: &str) -> bool {
        self.0.split(' ').any(|x| x == s)
    }
}
/// Returned by token exchange or refresh. Persist rotated refresh tokens atomically.
#[derive(Debug, Deserialize)]
pub struct TokenSet {
    /// Bearer access token.
    pub access_token: SecretString,
    /// ID token, only when returned.
    pub id_token: Option<SecretString>,
    /// Rotating refresh token, only when returned.
    pub refresh_token: Option<SecretString>,
    /// Token scheme.
    pub token_type: String,
    /// Relative lifetime in seconds.
    pub expires_in: u64,
    /// Granted scope string if the issuer includes it.
    pub scope: Option<String>,
}
/// Signed identity data shared between access and ID claims.
#[derive(Clone)]
pub struct IdentityClaims {
    /// Opaque subject identifier.
    pub sub: String,
    /// Verified issuer.
    pub iss: String,
    /// Verified audience.
    pub aud: String,
    /// Issue time (epoch seconds).
    pub iat: u64,
    /// Expiration (epoch seconds).
    pub exp: u64,
    /// Optional last authentication time.
    pub auth_time: Option<u64>,
    /// Authentication methods supplied by the issuer.
    pub amr: BTreeSet<String>,
    /// Authentication assurance class.
    pub acr: Option<String>,
    /// Opaque security revision.
    pub security_revision: Option<u64>,
    /// Optional username.
    pub preferred_username: Option<String>,
    /// Optional verified claim of email address.
    pub email: Option<String>,
    /// Issuer email verification assertion.
    pub email_verified: Option<bool>,
    /// Application role assertions, not a substitute for application policy.
    pub roles: Vec<String>,
}
/// Verified access-token claims.
#[derive(Clone)]
pub struct UserClaims {
    /// Signed identity and assurance.
    pub identity: IdentityClaims,
    /// Granted scope.
    pub scope: Scope,
}
/// Verified ID-token claims. Not an access token.
#[derive(Clone)]
pub struct IdTokenClaims {
    /// Signed identity and assurance.
    pub identity: IdentityClaims,
    /// Signed nonce if present.
    pub nonce: Option<SecretString>,
}
/// Caller-owned action binding, retained server-side through the challenge.
#[derive(Clone)]
pub struct StepUpBinding {
    /// Authenticated subject.
    pub subject: String,
    /// Server-defined action.
    pub action: String,
    /// Lower-case SHA-256 digest of the pending action.
    pub payload_hash: String,
    /// Required assurance policy.
    pub assurance: String,
    /// Expected SSO proof nonce.
    pub nonce: SecretString,
}
/// Verified proof of the bound action, not an access token.
pub struct StepUpProofClaims {
    /// Signed identity and assurance.
    pub identity: IdentityClaims,
    /// SSO transaction identifier.
    pub transaction_id: String,
    /// Unique proof identifier.
    pub jti: String,
    /// Signed action identifier.
    pub action: String,
    /// Signed action digest.
    pub payload_hash: String,
}
