//! Hosted challenge lifecycle and RP-owned storage.
use super::config::parse;
use super::oauth::random;
use super::{R, SsoClient, SsoConfig, StepUpAction, StepUpRequest};
use crate::{SecretString, SsoError, StepUpBinding, StepUpProofClaims, verify};
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use url::Url;

fn valid_step_up_description(description: &str) -> bool {
    !description.is_empty()
        && description.chars().count() <= 280
        && description.trim() == description
        && !description
            .chars()
            .any(|c| c.is_control() || c == '<' || c == '>')
}

fn valid_action_binding(challenge: &StepUpAction<'_>) -> bool {
    verify::valid_action(challenge.action) && verify::valid_digest(challenge.payload_hash)
}

fn supported_step_up_assurance(assurance: &str) -> bool {
    matches!(
        assurance,
        "reauth_basic" | "reauth_mfa" | "reauth_strict" | "reauth_password_mfa"
    )
}

// Validate the RP-owned challenge before generating or transmitting any
// request credentials. UUID canonicalization remains part of this boundary.
fn validated_step_up_subject(challenge: &StepUpAction<'_>) -> R<String> {
    let subject = uuid::Uuid::parse_str(challenge.subject)
        .map_err(|_| SsoError::Configuration)?
        .to_string();
    if !valid_action_binding(challenge) || !supported_step_up_assurance(challenge.assurance) {
        return Err(SsoError::Configuration);
    }
    if !valid_step_up_description(challenge.description)
        || !(30..=300).contains(&challenge.ttl_seconds)
    {
        return Err(SsoError::Configuration);
    }
    Ok(subject)
}

fn step_up_request_token(v: &Value) -> R<&str> {
    v["request_token"]
        .as_str()
        .filter(|s| {
            !s.is_empty()
                && s.len() <= 256
                && s.bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
        })
        .ok_or(SsoError::Protocol)
}

// A syntactically valid provider response must still be bound to the exact
// initiating action and trusted browser origin before its URL may escape.
fn bound_step_up_url(v: &Value, frontend: &Url, challenge: &StepUpAction<'_>) -> R<Url> {
    let request_token = step_up_request_token(v)?;
    let url = parse(v["authorization_url"].as_str().ok_or(SsoError::Protocol)?)
        .map_err(|_| SsoError::Protocol)?;
    let path = format!("/step-up/{request_token}");
    // Match the exact canonical locator as one tuple, without interpreting a
    // provider-supplied query or ever selecting a new browser origin.
    let actual_locator = (url.origin(), url.path(), url.query());
    let expected_locator = (frontend.origin(), path.as_str(), None);
    if actual_locator != expected_locator {
        return Err(SsoError::StepUpBinding);
    }
    let pending_action = [
        ("action", challenge.action),
        ("payload_hash", challenge.payload_hash),
        ("assurance", challenge.assurance),
    ];
    if !pending_action
        .into_iter()
        .all(|(field, expected)| v[field] == expected)
    {
        return Err(SsoError::StepUpBinding);
    }
    Ok(url)
}

fn step_up_expiry(v: &Value, ttl_seconds: u16) -> R<u64> {
    let expires_at = time::OffsetDateTime::parse(
        v["expires_at"].as_str().ok_or(SsoError::Protocol)?,
        &time::format_description::well_known::Rfc3339,
    )
    .map_err(|_| SsoError::Protocol)?
    .unix_timestamp();
    let now = verify::now()?;
    let expires_at = u64::try_from(expires_at)
        .map_err(|_| SsoError::StepUpExpired)?
        .min(now + u64::from(ttl_seconds));
    if expires_at <= now {
        return Err(SsoError::StepUpExpired);
    }
    Ok(expires_at)
}

impl SsoClient {
    async fn step_post(&self, path: &str, data: Value) -> R<Value> {
        let secret = self.cfg().secret.as_ref().ok_or(SsoError::Configuration)?;
        let req = self
            .0
            .http
            .post(self.path(path))
            .basic_auth(&self.cfg().client_id, Some(secret.expose()))
            .json(&data);
        let (status, bytes) = self.request(req).await?;
        let v: Value = serde_json::from_slice(&bytes).map_err(|_| SsoError::Protocol)?;
        if matches!(status, 200 | 201) {
            return Ok(v);
        }
        let code = v["error"]
            .as_str()
            .or_else(|| v["detail"]["error"].as_str());
        Err(match (code, status) {
            (Some("proof_replayed"), _) => SsoError::StepUpReplay,
            (Some("step_up_expired" | "proof_expired"), _) | (_, 410) => SsoError::StepUpExpired,
            (
                Some(
                    "step_up_policy_denied"
                    | "assurance_unavailable"
                    | "step_up_factor_unavailable"
                    | "step_up_method_not_allowed",
                ),
                _,
            ) => SsoError::StepUpPolicy,
            (Some("step_up_not_enabled" | "feature_disabled" | "step_up_client_inactive"), _)
            | (_, 404) => SsoError::StepUpUnavailable,
            (_, 401) => SsoError::StepUpAuthentication,
            _ => SsoError::Protocol,
        })
    }
    /// Create an external, hosted, one-time action challenge for a confidential RP.
    pub async fn create_step_up(&self, challenge: StepUpAction<'_>) -> R<StepUpRequest> {
        self.redirect(challenge.redirect_uri)?;
        let subject = validated_step_up_subject(&challenge)?;
        let state = random()?;
        let nonce = random()?;
        let verifier = random()?;
        let v = self
            .step_post(
                "/api/v1/step-up/requests",
                json!({
                    "subject": subject,
                    "action": challenge.action,
                    "payload_hash": challenge.payload_hash,
                    "assurance": challenge.assurance,
                    "description": challenge.description,
                    "redirect_uri": challenge.redirect_uri,
                    "state": state.expose(),
                    "nonce": nonce.expose(),
                    "code_challenge": B64.encode(Sha256::digest(verifier.expose().as_bytes())),
                    "code_challenge_method": "S256",
                    "ttl_seconds": challenge.ttl_seconds,
                }),
            )
            .await?;
        let url = bound_step_up_url(&v, &self.cfg().frontend, &challenge)?;
        let expires_at = step_up_expiry(&v, challenge.ttl_seconds)?;
        Ok(StepUpRequest {
            url: url.as_str().to_owned().into(),
            state,
            verifier,
            redirect: challenge.redirect_uri.into(),
            binding: StepUpBinding {
                subject,
                action: challenge.action.into(),
                payload_hash: challenge.payload_hash.into(),
                assurance: challenge.assurance.into(),
                nonce,
            },
            expires_at,
            issuer: self.cfg().issuer.clone(),
            client_id: self.cfg().client_id.clone(),
        })
    }
    /// Redeem a proof once at the provider, then validate its signed, transaction-bound claims.
    /// The RP must atomically consume its own browser-bound action record as well.
    pub async fn redeem_step_up(
        &self,
        code: &SecretString,
        callback_state: &str,
        flow: StepUpRequest,
    ) -> R<StepUpProofClaims> {
        flow.validate_callback(self.cfg(), callback_state)?;
        let v=self.step_post("/api/v1/step-up/redeem",json!({"code":code.expose(),"code_verifier":flow.verifier.expose(),"redirect_uri":flow.redirect})).await?;
        let proof = v["proof"]
            .as_str()
            .ok_or(SsoError::StepUpBinding)?
            .to_owned()
            .into();
        self.validate_step_up_proof(&proof, &flow.binding).await
    }
}
impl StepUpRequest {
    // All RP-owned callback checks precede any provider redemption; state
    // remains constant-time and expiry preserves the distinct error category.
    fn validate_callback(&self, cfg: &SsoConfig, callback_state: &str) -> R<()> {
        if (&self.issuer, &self.client_id) != (&cfg.issuer, &cfg.client_id) {
            return Err(SsoError::StepUpBinding);
        }
        if !verify::same(self.state.expose(), callback_state) {
            return Err(SsoError::StepUpBinding);
        }
        if verify::now()? >= self.expires_at {
            return Err(SsoError::StepUpExpired);
        }
        Ok(())
    }

    /// Persist only in the RP's protected, one-time server-side store. This serialized
    /// value contains credentials: never put it in cookies, links, or application logs.
    pub fn to_server_record(&self) -> SecretString {
        json!({"v":1,"url":self.url.expose(),"state":self.state.expose(),"verifier":self.verifier.expose(),"redirect":self.redirect,"issuer":self.issuer,"client_id":self.client_id,"subject":self.binding.subject,"action":self.binding.action,"payload_hash":self.binding.payload_hash,"assurance":self.binding.assurance,"nonce":self.binding.nonce.expose(),"exp":self.expires_at}).to_string().into()
    }
    /// Hosted request token. Only this part and the public hosted URL may be sent to a browser.
    pub fn request_token(&self) -> &str {
        self.url.expose().rsplit('/').next().unwrap_or("")
    }
}
fn stored_step_up_record(
    record: &SecretString,
    cfg: &SsoConfig,
    expected_subject: &str,
) -> R<Value> {
    let fail = SsoError::StepUpBinding;
    if record.expose().len() > 8192 {
        return Err(fail);
    }
    let v: Value = serde_json::from_str(record.expose()).map_err(|_| fail)?;
    if v["v"] != 1 {
        return Err(fail);
    }
    // Every RP-owned identity binding must match before expiry or locator checks.
    let identity = [
        ("issuer", cfg.issuer.as_str()),
        ("client_id", cfg.client_id.as_str()),
        ("subject", expected_subject),
    ];
    if !identity
        .iter()
        .all(|(field, expected)| v[*field] == *expected)
    {
        return Err(fail);
    }
    Ok(v)
}

fn stored_step_up_field<'a>(v: &'a Value, key: &str) -> R<&'a str> {
    v[key]
        .as_str()
        .filter(|x| !x.is_empty())
        .ok_or(SsoError::StepUpBinding)
}

fn stored_step_up_expiry(v: &Value) -> R<u64> {
    let expires_at = v["exp"].as_u64().ok_or(SsoError::StepUpBinding)?;
    if expires_at <= verify::now()? {
        return Err(SsoError::StepUpExpired);
    }
    Ok(expires_at)
}

fn valid_stored_step_up_path(path: &str) -> bool {
    path.strip_prefix("/step-up/").is_some_and(|s| {
        !s.is_empty()
            && s.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
    })
}

// A restored record has different trust provenance from the provider create
// response, but its redirect to the hosted UI still must bind to our origin.
fn stored_step_up_url(v: &Value, frontend: &Url) -> R<Url> {
    let fail = SsoError::StepUpBinding;
    let url = parse(stored_step_up_field(v, "url")?).map_err(|_| fail)?;
    if url.origin() != frontend.origin() {
        return Err(fail);
    }
    if !valid_stored_step_up_path(url.path()) || url.query().is_some() {
        return Err(fail);
    }
    Ok(url)
}

fn stored_step_up_binding(
    v: &Value,
    expected_subject: &str,
    nonce: SecretString,
) -> R<StepUpBinding> {
    let binding = StepUpBinding {
        subject: expected_subject.into(),
        action: stored_step_up_field(v, "action")?.into(),
        payload_hash: stored_step_up_field(v, "payload_hash")?.into(),
        assurance: stored_step_up_field(v, "assurance")?.into(),
        nonce,
    };
    if !verify::valid_action(&binding.action) || !verify::valid_digest(&binding.payload_hash) {
        return Err(SsoError::StepUpBinding);
    }
    Ok(binding)
}

impl SsoClient {
    /// Restore a protected RP-owned record, never browser-supplied JSON. Binding to the
    /// logged-in RP subject is mandatory. Consume the RP record once before redemption.
    pub fn restore_step_up(
        &self,
        record: &SecretString,
        expected_subject: &str,
    ) -> R<StepUpRequest> {
        let v = stored_step_up_record(record, self.cfg(), expected_subject)?;
        let expires_at = stored_step_up_expiry(&v)?;
        let url = stored_step_up_url(&v, &self.cfg().frontend)?;
        let f = self.restore_authorization(
            stored_step_up_field(&v, "redirect")?,
            stored_step_up_field(&v, "state")?.to_owned().into(),
            stored_step_up_field(&v, "nonce")?.to_owned().into(),
            stored_step_up_field(&v, "verifier")?.to_owned().into(),
        )?;
        let binding = stored_step_up_binding(&v, expected_subject, f.nonce)?;
        Ok(StepUpRequest {
            url: url.as_str().to_owned().into(),
            state: f.state,
            verifier: f.verifier,
            redirect: f.redirect,
            binding,
            expires_at,
            issuer: f.issuer,
            client_id: f.client_id,
        })
    }
}

#[cfg(test)]
mod challenge_tests {
    use super::*;

    #[test]
    fn protected_restore_rejects_wrong_context_before_expiry_or_locator() {
        let frontend = Url::parse("https://issuer.example.test/").unwrap();
        let cfg = SsoConfig::new("https://issuer.example.test", "rp").unwrap();
        let data = json!({"v":1,"issuer":"https://issuer.example.test","client_id":"rp","subject":"subject","exp":0,
            "url":"https://issuer.example.test/step-up/token"});
        let record: SecretString = data.to_string().into();
        assert_eq!(
            stored_step_up_record(&record, &cfg, "wrong"),
            Err(SsoError::StepUpBinding)
        );
        let v = stored_step_up_record(&record, &cfg, "subject").unwrap();
        for (field, value) in [
            ("v", json!(2)),
            ("issuer", json!("https://other.example.test")),
            ("client_id", json!("other")),
            ("subject", json!(null)),
        ] {
            let mut bad = data.clone();
            bad[field] = value;
            assert_eq!(
                stored_step_up_record(&bad.to_string().into(), &cfg, "subject"),
                Err(SsoError::StepUpBinding)
            );
        }
        assert_eq!(stored_step_up_expiry(&v), Err(SsoError::StepUpExpired));
        assert!(stored_step_up_url(&v, &frontend).is_ok());
        for url in [
            "https://issuer.example.test/step-up/",
            "https://issuer.example.test/step-up/a/b",
            "https://other.example.test/step-up/token",
            "https://issuer.example.test/step-up/token?q=1",
        ] {
            let mut bad = data.clone();
            bad["url"] = json!(url);
            assert_eq!(
                stored_step_up_url(&bad, &frontend),
                Err(SsoError::StepUpBinding)
            );
        }
    }

    struct LocatorFixture {
        frontend: Url,
        challenge: StepUpAction<'static>,
        response: Value,
    }

    impl LocatorFixture {
        fn new() -> Self {
            let challenge = StepUpAction {
                subject: "00000000-0000-0000-0000-000000000001",
                action: "document.view",
                payload_hash: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                assurance: "reauth_mfa",
                description: "Read a document",
                redirect_uri: "https://rp.example.test/callback",
                ttl_seconds: 300,
            };
            let response = json!({"request_token":"token","authorization_url":"https://issuer.example.test/step-up/token",
                "action":challenge.action,"payload_hash":challenge.payload_hash,"assurance":challenge.assurance});
            Self {
                frontend: Url::parse("https://issuer.example.test/").unwrap(),
                challenge,
                response,
            }
        }

        fn assert_rejected(&self, field: &str, value: Value, expected: SsoError) {
            let mut bad = self.response.clone();
            bad[field] = value;
            assert_eq!(
                bound_step_up_url(&bad, &self.frontend, &self.challenge),
                Err(expected)
            );
        }
    }

    #[test]
    fn response_locator_accepts_exact_binding() {
        let fixture = LocatorFixture::new();
        assert_eq!(
            validated_step_up_subject(&fixture.challenge).unwrap(),
            fixture.challenge.subject
        );
        assert!(
            bound_step_up_url(&fixture.response, &fixture.frontend, &fixture.challenge).is_ok()
        );
    }

    #[test]
    fn response_locator_rejects_invalid_syntax() {
        let fixture = LocatorFixture::new();
        for (field, value) in [
            ("request_token", json!("bad/token")),
            ("authorization_url", json!("not a URL")),
            (
                "authorization_url",
                json!("https://issuer.example.test/step-up/token#"),
            ),
            (
                "authorization_url",
                json!("https://someone@issuer.example.test/step-up/token"),
            ),
        ] {
            fixture.assert_rejected(field, value, SsoError::Protocol);
        }
    }

    #[test]
    fn response_locator_rejects_wrong_binding() {
        let fixture = LocatorFixture::new();
        for (field, value) in [
            (
                "authorization_url",
                json!("https://other.example.test/step-up/token"),
            ),
            (
                "authorization_url",
                json!("https://issuer.example.test/step-up/token?x=1"),
            ),
            (
                "authorization_url",
                json!("https://issuer.example.test/step-up/token?"),
            ),
            (
                "authorization_url",
                json!("https://issuer.example.test/step-up/other"),
            ),
            (
                "authorization_url",
                json!("https://issuer.example.test:8443/step-up/token"),
            ),
            ("action", json!("different.action")),
            ("payload_hash", json!("other")),
            ("assurance", json!("reauth_basic")),
        ] {
            fixture.assert_rejected(field, value, SsoError::StepUpBinding);
        }
    }

    #[test]
    fn challenge_description_rejects_invalid_content() {
        for description in ["", " trailing ", "invalid<script>", "with\nnewline"] {
            assert!(!valid_step_up_description(description));
        }
    }
}
