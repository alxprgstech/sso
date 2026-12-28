//! Browser authorization, PKCE, RP-owned flow restoration, token exchange and UserInfo.
use super::config::parse;
use super::{AuthorizationOptions, AuthorizationRequest, R, SsoClient, SsoConfig, UserInfo};
use crate::{Audience, Scope, SecretString, SsoError, TokenSet, verify};
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use rand::{RngCore, rngs::OsRng};
use reqwest::RequestBuilder;
use sha2::{Digest, Sha256};
use url::Url;

pub(super) fn random() -> R<SecretString> {
    let mut b = [0; 32];
    OsRng
        .try_fill_bytes(&mut b)
        .map_err(|_| SsoError::Configuration)?;
    Ok(B64.encode(b).into())
}

// Both the PKCE verifier and browser flow secrets use the unreserved
// character set, with different minimum lengths and the same maximum.
fn validate_stored_secret(secret: &SecretString, minimum: usize) -> R<()> {
    let value = secret.expose();
    if !(minimum..=128).contains(&value.len()) {
        return Err(SsoError::Configuration);
    }
    if !value
        .bytes()
        .all(|c| c.is_ascii_alphanumeric() || b"._~-".contains(&c))
    {
        return Err(SsoError::Configuration);
    }
    Ok(())
}

impl AuthorizationRequest {
    // All callback checks precede discovery and code exchange. The signed
    // issuer/client identity and constant-time state comparison stay distinct.
    fn validate_callback(&self, cfg: &SsoConfig, code: &SecretString, state: &str) -> R<()> {
        if (&self.issuer, &self.client_id) != (&cfg.issuer, &cfg.client_id) {
            return Err(SsoError::Authorization);
        }
        if !verify::same(self.state.expose(), state) {
            return Err(SsoError::Authorization);
        }
        if code.expose().is_empty() {
            return Err(SsoError::Authorization);
        }
        Ok(())
    }
}

impl SsoClient {
    /// Create fresh PKCE S256, state and nonce and a browser authorization URL.
    pub async fn start_authorization(
        &self,
        redirect_uri: &str,
        scopes: &Scope,
    ) -> R<AuthorizationRequest> {
        self.begin_authorization(AuthorizationOptions {
            redirect_uri,
            scopes,
            prompt: None,
            max_age: None,
        })
        .await
    }
    /// Begin a flow with optional prompt ("login" or "none") and maximum
    /// authentication age. The same max_age is enforced when exchanging the code.
    /// This convenience entry point remains available for existing clients; new
    /// code may use the grouped [AuthorizationOptions] with [Self::begin_authorization].
    pub async fn start_authorization_with_options(
        &self,
        redirect_uri: &str,
        scopes: &Scope,
        prompt: Option<&str>,
        max_age: Option<u64>,
    ) -> R<AuthorizationRequest> {
        self.begin_authorization(AuthorizationOptions {
            redirect_uri,
            scopes,
            prompt,
            max_age,
        })
        .await
    }

    /// Begin a fresh PKCE authorization flow with grouped browser inputs.
    pub async fn begin_authorization(
        &self,
        options: AuthorizationOptions<'_>,
    ) -> R<AuthorizationRequest> {
        let AuthorizationOptions {
            redirect_uri,
            scopes,
            prompt,
            max_age,
        } = options;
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
    /// Consume a flow and exchange the code only after checking callback state. Verifies both tokens and requires nonce, freshness and the same subject.
    pub async fn exchange_code(
        &self,
        code: &SecretString,
        state: &str,
        flow: AuthorizationRequest,
    ) -> R<TokenSet> {
        flow.validate_callback(self.cfg(), code, state)?;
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
        self.validate_exchanged_tokens(&t, &flow).await?;
        Ok(t)
    }

    // Validate the ID token with the saved nonce and freshness constraints,
    // then the access token with the exact RP audience, before binding subjects.
    async fn validate_exchanged_tokens(
        &self,
        tokens: &TokenSet,
        flow: &AuthorizationRequest,
    ) -> R<()> {
        let id = self
            .validate_id_token(
                tokens.id_token.as_ref().ok_or(SsoError::Protocol)?,
                Some(&flow.nonce),
                flow.max_age,
            )
            .await?;
        let access = self
            .validate_access_token(
                &tokens.access_token,
                &Audience::exact(&self.cfg().client_id)?,
            )
            .await?;
        if id.identity.sub != access.identity.sub {
            return Err(SsoError::InvalidToken);
        }
        Ok(())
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
        validate_stored_secret(&verifier, 43)?;
        validate_stored_secret(&state, 16)?;
        validate_stored_secret(&nonce, 16)?;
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
