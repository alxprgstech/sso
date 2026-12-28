use super::tokens::decode_token_response;
use super::*;
use crate::{Scope, SecretString, SsoError, verify};
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use std::sync::atomic::{AtomicUsize, Ordering};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpListener,
    task::JoinHandle,
};
struct Mock {
    base: String,
    keys: Arc<RwLock<(u16, Value)>>,
    discovery: Arc<RwLock<Option<Value>>>,
    tokens: Arc<RwLock<Value>>,
    step_up: Arc<RwLock<(u16, Value)>>,
    fetches: Arc<AtomicUsize>,
    task: JoinHandle<()>,
}
impl Drop for Mock {
    fn drop(&mut self) {
        self.task.abort()
    }
}
fn jwk(k: &str) -> Value {
    let mut n = [0xa5; 256];
    n[255] |= 1;
    json!({"kty":"RSA","use":"sig","alg":"RS256","kid":k,"n":B64.encode(n),"e":"AQAB"})
}
impl Mock {
    async fn new() -> Self {
        let l = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", l.local_addr().unwrap());
        let keys = Arc::new(RwLock::new((200, json!({"keys":[jwk("initial")]}))));
        let discovery: Arc<RwLock<Option<Value>>> = Arc::default();
        let tokens = Arc::new(RwLock::new(json!({})));
        let token_state = tokens.clone();
        let step_up = Arc::new(RwLock::new((503, json!({}))));
        let step_state = step_up.clone();
        let fetches = Arc::new(AtomicUsize::new(0));
        let (b, k, d, f) = (
            base.clone(),
            keys.clone(),
            discovery.clone(),
            fetches.clone(),
        );
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut stream, _)) = l.accept().await else {
                    return;
                };
                let mut buf = [0; 4096];
                let n = stream.read(&mut buf).await.unwrap_or_default();
                let request = String::from_utf8_lossy(&buf[..n]);
                let path = request.split_whitespace().nth(1).unwrap_or("");
                let (status,v)=match path{"/.well-known/openid-configuration"=>(200,d.read().await.clone().unwrap_or_else(||json!({"issuer":"https://issuer.example.test","authorization_endpoint":format!("{b}/oauth/authorize"),"token_endpoint":format!("{b}/oauth/token"),"jwks_uri":format!("{b}/.well-known/jwks.json"),"end_session_endpoint":format!("{b}/oauth/logout"),"revocation_endpoint":format!("{b}/oauth/revoke"),"userinfo_endpoint":format!("{b}/oauth/userinfo")}))),
 "/oauth/token"=>(200,token_state.read().await.clone()),
 "/api/v1/step-up/requests"=>step_state.read().await.clone(),
 "/.well-known/jwks.json"=>{f.fetch_add(1,Ordering::SeqCst);k.read().await.clone()},_=>(404,json!({}))};
                let body = v.to_string();
                let bytes = format!(
                    "HTTP/1.1 {status} Response\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                );
                let _ = stream.write_all(bytes.as_bytes()).await;
            }
        });
        Self {
            base,
            keys,
            discovery,
            tokens,
            step_up,
            fetches,
            task,
        }
    }
    fn client(&self) -> SsoClient {
        SsoClient::new(
            SsoConfig::local("https://issuer.example.test", &self.base, "test-client").unwrap(),
        )
        .unwrap()
    }
    async fn age(c: &SsoClient, secs: u64) {
        let mut k = c.0.cache.write().await;
        k.updated = Some(Instant::now() - Duration::from_secs(secs));
        k.last_try = None;
    }
}
#[test]
fn transport_and_scope_are_fail_closed() {
    assert!(SsoConfig::new("http://server.invalid", "app").is_err());
    assert!(SsoConfig::local("https://issuer.example.test", "http://test.invalid", "app").is_err());
    assert!(SsoConfig::new("https://user@issuer.example.test", "a").is_err());
    assert!(SsoConfig::new("https://issuer.example.test/?dest=other", "a").is_err());
    assert!(Scope::parse("one two").unwrap().contains("one"));
    for s in ["a  b", "a b ", "", "a\tb", "f\\o", "hard\"quote"] {
        assert!(Scope::parse(s).is_err())
    }
    let v = SecretString::from("fixture-only-sensitive".to_owned());
    assert_eq!(format!("{v:?} / {v}"), "<redacted> / <redacted>");
}
#[test]
fn configured_origin_and_backchannel_pinning_rejects_noncanonical_endpoints() {
    let transport = "http://127.0.0.1:18080";
    let c =
        SsoClient::new(SsoConfig::local("https://issuer.example.test", transport, "app").unwrap())
            .unwrap();
    for endpoint in [
        "https://issuer.example.test/oauth/token",
        "https://issuer.example.test:443/oauth/token",
        "http://127.0.0.1:18080/oauth/token",
    ] {
        assert_eq!(
            c.back(endpoint).unwrap().as_str(),
            format!("{transport}/oauth/token")
        );
    }
    for endpoint in [
        "https://other.example.test/oauth/token",
        "https://issuer.example.test:8443/oauth/token",
        "http://127.0.0.1:18081/oauth/token",
        "https://issuer.example.test/oauth/token?",
        "https://issuer.example.test/oauth/token?x=1",
        "https://issuer.example.test/oauth/token#",
        "https://someone@issuer.example.test/oauth/token",
    ] {
        assert_eq!(c.back(endpoint), Err(SsoError::Discovery));
    }
    for origin in [
        "https://issuer.example.test/path",
        "https://issuer.example.test/?",
        "https://issuer.example.test/#",
        "http://issuer.example.test/",
    ] {
        assert!(matches!(
            SsoConfig::new(origin, "app"),
            Err(SsoError::Configuration)
        ));
    }
    assert!(
        SsoConfig::local(
            "https://issuer.example.test",
            "http://localhost:18080",
            "app"
        )
        .is_ok()
    );
}

#[tokio::test]
async fn fetches_are_single_flight_and_rotation_is_bounded() {
    let m = Mock::new().await;
    let c = m.client();
    let mut requests = Vec::new();
    for _ in 0..16 {
        let c = c.clone();
        requests.push(tokio::spawn(async move { c.key("initial").await.is_ok() }))
    }
    for r in requests {
        assert!(r.await.unwrap())
    }
    assert_eq!(m.fetches.load(Ordering::SeqCst), 1);
    *m.keys.write().await = (200, json!({"keys":[jwk("rotated")]}));
    assert!(c.key("rotated").await.is_ok());
    assert!(matches!(
        c.key("initial").await,
        Err(SsoError::InvalidToken)
    ));
    assert!(matches!(c.key("new").await, Err(SsoError::InvalidToken)));
    assert_eq!(m.fetches.load(Ordering::SeqCst), 2);
}
#[tokio::test]
async fn outdated_cache_only_for_outage_and_only_known_keys() {
    let m = Mock::new().await;
    let c = m.client();
    assert!(c.key("initial").await.is_ok());
    Mock::age(&c, 3605).await;
    *m.keys.write().await = (503, json!({}));
    assert!(c.key("initial").await.is_ok());
    assert!(matches!(
        c.key("absent").await,
        Err(SsoError::JwksUnavailable)
    ));
    assert_eq!(m.fetches.load(Ordering::SeqCst), 2);
    Mock::age(&c, 3901).await;
    assert!(matches!(
        c.key("initial").await,
        Err(SsoError::JwksUnavailable)
    ));
}
#[tokio::test]
async fn invalid_document_cannot_reuse_stale_keys() {
    let m = Mock::new().await;
    let c = m.client();
    assert!(c.key("initial").await.is_ok());
    Mock::age(&c, 3605).await;
    *m.keys.write().await = (200, json!({"keys":[jwk("dup"),jwk("dup")]}));
    assert!(matches!(
        c.key("initial").await,
        Err(SsoError::JwksUnavailable)
    ));
    assert!(c.0.cache.read().await.keys.is_empty());
}
#[tokio::test]
async fn discovery_checks_each_endpoint_and_issuer() {
    let m = Mock::new().await;
    let c = m.client();
    let mut d = json!({"issuer":"https://issuer.example.test","authorization_endpoint":format!("{}/oauth/authorize",m.base),"token_endpoint":format!("{}/other-path",m.base),"jwks_uri":format!("{}/.well-known/jwks.json",m.base),"end_session_endpoint":format!("{}/oauth/logout",m.base),"revocation_endpoint":format!("{}/oauth/revoke",m.base),"userinfo_endpoint":format!("{}/oauth/userinfo",m.base)});
    *m.discovery.write().await = Some(d.clone());
    assert!(matches!(c.discovery().await, Err(SsoError::Discovery)));
    d["token_endpoint"] = json!("https://other.example.test/oauth/token");
    *m.discovery.write().await = Some(d.clone());
    assert!(matches!(c.discovery().await, Err(SsoError::Discovery)));
    d["token_endpoint"] = json!(format!("{}/oauth/token", m.base));
    d["userinfo_endpoint"] = json!("https://issuer.example.test/oauth/userinfo");
    *m.discovery.write().await = Some(d.clone());
    assert!(matches!(c.discovery().await, Err(SsoError::Discovery)));
    d["userinfo_endpoint"] = json!(format!("{}/oauth/userinfo", m.base));
    d["issuer"] = json!(&m.base);
    *m.discovery.write().await = Some(d);
    assert!(matches!(c.discovery().await, Err(SsoError::Discovery)));
}
#[tokio::test]
async fn pkce_nonce_state_and_mismatched_callback() {
    let m = Mock::new().await;
    let c = m.client();
    let redirect = "https://rp.example.test/callback";
    let f = c
        .start_authorization(redirect, &Scope::parse("openid profile").unwrap())
        .await
        .unwrap();
    let second = c
        .start_authorization(redirect, &Scope::parse("openid").unwrap())
        .await
        .unwrap();
    assert_ne!(f.state.expose(), second.state.expose());
    assert_ne!(f.nonce.expose(), second.nonce.expose());
    let u = Url::parse(f.url.expose()).unwrap();
    let pairs = u
        .query_pairs()
        .collect::<std::collections::BTreeMap<_, _>>();
    assert_eq!(
        pairs["code_challenge"],
        B64.encode(Sha256::digest(f.server_verifier().expose().as_bytes()))
    );
    assert_eq!(pairs["code_challenge_method"], "S256");
    assert_eq!(pairs["nonce"], f.nonce.expose());
    assert!(matches!(
        c.exchange_code(&"synthetic-code".to_owned().into(), "other-state", f)
            .await,
        Err(SsoError::Authorization)
    ));
}
#[tokio::test]
async fn authenticated_record_preserves_freshness_policy() {
    let m = Mock::new().await;
    let c = m.client();
    let f = c
        .start_authorization_with_options(
            "https://rp.example.test/callback",
            &Scope::parse("openid").unwrap(),
            Some("login"),
            Some(0),
        )
        .await
        .unwrap();
    let u = Url::parse(f.url.expose()).unwrap();
    assert!(u.query_pairs().any(|(k, v)| k == "max_age" && v == "0"));
    assert!(u.query_pairs().any(|(k, v)| k == "prompt" && v == "login"));
    let restored = c
        .restore_authorization_with_max_age(
            &f.redirect,
            f.state.clone(),
            f.nonce.clone(),
            f.verifier.clone(),
            f.max_age(),
        )
        .unwrap();
    assert_eq!(restored.max_age(), Some(0));
}
#[tokio::test]
async fn grouped_authorization_options_preserve_legacy_contract() {
    let mock = Mock::new().await;
    let client = mock.client();
    let scopes = Scope::parse("openid profile").unwrap();
    let redirect_uri = "https://rp.example.test/callback";
    let legacy = client
        .start_authorization_with_options(redirect_uri, &scopes, Some("login"), Some(0))
        .await
        .unwrap();
    let grouped = client
        .begin_authorization(AuthorizationOptions {
            redirect_uri,
            scopes: &scopes,
            prompt: Some("login"),
            max_age: Some(0),
        })
        .await
        .unwrap();
    assert_eq!(legacy.max_age(), grouped.max_age());
    let stable_pairs = |flow: &AuthorizationRequest| {
        Url::parse(flow.url.expose())
            .unwrap()
            .query_pairs()
            .into_owned()
            .filter(|(name, _)| !matches!(name.as_str(), "state" | "nonce" | "code_challenge"))
            .collect::<std::collections::BTreeMap<_, _>>()
    };
    assert_eq!(stable_pairs(&legacy), stable_pairs(&grouped));
    assert_ne!(legacy.state.expose(), grouped.state.expose());
    assert!(matches!(
        client
            .begin_authorization(AuthorizationOptions {
                redirect_uri,
                scopes: &scopes,
                prompt: Some("invalid"),
                max_age: None,
            })
            .await,
        Err(SsoError::Configuration)
    ));
}
// Interoperability fixture only. OpenSSL creates a fresh throwaway key in memory;
// no private key, signed bearer, or response from this test is persisted or logged.
fn ephemeral_rsa() -> (jsonwebtoken::EncodingKey, Value) {
    use std::{
        io::Write,
        process::{Command, Stdio},
    };
    fn run(args: &[&str], data: &[u8]) -> Vec<u8> {
        let mut p = Command::new("openssl")
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("OpenSSL fixture generator required");
        p.stdin.take().unwrap().write_all(data).unwrap();
        let out = p.wait_with_output().unwrap();
        assert!(out.status.success(), "OpenSSL test fixture failed");
        out.stdout
    }
    let raw = zeroize::Zeroizing::new(run(&["genrsa", "-traditional", "2048"], &[]));
    let der = zeroize::Zeroizing::new(run(&["rsa", "-traditional", "-outform", "DER"], &raw));
    let modulus = String::from_utf8(run(&["rsa", "-modulus", "-noout"], &raw)).unwrap();
    let hex = modulus.trim().strip_prefix("Modulus=").unwrap();
    let n = (0..hex.len())
        .step_by(2)
        .map(|p| u8::from_str_radix(&hex[p..p + 2], 16).unwrap())
        .collect::<Vec<_>>();
    (
        jsonwebtoken::EncodingKey::from_rsa_der(&der),
        json!({"alg":"RS256","kty":"RSA","use":"sig","kid":"fixture","e":"AQAB","n":B64.encode(n)}),
    )
}
#[tokio::test]
async fn callback_requires_valid_access_same_subject_and_bound_freshness() {
    let m = Mock::new().await;
    let c = m.client();
    let (key, jwk) = tokio::task::spawn_blocking(ephemeral_rsa).await.unwrap();
    *m.keys.write().await = (200, json!({"keys":[jwk]}));
    let mut h = jsonwebtoken::Header::new(jsonwebtoken::Algorithm::RS256);
    h.kid = Some("fixture".to_owned());
    for (access_subject, access_aud, age, expected_ok) in [
        ("user-a", "test-client", None, true),
        ("user-b", "test-client", None, false),
        ("user-a", "different-client", None, false),
        ("user-a", "test-client", Some(0), false),
    ] {
        let flow = c
            .start_authorization_with_options(
                "https://rp.example.test/callback",
                &Scope::parse("openid").unwrap(),
                None,
                age,
            )
            .await
            .unwrap();
        let now = verify::now().unwrap();
        let common = json!({"iss":"https://issuer.example.test","aud":"test-client","sub":"user-a","iat":now-20,"exp":now+300,"auth_time":now-30});
        let mut id = common.clone();
        id["token_use"] = json!("id_token");
        id["nonce"] = json!(flow.nonce.expose());
        let mut access = common;
        access["token_use"] = json!("access_token");
        access["scope"] = json!("openid");
        access["sub"] = json!(access_subject);
        access["aud"] = json!(access_aud);
        *m.tokens.write().await = json!({"access_token":jsonwebtoken::encode(&h,&access,&key).unwrap(),"id_token":jsonwebtoken::encode(&h,&id,&key).unwrap(),"token_type":"Bearer","expires_in":300});
        let state = flow.state.clone();
        let result = c
            .exchange_code(&"fixture-code".to_owned().into(), state.expose(), flow)
            .await;
        let refresh = c
            .refresh_for_subject(&"fixture-refresh".to_owned().into(), Some("user-a"))
            .await;
        assert_eq!(
            refresh.is_ok(),
            access_subject == "user-a" && access_aud == "test-client"
        );
        if expected_ok {
            assert!(result.is_ok())
        } else {
            assert!(matches!(result, Err(SsoError::InvalidToken)))
        }
    }
}

#[test]
fn shared_key_set_caps_and_header_extensions() {
    let all: Vec<_> = (0..17).map(|i| jwk(&format!("key-{i}"))).collect();
    assert!(verify::keys(&serde_json::to_vec(&json!({"keys":&all[..16]})).unwrap()).is_ok());
    assert!(matches!(
        verify::keys(&serde_json::to_vec(&json!({"keys":all})).unwrap()),
        Err(SsoError::JwksUnavailable)
    ));
    for field in ["crit", "b64", "jwk", "jku", "x5u"] {
        let mut h = json!({"alg":"RS256","kid":"fixture"});
        h[field] = Value::Null;
        let token = format!("{}.e30.AA", B64.encode(h.to_string()));
        assert!(matches!(
            verify::kid(&token.into()),
            Err(SsoError::InvalidToken)
        ));
    }
}

#[tokio::test]
async fn step_up_distinguishes_network_from_feature_unavailable() {
    let m = Mock::new().await;
    let c = SsoClient::new(
        SsoConfig::local("https://issuer.example.test", &m.base, "test-client")
            .unwrap()
            .confidential("synthetic-test-secret".to_owned().into())
            .unwrap(),
    )
    .unwrap();
    let action = || StepUpAction {
        subject: "00000000-0000-4000-8000-000000000001",
        action: "profile.update",
        payload_hash: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        assurance: "reauth_basic",
        description: "Fixture",
        redirect_uri: "https://rp.example.test/callback",
        ttl_seconds: 120,
    };
    for (status, body, expected) in [
        (
            503,
            json!({"error":"temporarily_unavailable"}),
            SsoError::Network,
        ),
        (500, json!({"error":"feature_disabled"}), SsoError::Network),
        (429, json!({"error":"rate_limited"}), SsoError::Network),
        (
            404,
            json!({"error":"step_up_not_enabled"}),
            SsoError::StepUpUnavailable,
        ),
        (
            403,
            json!({"error":"feature_disabled"}),
            SsoError::StepUpUnavailable,
        ),
    ] {
        *m.step_up.write().await = (status, body);
        assert!(matches!(c.create_step_up(action()).await,Err(e) if e==expected));
    }
}

#[test]
fn token_response_protocol_rejects_malformed_meta_and_secret_fields() {
    let valid = json!({"access_token":"access","id_token":"id","refresh_token":"refresh",
        "token_type":"bEaReR","expires_in":300,"scope":"openid profile"});
    let bytes = valid.to_string();
    assert!(decode_token_response(200, bytes.as_bytes()).is_ok());
    let access_only =
        json!({"access_token":"x".repeat(16384),"token_type":"Bearer","expires_in":1});
    assert!(decode_token_response(200, access_only.to_string().as_bytes()).is_ok());
    let nullable = json!({"access_token":"access","id_token":null,"refresh_token":null,
        "token_type":"Bearer","expires_in":1});
    assert!(decode_token_response(200, nullable.to_string().as_bytes()).is_ok());
    assert!(matches!(
        decode_token_response(201, bytes.as_bytes()),
        Err(SsoError::Protocol)
    ));
    for (field, invalid) in [
        ("access_token", json!("")),
        ("access_token", json!("x".repeat(16385))),
        ("id_token", json!("")),
        ("id_token", json!("x".repeat(16385))),
        ("refresh_token", json!("")),
        ("refresh_token", json!("x".repeat(16385))),
        ("token_type", json!("MAC")),
        ("expires_in", json!(0)),
        ("scope", json!("openid  profile")),
    ] {
        let mut malformed = valid.clone();
        malformed[field] = invalid;
        assert!(matches!(
            decode_token_response(200, malformed.to_string().as_bytes()),
            Err(SsoError::Protocol)
        ));
    }
}
