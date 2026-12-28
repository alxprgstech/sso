//! Bounded HTTP transport and pinned, single-flight discovery.
use super::config::{parse, tls};
use super::{Discovery, R, SsoClient, SsoConfig};
use crate::SsoError;
use reqwest::{Client, RequestBuilder};
use std::time::{Duration, Instant};
use url::Url;

pub(super) fn configured_http(cfg: &SsoConfig) -> R<Client> {
    Client::builder()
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
        .map_err(|_| SsoError::Configuration)
}

impl SsoClient {
    pub(super) fn back(&self, endpoint: &str) -> R<Url> {
        let u = parse(endpoint).map_err(|_| SsoError::Discovery)?;
        let pinned = [self.cfg().origin.origin(), self.cfg().transport.origin()];
        if !pinned.contains(&u.origin()) {
            return Err(SsoError::Discovery);
        }
        if u.query().is_some() {
            return Err(SsoError::Discovery);
        }
        // Only the endpoint path is transferred to the configured backchannel.
        Ok(self.path(u.path()))
    }
    pub(super) fn path(&self, path: &str) -> Url {
        let mut u = self.cfg().transport.clone();
        u.set_path(path);
        u
    }
    pub(super) fn redirect(&self, uri: &str) -> R<Url> {
        let url = parse(uri)?;
        if uri.len() > 512 || !tls(&url, self.cfg().local) {
            return Err(SsoError::Configuration);
        }
        Ok(url)
    }
    pub(super) async fn request(&self, req: RequestBuilder) -> R<(u16, Vec<u8>)> {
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
}
