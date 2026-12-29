//! Issuer identity, trusted origins and client policy configuration.
use super::{R, SsoConfig};
use crate::{SecretString, SsoError};
use std::time::Duration;
use url::{Host, Url};

fn url_has_credentials(url: &Url) -> bool {
    !url.username().is_empty() || url.password().is_some()
}

fn unsafe_url_character(c: char) -> bool {
    c.is_control() || c.is_whitespace() || c == '\\'
}

pub(super) fn parse(raw: &str) -> R<Url> {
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
pub(super) fn tls(url: &Url, local: bool) -> bool {
    url.scheme() == "https" || (local && url.scheme() == "http" && loopback(url))
}
fn host_url(raw: &str, local: bool) -> R<Url> {
    let u = parse(raw)?;
    // Configured origins cannot carry endpoint paths or query parameters.
    if (u.path(), u.query()) != ("/", None) {
        return Err(SsoError::Configuration);
    }
    if !tls(&u, local) {
        return Err(SsoError::Configuration);
    }
    Ok(u)
}
fn validate_client_id(id: &str) -> R<()> {
    if !(1..=64).contains(&id.len()) || id.chars().any(char::is_control) {
        return Err(SsoError::Configuration);
    }
    Ok(())
}

// Both endpoint origins have passed the same strict origin/TLS policy before
// constructing a configuration. The exact issuer claim stays separate.
struct TrustedOrigins {
    issuer_name: String,
    issuer: Url,
    transport: Url,
    local: bool,
}

impl TrustedOrigins {
    fn parse(issuer: &str, transport: &str, local: bool) -> R<Self> {
        let issuer_origin = host_url(issuer, local)?;
        let transport = host_url(transport, local)?;
        if issuer.len() > 255 {
            return Err(SsoError::Configuration);
        }
        // Keep the exact signed claim together with its validated origin.
        // Never reconstruct it from URL normalization.
        Ok(Self {
            issuer_name: issuer.to_owned(),
            issuer: issuer_origin,
            transport,
            local,
        })
    }
}

impl SsoConfig {
    /// Production configuration. Issuer and audience are never inferred from untrusted input.
    pub fn new(issuer: &str, client_id: &str) -> R<Self> {
        Self::build(client_id, TrustedOrigins::parse(issuer, issuer, false)?)
    }
    /// Explicit local profile; HTTP is accepted only for loopback. The expected issuer stays pinned.
    pub fn local(issuer: &str, transport: &str, client_id: &str) -> R<Self> {
        Self::build(client_id, TrustedOrigins::parse(issuer, transport, true)?)
    }
    fn build(id: &str, origins: TrustedOrigins) -> R<Self> {
        validate_client_id(id)?;
        Ok(Self {
            issuer: origins.issuer_name,
            frontend: origins.issuer.clone(),
            origin: origins.issuer,
            transport: origins.transport,
            client_id: id.into(),
            secret: None,
            local: origins.local,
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
