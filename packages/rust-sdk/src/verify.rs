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
pub(crate) fn keys(data: &[u8]) -> Result<Keys, SsoError> {
    let fail = SsoError::JwksUnavailable;
    let v: Value = serde_json::from_slice(data).map_err(|_| fail)?;
    let jwks = v["keys"].as_array().ok_or(fail)?;
    if jwks.is_empty() || jwks.len() > 16 {
        return Err(fail);
    }
    let mut keys = BTreeMap::new();
    for j in jwks {
        let k = j["kid"].as_str().filter(|s| valid_kid(s)).ok_or(fail)?;
        if j["kty"] != "RSA"
            || j["alg"] != "RS256"
            || j["use"] != "sig"
            || ["d", "p", "q", "dp", "dq", "qi", "oth"]
                .iter()
                .any(|f| j.get(f).is_some())
        {
            return Err(fail);
        }
        if let Some(ops) = j.get("key_ops")
            && ops
                .as_array()
                .is_none_or(|a| a.len() != 1 || a[0] != "verify")
        {
            return Err(fail);
        }
        let n = j["n"].as_str().ok_or(fail)?;
        let e = j["e"].as_str().ok_or(fail)?;
        let modulus = B64.decode(n).map_err(|_| fail)?;
        if !(256..=1024).contains(&modulus.len())
            || modulus[0] == 0
            || modulus.len() * 8 - (modulus[0].leading_zeros() as usize) < 2048
        {
            return Err(fail);
        }
        let exponent = B64.decode(e).map_err(|_| fail)?;
        if exponent.is_empty()
            || exponent.len() > 4
            || exponent[0] == 0
            || exponent.last().is_none_or(|b| b % 2 == 0)
            || exponent.as_slice() == [1]
        {
            return Err(fail);
        }
        let key = DecodingKey::from_rsa_components(n, e).map_err(|_| fail)?;
        if keys.insert(k.to_owned(), Arc::new(key)).is_some() {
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
    if header.alg != Algorithm::RS256
        || header.jwk.is_some()
        || header.jku.is_some()
        || header.x5u.is_some()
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
    if v["token_use"] != kind
        || iat > now
        || exp <= iat
        || nbf.is_some_and(|x| x > now)
        || auth_time.is_some_and(|x| x > iat)
    {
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
    if !audiences.contains(aud.as_str())
        || (audiences.len() > 1 || v.get("azp").is_some()) && v["azp"] != aud.as_str()
    {
        return Err(invalid());
    }
    Ok(())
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

pub(crate) fn claims(
    token: &SecretString,
    key: &DecodingKey,
    issuer: &str,
    aud: &Audience,
    kind: &str,
) -> Result<(IdentityClaims, Value), SsoError> {
    let v = authenticated_claims(token, key, issuer, aud)?;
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
pub(crate) fn proof(
    id: IdentityClaims,
    v: &Value,
    b: &StepUpBinding,
) -> Result<StepUpProofClaims, SsoError> {
    let err = SsoError::StepUpBinding;
    let methods = id.amr.iter().map(String::as_str).collect::<Vec<_>>();
    let policy = match b.assurance.as_str() {
        "reauth_basic" => matches!(&methods[..], ["pwd"] | ["hwk"]),
        "reauth_mfa" => matches!(&methods[..], ["hwk"] | ["otp", "pwd"]),
        "reauth_strict" => matches!(&methods[..], ["hwk", "pwd"]),
        "reauth_password_mfa" => matches!(&methods[..], ["otp", "pwd"] | ["hwk", "pwd"]),
        _ => false,
    };
    if !policy
        || id.sub != b.subject
        || id.acr.as_deref() != Some(&b.assurance)
        || v["action"] != b.action
        || v["payload_hash"] != b.payload_hash
        || id.security_revision.is_none()
        || !v["nonce"]
            .as_str()
            .is_some_and(|v| same(v, b.nonce.expose()))
        || !valid_action(&b.action)
        || !valid_digest(&b.payload_hash)
    {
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
