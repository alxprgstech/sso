use crate::{verify, *};
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use jsonwebtoken::DecodingKey;
use rand::{RngCore, rngs::OsRng};
use reqwest::{Client, RequestBuilder};
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::{Mutex, RwLock};
use url::{Host, Url};

type R<T> = Result<T, SsoError>;
fn url_has_credentials(url: &Url) -> bool {
    !url.username().is_empty() || url.password().is_some()
}

fn unsafe_url_character(c: char) -> bool {
    c.is_control() || c.is_whitespace() || c == '\\'
}

fn parse(raw: &str) -> R<Url> {
    // Reject ambiguous source text before Url parsing can normalize it.
    if raw.chars().any(unsafe_url_character) {
        return Err(SsoError::Configuration);
    }
    let url = Url::parse(raw).map_err(|_| SsoError::Configuration)?;
    if url.host().is_none() {
        return Err(SsoError::Configuration);
    }
    if url_has_credentials(&url) || url.fragment().is_some() {
        return Err(SsoError::Configuration);
    }
    Ok(url)
}
fn loopback(url: &Url) -> bool {
    match url.host() {
        Some(Host::Domain("localhost")) => true,
        Some(Host::Ipv4(ip)) => ip.is_loopback(),
        Some(Host::Ipv6(ip)) => ip.is_loopback(),
        _ => false,
    }
}
fn tls(url: &Url, local: bool) -> bool {
    url.scheme() == "https" || (local && url.scheme() == "http" && loopback(url))
}
fn host_url(raw: &str, local: bool) -> R<Url> {
    let u = parse(raw)?;
    if u.path() != "/" || u.query().is_some() || !tls(&u, local) {
        return Err(SsoError::Configuration);
    }
    Ok(u)
}
fn random() -> R<SecretString> {
    let mut b = [0; 32];
    OsRng
        .try_fill_bytes(&mut b)
        .map_err(|_| SsoError::Configuration)?;
    Ok(B64.encode(b).into())
}

fn valid_token_secret(token: &SecretString) -> bool {
    !token.expose().is_empty() && token.expose().len() <= 16384
}

fn validate_token_secrets(tokens: &TokenSet) -> R<()> {
    if !valid_token_secret(&tokens.access_token)
        || tokens
            .id_token
            .as_ref()
            .is_some_and(|x| !valid_token_secret(x))
        || tokens
            .refresh_token
            .as_ref()
            .is_some_and(|x| !valid_token_secret(x))
    {
        return Err(SsoError::Protocol);
    }
    Ok(())
}

fn decode_token_response(status: u16, body: &[u8]) -> R<TokenSet> {
    if status != 200 {
        return Err(SsoError::Protocol);
    }
    let tokens: TokenSet = serde_json::from_slice(body).map_err(|_| SsoError::Protocol)?;
    if !tokens.token_type.eq_ignore_ascii_case("bearer") || tokens.expires_in == 0 {
        return Err(SsoError::Protocol);
    }
    validate_token_secrets(&tokens)?;
    if tokens
        .scope
        .as_deref()
        .is_some_and(|value| Scope::parse(value).is_err())
    {
        return Err(SsoError::Protocol);
    }
    Ok(tokens)
}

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
impl SsoConfig {
    /// Production configuration. Issuer and audience are never inferred from untrusted input.
    pub fn new(issuer: &str, client_id: &str) -> R<Self> {
        Self::build(issuer, issuer, client_id, false)
    }
    /// Explicit local profile; HTTP is accepted only for loopback. The expected issuer stays pinned.
    pub fn local(issuer: &str, transport: &str, client_id: &str) -> R<Self> {
        Self::build(issuer, transport, client_id, true)
    }
    fn build(issuer: &str, transport: &str, id: &str, local: bool) -> R<Self> {
        let origin = host_url(issuer, local)?;
        let transport = host_url(transport, local)?;
        if id.is_empty() || id.len() > 64 || id.chars().any(char::is_control) || issuer.len() > 255
        {
            return Err(SsoError::Configuration);
        }
        Ok(Self {
            issuer: issuer.to_owned(),
            frontend: origin.clone(),
            origin,
            transport,
            client_id: id.into(),
            secret: None,
            local,
            ttl: Duration::from_secs(3600),
            stale: Duration::from_secs(300),
            timeout: Duration::from_secs(10),
        })
    }
    /// Override only the trusted backchannel origin (not signed issuer or browser URLs).
    pub fn with_transport(mut self, origin: &str) -> R<Self> {
        self.transport = host_url(origin, self.local)?;
        Ok(self)
    }
    /// Override the trusted browser origin for hosted step-up (defaults to issuer).
    pub fn with_frontend(mut self, origin: &str) -> R<Self> {
        self.frontend = host_url(origin, self.local)?;
        Ok(self)
    }
    /// Configure confidential-client authentication. Secrets must stay on the RP server.
    pub fn confidential(mut self, secret: SecretString) -> R<Self> {
        if secret.expose().is_empty() {
            return Err(SsoError::Configuration);
        }
        self.secret = Some(secret);
        Ok(self)
    }
    /// Bound the response deadline to 1..=60 seconds.
    pub fn with_timeout(mut self, timeout: Duration) -> R<Self> {
        if !(Duration::from_secs(1)..=Duration::from_secs(60)).contains(&timeout) {
            return Err(SsoError::Configuration);
        }
        self.timeout = timeout;
        Ok(self)
    }
    /// Set TTL (60..86400 seconds) and outage-only stale grace (0..300 seconds).
    pub fn with_cache(mut self, ttl: Duration, stale: Duration) -> R<Self> {
        if !(Duration::from_secs(60)..=Duration::from_secs(86400)).contains(&ttl)
            || stale > Duration::from_secs(300)
        {
            return Err(SsoError::Configuration);
        }
        self.ttl = ttl;
        self.stale = stale;
        Ok(self)
    }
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
#[derive(Default)]
struct Cache {
    keys: verify::Keys,
    updated: Option<Instant>,
    last_try: Option<Instant>,
    failed: Option<SsoError>,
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
        let http = Client::builder()
            .use_rustls_tls()
            .no_gzip()
            .no_brotli()
            .no_deflate()
            .no_zstd()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .retry(reqwest::retry::never())
            .timeout(cfg.timeout)
            .connect_timeout(Duration::from_secs(5).min(cfg.timeout))
            .build()
            .map_err(|_| SsoError::Configuration)?;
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
    fn back(&self, endpoint: &str) -> R<Url> {
        let u = parse(endpoint).map_err(|_| SsoError::Discovery)?;
        if (u.origin() != self.cfg().origin.origin() && u.origin() != self.cfg().transport.origin())
            || u.query().is_some()
        {
            return Err(SsoError::Discovery);
        }
        let mut target = self.cfg().transport.clone();
        target.set_path(u.path());
        Ok(target)
    }
    fn path(&self, path: &str) -> Url {
        let mut u = self.cfg().transport.clone();
        u.set_path(path);
        u
    }
    fn redirect(&self, uri: &str) -> R<Url> {
        let url = parse(uri)?;
        if uri.len() > 512 || !tls(&url, self.cfg().local) {
            return Err(SsoError::Configuration);
        }
        Ok(url)
    }
    async fn request(&self, req: RequestBuilder) -> R<(u16, Vec<u8>)> {
        let mut resp = req
            .header(reqwest::header::ACCEPT_ENCODING, "identity")
            .send()
            .await
            .map_err(|_| SsoError::Network)?;
        let status = resp.status().as_u16();
        #[cfg(feature = "tracing")]
        tracing::debug!(target:"alxprgs_sso",http_status=status,"SSO request completed");
        if status >= 500 || status == 429 {
            return Err(SsoError::Network);
        }
        if resp
            .headers()
            .get_all(reqwest::header::CONTENT_ENCODING)
            .iter()
            .any(|s| !s.as_bytes().eq_ignore_ascii_case(b"identity"))
        {
            return Err(SsoError::Protocol);
        }
        if resp.content_length().is_some_and(|s| s > 65536) {
            return Err(SsoError::Protocol);
        }
        let mut data = Vec::new();
        while let Some(chunk) = resp.chunk().await.map_err(|_| SsoError::Network)? {
            if chunk.len() > 65536 - data.len() {
                return Err(SsoError::Protocol);
            }
            data.extend_from_slice(&chunk)
        }
        Ok((status, data))
    }
    /// Fetch and cache validated metadata. Never follow endpoint redirects.
    pub async fn discovery(&self) -> R<Discovery> {
        let mut state = self.0.disco.lock().await;
        if let Some((at, d)) = &*state
            && at.elapsed() < self.cfg().ttl
        {
            return Ok(d.clone());
        }
        let (status, data) = self
            .request(
                self.0
                    .http
                    .get(self.path("/.well-known/openid-configuration")),
            )
            .await?;
        if status != 200 {
            return Err(SsoError::Discovery);
        }
        let d: Discovery = serde_json::from_slice(&data).map_err(|_| SsoError::Discovery)?;
        if d.issuer != self.cfg().issuer {
            return Err(SsoError::Discovery);
        }
        // All canonical routes in one OP document share BASE_URL. A configured
        // transport override must not make a mixed-origin document valid.
        let prefix = d
            .authorization_endpoint
            .strip_suffix("/oauth/authorize")
            .filter(|value| {
                *value == self.cfg().issuer.trim_end_matches('/')
                    || *value == self.cfg().transport.as_str().trim_end_matches('/')
            })
            .ok_or(SsoError::Discovery)?;
        for (url, path) in [
            (&d.authorization_endpoint, "/oauth/authorize"),
            (&d.token_endpoint, "/oauth/token"),
            (&d.jwks_uri, "/.well-known/jwks.json"),
            (&d.revocation_endpoint, "/oauth/revoke"),
            (&d.end_session_endpoint, "/oauth/logout"),
            (&d.userinfo_endpoint, "/oauth/userinfo"),
        ] {
            if url.strip_prefix(prefix) != Some(path) {
                return Err(SsoError::Discovery);
            }
        }
        *state = Some((Instant::now(), d.clone()));
        Ok(d)
    }
    /// Create fresh PKCE S256, state and nonce and a browser authorization URL.
    pub async fn start_authorization(
        &self,
        redirect_uri: &str,
        scopes: &Scope,
    ) -> R<AuthorizationRequest> {
        self.start_authorization_with_options(redirect_uri, scopes, None, None)
            .await
    }
    /// Begin a flow with optional prompt ("login" or "none") and maximum
    /// authentication age. The same max_age is enforced when exchanging the code.
    pub async fn start_authorization_with_options(
        &self,
        redirect_uri: &str,
        scopes: &Scope,
        prompt: Option<&str>,
        max_age: Option<u64>,
    ) -> R<AuthorizationRequest> {
        if prompt.is_some_and(|p| !matches!(p, "login" | "none")) {
            return Err(SsoError::Configuration);
        }
        self.redirect(redirect_uri)?;
        if !scopes.contains("openid") {
            return Err(SsoError::Configuration);
        }
        let d = self.discovery().await?;
        let mut url = parse(&d.authorization_endpoint)?;
        let verifier = random()?;
        let nonce = random()?;
        let state = random()?;
        url.query_pairs_mut().extend_pairs([
            ("response_type", "code"),
            ("client_id", &self.cfg().client_id),
            ("redirect_uri", redirect_uri),
            ("scope", scopes.as_str()),
            ("state", state.expose()),
            ("nonce", nonce.expose()),
            (
                "code_challenge",
                &B64.encode(Sha256::digest(verifier.expose().as_bytes())),
            ),
            ("code_challenge_method", "S256"),
        ]);
        if let Some(p) = prompt {
            url.query_pairs_mut().append_pair("prompt", p);
        }
        if let Some(age) = max_age {
            url.query_pairs_mut()
                .append_pair("max_age", &age.to_string());
        }
        Ok(AuthorizationRequest {
            max_age,
            url: url.as_str().to_owned().into(),
            state,
            nonce,
            verifier,
            redirect: redirect_uri.into(),
            issuer: self.cfg().issuer.clone(),
            client_id: self.cfg().client_id.clone(),
        })
    }
    fn form<'a>(&'a self, url: Url, mut form: Vec<(&'a str, &'a str)>) -> RequestBuilder {
        form.push(("client_id", &self.cfg().client_id));
        if let Some(sec) = &self.cfg().secret {
            form.push(("client_secret", sec.expose()))
        }
        self.0.http.post(url).form(&form)
    }
    async fn tokens(&self, req: RequestBuilder) -> R<TokenSet> {
        let (status, b) = self.request(req).await?;
        decode_token_response(status, &b)
    }
    /// Consume a flow and exchange the code only after checking callback state. Verifies both tokens and requires nonce, freshness and the same subject.
    pub async fn exchange_code(
        &self,
        code: &SecretString,
        state: &str,
        flow: AuthorizationRequest,
    ) -> R<TokenSet> {
        if flow.issuer != self.cfg().issuer
            || flow.client_id != self.cfg().client_id
            || !verify::same(flow.state.expose(), state)
            || code.expose().is_empty()
        {
            return Err(SsoError::Authorization);
        }
        let url = self.back(&self.discovery().await?.token_endpoint)?;
        let t = self
            .tokens(self.form(
                url,
                vec![
                    ("grant_type", "authorization_code"),
                    ("code", code.expose()),
                    ("redirect_uri", &flow.redirect),
                    ("code_verifier", flow.verifier.expose()),
                ],
            ))
            .await?;
        let id = self
            .validate_id_token(
                t.id_token.as_ref().ok_or(SsoError::Protocol)?,
                Some(&flow.nonce),
                flow.max_age,
            )
            .await?;
        let access = self
            .validate_access_token(&t.access_token, &Audience::exact(&self.cfg().client_id)?)
            .await?;
        if id.identity.sub != access.identity.sub {
            return Err(SsoError::InvalidToken);
        }
        Ok(t)
    }
    /// Rotate a refresh token; the RP must atomically replace its stored token.
    pub async fn refresh(&self, refresh: &SecretString) -> R<TokenSet> {
        self.refresh_for_subject(refresh, None).await
    }
    /// Rotate, verify the returned access token and any ID token, and optionally
    /// bind the newly issued identity to the RP's existing authenticated subject.
    pub async fn refresh_for_subject(
        &self,
        refresh: &SecretString,
        expected_subject: Option<&str>,
    ) -> R<TokenSet> {
        let url = self.back(&self.discovery().await?.token_endpoint)?;
        let t = self
            .tokens(self.form(
                url,
                vec![
                    ("grant_type", "refresh_token"),
                    ("refresh_token", refresh.expose()),
                ],
            ))
            .await?;
        let access = self
            .validate_access_token(&t.access_token, &Audience::exact(&self.cfg().client_id)?)
            .await?;
        if expected_subject.is_some_and(|s| access.identity.sub != s) {
            return Err(SsoError::InvalidToken);
        }
        if let Some(raw) = &t.id_token
            && self.validate_id_token(raw, None, None).await?.identity.sub != access.identity.sub
        {
            return Err(SsoError::InvalidToken);
        }
        Ok(t)
    }
    /// Revoke a refresh token. Does not log out the browser.
    pub async fn revoke(&self, refresh: &SecretString) -> R<()> {
        let url = self.back(&self.discovery().await?.revocation_endpoint)?;
        let (s, _) = self
            .request(self.form(
                url,
                vec![
                    ("token", refresh.expose()),
                    ("token_type_hint", "refresh_token"),
                ],
            ))
            .await?;
        if s == 200 {
            Ok(())
        } else {
            Err(SsoError::Protocol)
        }
    }
    /// Build an RP-initiated browser logout URL. The optional target must be registered at the SSO.
    pub async fn logout_url(
        &self,
        hint: &SecretString,
        post_logout: Option<&str>,
    ) -> R<SecretString> {
        let mut url = parse(&self.discovery().await?.end_session_endpoint)?;
        url.query_pairs_mut()
            .append_pair("id_token_hint", hint.expose());
        if let Some(s) = post_logout {
            self.redirect(s)?;
            url.query_pairs_mut()
                .append_pair("post_logout_redirect_uri", s);
        }
        Ok(url.as_str().to_owned().into())
    }
    #[cfg(feature = "axum")]
    pub(crate) fn audience(&self) -> R<Audience> {
        Audience::exact(&self.cfg().client_id)
    }
}
impl AuthorizationRequest {
    /// Original freshness requirement to preserve in the protected RP record.
    pub fn max_age(&self) -> Option<u64> {
        self.max_age
    }
    /// Expose the verifier for secure server-side persistence only (never send it to the browser).
    pub fn server_verifier(&self) -> &SecretString {
        &self.verifier
    }
}
impl SsoClient {
    /// Rehydrate the owner's previously saved, browser-bound, one-time authorization record.
    /// Never populate these fields from browser parameters; callback state is passed separately to exchange.
    pub fn restore_authorization(
        &self,
        redirect_uri: &str,
        state: SecretString,
        nonce: SecretString,
        verifier: SecretString,
    ) -> R<AuthorizationRequest> {
        self.restore_authorization_with_max_age(redirect_uri, state, nonce, verifier, None)
    }
    /// Restore the original server-stored max_age with its nonce, verifier and state.
    /// Use this variant if a freshness requirement was requested.
    pub fn restore_authorization_with_max_age(
        &self,
        redirect_uri: &str,
        state: SecretString,
        nonce: SecretString,
        verifier: SecretString,
        max_age: Option<u64>,
    ) -> R<AuthorizationRequest> {
        self.redirect(redirect_uri)?;
        let safe = |s: &str| {
            s.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._~-".contains(&c))
        };
        if !(43..=128).contains(&verifier.expose().len())
            || !safe(verifier.expose())
            || [&state, &nonce]
                .iter()
                .any(|s| !(16..=128).contains(&s.expose().len()) || !safe(s.expose()))
        {
            return Err(SsoError::Configuration);
        }
        Ok(AuthorizationRequest {
            max_age,
            url: "".to_owned().into(),
            state,
            nonce,
            verifier,
            redirect: redirect_uri.into(),
            issuer: self.cfg().issuer.clone(),
            client_id: self.cfg().client_id.clone(),
        })
    }
    /// Fetch UserInfo for a verified access token and bind the returned subject to that token.
    pub async fn userinfo(&self, t: &SecretString, aud: &Audience) -> R<UserInfo> {
        let claims = self.validate_access_token(t, aud).await?;
        let url = self.back(&self.discovery().await?.userinfo_endpoint)?;
        let (status, b) = self
            .request(self.0.http.get(url).bearer_auth(t.expose()))
            .await?;
        if status == 401 {
            return Err(SsoError::InvalidToken);
        }
        if status == 403 {
            return Err(SsoError::Authorization);
        }
        if status != 200 {
            return Err(SsoError::Protocol);
        }
        let info: UserInfo = serde_json::from_slice(&b).map_err(|_| SsoError::Protocol)?;
        if info.sub != claims.identity.sub {
            return Err(SsoError::InvalidToken);
        }
        Ok(info)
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

mod step_up;
mod tokens;
