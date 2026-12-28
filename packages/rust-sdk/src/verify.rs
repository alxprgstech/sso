use crate::*;
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use jsonwebtoken::{Algorithm, DecodingKey, Validation, decode, decode_header, errors::ErrorKind};
use serde_json::Value;
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};
use subtle::ConstantTimeEq;

pub(crate) type Keys = BTreeMap<String, Arc<DecodingKey>>;
pub(crate) fn same(left: &str, right: &str) -> bool {
    bool::from(left.as_bytes().ct_eq(right.as_bytes()))
}
pub(crate) fn now() -> Result<u64, SsoError> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .map_err(|_| SsoError::Configuration)
}
fn valid_kid(k: &str) -> bool {
    !k.is_empty()
        && k.len() <= 128
        && k.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
}
// A JWKS is a public verification-key set. Reject metadata that could make
// the key's algorithm or purpose ambiguous, including private RSA fields.
fn validate_jwk_metadata(j: &Value) -> Result<(), SsoError> {
    let fail = SsoError::JwksUnavailable;
    let public_signing_profile = [("kty", "RSA"), ("alg", "RS256"), ("use", "sig")];
    if !public_signing_profile
        .into_iter()
        .all(|(field, required)| j[field] == required)
    {
        return Err(fail);
    }
    if ["d", "p", "q", "dp", "dq", "qi", "oth"]
        .iter()
        .any(|f| j.get(f).is_some())
    {
        return Err(fail);
    }
    // If key_ops is advertised, only the singleton ["verify"] is accepted.
    match j.get("key_ops") {
        None => Ok(()),
        Some(Value::Array(ops)) if matches!(ops.as_slice(), [Value::String(op)] if op == "verify") => {
            Ok(())
        }
        _ => Err(fail),
    }
}

fn validate_rsa_modulus(n: &str) -> Result<(), SsoError> {
    let fail = SsoError::JwksUnavailable;
    let modulus = B64.decode(n).map_err(|_| fail)?;
    if !(256..=1024).contains(&modulus.len()) {
        return Err(fail);
    }
    // A genuine 2048-bit minimum, not merely a 256-byte padded encoding.
    if modulus[0] == 0 || modulus.len() * 8 - (modulus[0].leading_zeros() as usize) < 2048 {
        return Err(fail);
    }
    Ok(())
}

fn validate_rsa_exponent(e: &str) -> Result<(), SsoError> {
    let fail = SsoError::JwksUnavailable;
    let exponent = B64.decode(e).map_err(|_| fail)?;
    // A nonempty, minimally encoded unsigned 32-bit value.
    if exponent.len() > 4 || exponent.first().is_none_or(|byte| *byte == 0) {
        return Err(fail);
    }
    // Check the numerical exponent rather than special-casing byte patterns.
    let value = exponent
        .iter()
        .fold(0u32, |value, &byte| (value << 8) | u32::from(byte));
    if value < 3 || value.is_multiple_of(2) {
        return Err(fail);
    }
    Ok(())
}

fn public_rsa_key(j: &Value) -> Result<(&str, Arc<DecodingKey>), SsoError> {
    let fail = SsoError::JwksUnavailable;
    let kid = j["kid"].as_str().filter(|s| valid_kid(s)).ok_or(fail)?;
    validate_jwk_metadata(j)?;
    let n = j["n"].as_str().ok_or(fail)?;
    let e = j["e"].as_str().ok_or(fail)?;
    validate_rsa_modulus(n)?;
    validate_rsa_exponent(e)?;
    let key = DecodingKey::from_rsa_components(n, e).map_err(|_| fail)?;
    Ok((kid, Arc::new(key)))
}

pub(crate) fn keys(data: &[u8]) -> Result<Keys, SsoError> {
    let fail = SsoError::JwksUnavailable;
    let v: Value = serde_json::from_slice(data).map_err(|_| fail)?;
    let jwks = v["keys"].as_array().ok_or(fail)?;
    if jwks.is_empty() || jwks.len() > 16 {
        return Err(fail);
    }
    let mut keys = BTreeMap::new();
    for jwk in jwks {
        let (kid, key) = public_rsa_key(jwk)?;
        if keys.insert(kid.to_owned(), key).is_some() {
            return Err(fail);
        }
    }
    Ok(keys)
}
pub(crate) fn kid(token: &SecretString) -> Result<String, SsoError> {
    let t = token.expose();
    if t.len() > 16384 || t.split('.').count() != 3 {
        return Err(SsoError::InvalidToken);
    }
    let header = decode_header(t).map_err(|_| SsoError::InvalidToken)?;
    if header.alg != Algorithm::RS256 {
        return Err(SsoError::InvalidToken);
    }
    // Reject typed remote/embedded key hints before examining the raw header
    // for forbidden extensions, including keys advertised with a null value.
    if [
        header.jwk.is_some(),
        header.jku.is_some(),
        header.x5u.is_some(),
    ]
    .into_iter()
    .any(|present| present)
    {
        return Err(SsoError::InvalidToken);
    }
    let raw = B64
        .decode(t.split('.').next().unwrap_or(""))
        .map_err(|_| SsoError::InvalidToken)?;
    let hv: Value = serde_json::from_slice(&raw).map_err(|_| SsoError::InvalidToken)?;
    if ["crit", "b64", "jwk", "jku", "x5u"]
        .iter()
        .any(|k| hv.get(k).is_some())
    {
        return Err(SsoError::InvalidToken);
    }
    header
        .kid
        .filter(|k| valid_kid(k))
        .ok_or(SsoError::InvalidToken)
}
fn invalid() -> SsoError {
    SsoError::InvalidToken
}
fn bounded(value: &Value, max: usize) -> Result<&str, SsoError> {
    value
        .as_str()
        .filter(|v| !v.is_empty() && v.chars().count() <= max)
        .ok_or_else(invalid)
}
fn opt_string(v: &Value, key: &str, max: usize) -> Result<Option<String>, SsoError> {
    v.get(key)
        .map(|x| bounded(x, max).map(str::to_owned))
        .transpose()
}
fn opt_int(v: &Value, key: &str) -> Result<Option<u64>, SsoError> {
    v.get(key)
        .map(|x| x.as_u64().ok_or_else(invalid))
        .transpose()
}
// These claims are read only after the RS256 signature and the library's
// issuer/audience/required-claim checks have succeeded.
fn authenticated_claims(
    token: &SecretString,
    key: &DecodingKey,
    issuer: &str,
    aud: &Audience,
) -> Result<Value, SsoError> {
    let mut val = Validation::new(Algorithm::RS256);
    val.validate_nbf = true;
    val.leeway = 0;
    val.set_audience(&[aud.as_str()]);
    val.set_issuer(&[issuer]);
    val.set_required_spec_claims(&["aud", "exp", "iss", "sub"]);
    let authenticated = decode::<Value>(token.expose(), key, &val)
        .map_err(|e| {
            if matches!(e.kind(), ErrorKind::ExpiredSignature) {
                SsoError::TokenExpired
            } else {
                invalid()
            }
        })?
        .claims;
    Ok(authenticated)
}

struct TemporalClaims {
    iat: u64,
    exp: u64,
    auth_time: Option<u64>,
}

fn temporal_claims(v: &Value, kind: &str) -> Result<TemporalClaims, SsoError> {
    let now = now()?;
    let iat = v["iat"].as_u64().ok_or_else(invalid)?;
    let exp = v["exp"].as_u64().ok_or_else(invalid)?;
    let auth_time = opt_int(v, "auth_time")?;
    let nbf = opt_int(v, "nbf")?;
    if v["token_use"] != kind {
        return Err(invalid());
    }
    // First establish the issuance interval, then constrain optional times.
    // A malformed token never becomes a merely expired one.
    if iat > now || exp <= iat {
        return Err(invalid());
    }
    if nbf.is_some_and(|x| x > now) || auth_time.is_some_and(|x| x > iat) {
        return Err(invalid());
    }
    if exp <= now {
        return Err(SsoError::TokenExpired);
    }
    Ok(TemporalClaims {
        iat,
        exp,
        auth_time,
    })
}

fn id_audiences(v: &Value) -> Result<BTreeSet<&str>, SsoError> {
    let mut audiences = BTreeSet::new();
    if let Some(s) = v.as_str() {
        audiences.insert(s);
        return Ok(audiences);
    }
    let entries = v
        .as_array()
        .filter(|a| !a.is_empty() && a.len() <= 10)
        .ok_or_else(invalid)?;
    for entry in entries {
        if !audiences.insert(bounded(entry, 255)?) {
            return Err(invalid());
        }
    }
    Ok(audiences)
}

// Access tokens and hosted proofs must have one exact string audience. Only
// ID tokens permit the OIDC audience-array / authorized-party contract.
fn validate_audience(v: &Value, aud: &Audience, kind: &str) -> Result<(), SsoError> {
    if kind != "id_token" {
        return (v["aud"] == aud.as_str()).then_some(()).ok_or_else(invalid);
    }
    let audiences = id_audiences(&v["aud"])?;
    if !audiences.contains(aud.as_str()) {
        return Err(invalid());
    }
    // A single audience without an authorized party is valid. Every multi-
    // audience token, and every advertised azp, must bind to this exact RP.
    if audiences.len() == 1 && v.get("azp").is_none() {
        return Ok(());
    }
    (v["azp"] == aud.as_str()).then_some(()).ok_or_else(invalid)
}

fn claim_roles(v: &Value) -> Result<Vec<String>, SsoError> {
    let mut roles = Vec::new();
    if let Some(r) = v.get("roles") {
        let a = r
            .as_array()
            .filter(|a| a.len() <= 100)
            .ok_or_else(invalid)?;
        for role in a {
            roles.push(bounded(role, 64)?.to_owned());
        }
    }
    Ok(roles)
}

fn claim_methods(v: &Value) -> Result<BTreeSet<String>, SsoError> {
    let mut amr = BTreeSet::new();
    if let Some(raw) = v.get("amr") {
        let a = raw
            .as_array()
            .filter(|a| !a.is_empty() && a.len() <= 4)
            .ok_or_else(invalid)?;
        for method in a {
            let m = method.as_str().ok_or_else(invalid)?;
            if !matches!(m, "pwd" | "otp" | "hwk" | "mfa") || !amr.insert(m.to_owned()) {
                return Err(invalid());
            }
        }
    }
    Ok(amr)
}

fn claim_assurance(v: &Value, kind: &str) -> Result<Option<String>, SsoError> {
    let acr = opt_string(v, "acr", 255)?;
    if kind != "external_step_up_proof"
        && acr
            .as_deref()
            .is_some_and(|x| !matches!(x, "urn:alxprgs:acr:pwd" | "urn:alxprgs:acr:mfa"))
    {
        return Err(invalid());
    }
    Ok(acr)
}

// Only these three token families are accepted by the SDK. Keep the
// expected issuer, audience and token use together in one trusted policy.
pub(crate) enum TokenKind {
    AccessToken,
    IdToken,
    StepUpProof,
}

impl TokenKind {
    fn as_str(&self) -> &'static str {
        match self {
            Self::AccessToken => "access_token",
            Self::IdToken => "id_token",
            Self::StepUpProof => "external_step_up_proof",
        }
    }
}

pub(crate) struct ClaimPolicy<'a> {
    pub(crate) issuer: &'a str,
    pub(crate) audience: &'a Audience,
    pub(crate) kind: TokenKind,
}

pub(crate) fn claims(
    token: &SecretString,
    key: &DecodingKey,
    policy: ClaimPolicy<'_>,
) -> Result<(IdentityClaims, Value), SsoError> {
    let aud = policy.audience;
    let kind = policy.kind.as_str();
    let v = authenticated_claims(token, key, policy.issuer, aud)?;
    let TemporalClaims {
        iat,
        exp,
        auth_time,
    } = temporal_claims(&v, kind)?;
    validate_audience(&v, aud, kind)?;
    let roles = claim_roles(&v)?;
    let amr = claim_methods(&v)?;
    let acr = claim_assurance(&v, kind)?;
    opt_string(&v, "nonce", 255)?;
    opt_string(&v, "jti", 255)?;
    Ok((
        IdentityClaims {
            sub: bounded(&v["sub"], 255)?.to_owned(),
            iss: bounded(&v["iss"], 255)?.to_owned(),
            aud: aud.as_str().to_owned(),
            iat,
            exp,
            auth_time,
            amr,
            acr,
            security_revision: opt_int(&v, "security_revision")?,
            preferred_username: opt_string(&v, "preferred_username", 255)?,
            email: opt_string(&v, "email", 255)?,
            email_verified: v
                .get("email_verified")
                .map(|x| x.as_bool().ok_or_else(invalid))
                .transpose()?,
            roles,
        },
        v,
    ))
}
// The issuer's assurance label must correspond to the precise authenticated
// method set. These are sorted (BTreeSet) and never broadened by resemblance.
fn proof_methods_match(id: &IdentityClaims, assurance: &str) -> bool {
    let methods = id.amr.iter().map(String::as_str).collect::<Vec<_>>();
    match assurance {
        "reauth_basic" => matches!(&methods[..], ["pwd"] | ["hwk"]),
        "reauth_mfa" => matches!(&methods[..], ["hwk"] | ["otp", "pwd"]),
        "reauth_strict" => matches!(&methods[..], ["hwk", "pwd"]),
        "reauth_password_mfa" => matches!(&methods[..], ["otp", "pwd"] | ["hwk", "pwd"]),
        _ => false,
    }
}

fn proof_identity_matches(id: &IdentityClaims, binding: &StepUpBinding) -> bool {
    proof_methods_match(id, &binding.assurance)
        && id.sub == binding.subject
        && id.acr.as_deref() == Some(&binding.assurance)
}

// The proof is signed, but it still has to identify the RP-owned pending
// action. Nonce comparison remains constant-time and is checked before use.
fn proof_binding_matches(id: &IdentityClaims, v: &Value, b: &StepUpBinding) -> bool {
    if !proof_identity_matches(id, b) {
        return false;
    }
    if v["action"] != b.action || v["payload_hash"] != b.payload_hash {
        return false;
    }
    if id.security_revision.is_none()
        || !v["nonce"]
            .as_str()
            .is_some_and(|v| same(v, b.nonce.expose()))
    {
        return false;
    }
    valid_action(&b.action) && valid_digest(&b.payload_hash)
}

pub(crate) fn proof(
    id: IdentityClaims,
    v: &Value,
    b: &StepUpBinding,
) -> Result<StepUpProofClaims, SsoError> {
    let err = SsoError::StepUpBinding;
    if !proof_binding_matches(&id, v, b) {
        return Err(err);
    }
    let auth_time = id.auth_time.ok_or(err)?;
    if now()?.saturating_sub(auth_time) > 300 {
        return Err(SsoError::StepUpExpired);
    }
    Ok(StepUpProofClaims {
        transaction_id: bounded(&v["transaction_id"], 255)
            .map_err(|_| err)?
            .to_owned(),
        jti: bounded(&v["jti"], 255).map_err(|_| err)?.to_owned(),
        identity: id,
        action: b.action.clone(),
        payload_hash: b.payload_hash.clone(),
    })
}
pub(crate) fn valid_action(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || b"_.:-".contains(&c))
        && s.as_bytes()[0].is_ascii_alphanumeric()
}
pub(crate) fn valid_digest(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f'))
}

#[cfg(test)]
mod claims_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn temporal_validation_preserves_invalid_before_expired() {
        let current = now().unwrap();
        let expired = json!({
            "token_use": "access_token",
            "iat": current - 20,
            "exp": current - 10,
        });
        assert!(matches!(
            temporal_claims(&expired, "access_token"),
            Err(SsoError::TokenExpired)
        ));
        let invalid_times = [
            ("token_use", json!("id_token")),
            ("iat", json!(current + 600)),
            ("exp", json!(current - 20)),
            ("nbf", json!(current + 600)),
            ("auth_time", json!(current)),
        ];
        for (field, value) in invalid_times {
            let mut malformed = expired.clone();
            malformed[field] = value;
            assert!(matches!(
                temporal_claims(&malformed, "access_token"),
                Err(SsoError::InvalidToken)
            ));
        }
    }

    #[test]
    fn rsa_exponent_numeric_boundaries_preserve_wire_contract() {
        for encoded in [
            vec![3],
            vec![255],
            vec![1, 1],
            vec![1, 0, 1],
            vec![128, 0, 0, 1],
            vec![255; 4],
        ] {
            assert_eq!(validate_rsa_exponent(&B64.encode(encoded)), Ok(()));
        }
        for encoded in [
            vec![0],
            vec![0, 0, 0, 3],
            vec![1, 0],
            vec![255, 255, 255, 254],
            vec![1, 0, 0, 0, 1],
        ] {
            assert_eq!(
                validate_rsa_exponent(&B64.encode(encoded)),
                Err(SsoError::JwksUnavailable)
            );
        }
    }

    #[test]
    fn public_jwks_rejects_noncanonical_modulus_exponent_and_key_purpose() {
        let n = B64.encode([0x80; 256]);
        let good = json!({"kid":"valid","kty":"RSA","alg":"RS256","use":"sig","n":n,"e":"AQAB"});
        assert!(public_rsa_key(&good).is_ok());
        for v in [
            vec![0x80; 255],
            vec![0x7f; 256],
            vec![0; 257],
            vec![0x80; 1025],
        ] {
            assert_eq!(
                validate_rsa_modulus(&B64.encode(v)),
                Err(SsoError::JwksUnavailable)
            );
        }
        for v in [vec![], vec![0, 3], vec![1], vec![2], vec![1, 0, 0, 0, 1]] {
            assert_eq!(
                validate_rsa_exponent(&B64.encode(v)),
                Err(SsoError::JwksUnavailable)
            );
        }
        for (field, value) in [
            ("key_ops", json!(null)),
            ("key_ops", json!("verify")),
            ("key_ops", json!([])),
            ("key_ops", json!([null])),
            ("key_ops", json!(["sign"])),
            ("key_ops", json!(["verify", "verify"])),
            ("key_ops", json!(["verify", "sign"])),
            ("d", json!(null)),
            ("kty", json!("EC")),
            ("use", json!("enc")),
            ("alg", json!("HS256")),
        ] {
            let mut bad = good.clone();
            bad[field] = value;
            assert!(matches!(
                public_rsa_key(&bad),
                Err(SsoError::JwksUnavailable)
            ));
        }
        for field in ["kty", "alg", "use"] {
            let mut bad = good.clone();
            bad.as_object_mut().unwrap().remove(field);
            assert_eq!(validate_jwk_metadata(&bad), Err(SsoError::JwksUnavailable));
        }
        for field in ["d", "p", "q", "dp", "dq", "qi", "oth"] {
            let mut bad = good.clone();
            bad[field] = Value::Null;
            assert_eq!(validate_jwk_metadata(&bad), Err(SsoError::JwksUnavailable));
        }
        let mut permitted = good.clone();
        permitted["key_ops"] = json!(["verify"]);
        assert!(public_rsa_key(&permitted).is_ok());
        let duplicate = json!({"keys":[good.clone(), good]});
        assert!(matches!(
            keys(duplicate.to_string().as_bytes()),
            Err(SsoError::JwksUnavailable)
        ));
    }

    #[test]
    fn audience_boundaries_and_authorized_party_are_unchanged() {
        let aud = Audience::exact("rp").unwrap();
        for v in [
            json!({"aud": "rp"}),
            json!({"aud": ["rp"]}),
            json!({"aud": ["rp", "other"], "azp": "rp"}),
        ] {
            assert!(validate_audience(&v, &aud, "id_token").is_ok());
        }
        for v in [
            json!({"aud": ["rp", "rp"], "azp": "rp"}),
            json!({"aud": ["rp", "other"]}),
            json!({"aud": ["rp"], "azp": "other"}),
            json!({"aud": "rp", "azp": null}),
            json!({"aud": []}),
            json!({"aud": ["other"]}),
        ] {
            assert_eq!(
                validate_audience(&v, &aud, "id_token"),
                Err(SsoError::InvalidToken)
            );
        }
        for kind in ["access_token", "external_step_up_proof"] {
            assert!(validate_audience(&json!({"aud":"rp"}), &aud, kind).is_ok());
            assert_eq!(
                validate_audience(&json!({"aud":["rp"]}), &aud, kind),
                Err(SsoError::InvalidToken)
            );
        }
    }

    #[test]
    fn claim_method_and_role_cardinality_remains_strict() {
        assert!(claim_methods(&json!({})).unwrap().is_empty());
        for v in [
            json!({"amr": []}),
            json!({"amr":["pwd","pwd"]}),
            json!({"amr":["other"]}),
            json!({"amr":null}),
        ] {
            assert_eq!(claim_methods(&v), Err(SsoError::InvalidToken));
        }
        assert_eq!(
            claim_methods(&json!({"amr":["pwd","otp"]})).unwrap().len(),
            2
        );
        assert!(claim_roles(&json!({"roles":[]})).unwrap().is_empty());
        assert_eq!(
            claim_roles(&json!({"roles": vec!["role"; 101]})),
            Err(SsoError::InvalidToken)
        );
        assert_eq!(
            claim_roles(&json!({"roles": [null]})),
            Err(SsoError::InvalidToken)
        );
    }
}
