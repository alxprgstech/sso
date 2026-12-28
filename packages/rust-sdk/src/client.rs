//! Shared client handle and public flow types; implementation is grouped by protocol.
#[cfg(feature = "axum")]
use crate::Audience;
use crate::{Scope, SecretString, SsoError, StepUpBinding};
use reqwest::Client;
use serde::Deserialize;
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::{Mutex, RwLock};
use url::Url;

mod config;
mod oauth;
mod step_up;
mod tokens;
mod transport;
use tokens::Cache;
type R<T> = Result<T, SsoError>;

/// Explicit issuer identity and independently configured HTTP transport. HTTPS by default.
#[derive(Clone)]
pub struct SsoConfig {
    issuer: String,
    origin: Url,
    transport: Url,
    frontend: Url,
    client_id: String,
    secret: Option<SecretString>,
    local: bool,
    ttl: Duration,
    stale: Duration,
    timeout: Duration,
}
/// Validated public origin metadata. All endpoints are pinned to the issuer.
#[derive(Clone, Deserialize)]
pub struct Discovery {
    /// Exact issuer as advertised.
    pub issuer: String,
    /// Browser authorization URL.
    pub authorization_endpoint: String,
    /// Token exchange URL.
    pub token_endpoint: String,
    /// Public key-set URL.
    pub jwks_uri: String,
    /// UserInfo URL.
    pub userinfo_endpoint: String,
    /// Token revocation URL.
    pub revocation_endpoint: String,
    /// Browser logout URL.
    pub end_session_endpoint: String,
}
/// Browser authorization inputs. All fields are validated before discovery
/// or generating fresh flow credentials.
pub struct AuthorizationOptions<'a> {
    /// Exact registered callback.
    pub redirect_uri: &'a str,
    /// Requested scope, including openid.
    pub scopes: &'a Scope,
    /// Optional provider prompt ("login" or "none").
    pub prompt: Option<&'a str>,
    /// Maximum authentication age in seconds, enforced again at token exchange.
    pub max_age: Option<u64>,
}

/// Sensitive server-side flow. Consume exactly once and bind to the initiating browser.
pub struct AuthorizationRequest {
    max_age: Option<u64>,
    /// Browser authorization URL (contains state and nonce).
    pub url: SecretString,
    /// Public callback state, compared before any code exchange.
    pub state: SecretString,
    /// Nonce required for ID-token verification.
    pub nonce: SecretString,
    verifier: SecretString,
    redirect: String,
    issuer: String,
    client_id: String,
}
/// Sensitive, server-held proof flow; do not send its verifier or nonce to the browser.
pub struct StepUpRequest {
    /// Trusted hosted confirmation URL. Redirect the user's browser here.
    pub url: SecretString,
    /// Opaque state for the browser callback.
    pub state: SecretString,
    verifier: SecretString,
    redirect: String,
    binding: StepUpBinding,
    expires_at: u64,
    issuer: String,
    client_id: String,
}
struct Inner {
    cfg: SsoConfig,
    http: Client,
    cache: RwLock<Cache>,
    refresh: Mutex<()>,
    disco: Mutex<Option<(Instant, Discovery)>>,
}
/// Cloneable client with one connection pool and single-flight discovery and key fetches.
#[derive(Clone)]
pub struct SsoClient(Arc<Inner>);
impl SsoClient {
    /// Create the client. No network request or background task is started.
    pub fn new(cfg: SsoConfig) -> R<Self> {
        let http = transport::configured_http(&cfg)?;
        Ok(Self(Arc::new(Inner {
            cfg,
            http,
            cache: Default::default(),
            refresh: Default::default(),
            disco: Default::default(),
        })))
    }
    fn cfg(&self) -> &SsoConfig {
        &self.0.cfg
    }
    #[cfg(feature = "axum")]
    pub(crate) fn audience(&self) -> R<Audience> {
        Audience::exact(&self.cfg().client_id)
    }
}
/// Exact pending action to bind to one hosted confirmation.
pub struct StepUpAction<'a> {
    /// UUID of the authenticated SSO subject.
    pub subject: &'a str,
    /// Relying-party action name.
    pub action: &'a str,
    /// Lowercase hex SHA-256 digest.
    pub payload_hash: &'a str,
    /// One of the server-supported assurance levels.
    pub assurance: &'a str,
    /// Non-HTML description to display.
    pub description: &'a str,
    /// Exact registered callback.
    pub redirect_uri: &'a str,
    /// Requested lifetime from 30 to 300 seconds.
    pub ttl_seconds: u16,
}
/// Subject-bound provider UserInfo response.
#[derive(Deserialize)]
pub struct UserInfo {
    /// Opaque subject, cross-checked against the access token.
    pub sub: String,
    /// Optional user-facing handle.
    pub preferred_username: Option<String>,
    /// Optional profile email.
    pub email: Option<String>,
    /// Optional issuer email verification assertion.
    pub email_verified: Option<bool>,
}
#[cfg(test)]
#[path = "client_tests.rs"]
mod tests;
