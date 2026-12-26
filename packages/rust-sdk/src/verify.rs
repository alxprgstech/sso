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
pub(crate) fn claims(
    token: &SecretString,
    key: &DecodingKey,
    issuer: &str,
    aud: &Audience,
    kind: &str,
) -> Result<(IdentityClaims, Value), SsoError> {
    let mut val = Validation::new(Algorithm::RS256);
    val.validate_nbf = true;
    val.leeway = 0;
    val.set_audience(&[aud.as_str()]);
    val.set_issuer(&[issuer]);
    val.set_required_spec_claims(&["aud", "exp", "iss", "sub"]);
    let v = decode::<Value>(token.expose(), key, &val)
        .map_err(|e| {
            if matches!(e.kind(), ErrorKind::ExpiredSignature) {
                SsoError::TokenExpired
            } else {
                invalid()
            }
        })?
        .claims;
    let now = now()?;
    let iat = v["iat"].as_u64().ok_or_else(invalid)?;
    let exp = v["exp"].as_u64().ok_or_else(invalid)?;
    let auth_time = opt_int(&v, "auth_time")?;
    let nbf = opt_int(&v, "nbf")?;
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
    if kind == "id_token" {
        let mut ac = BTreeSet::new();
        if let Some(s) = v["aud"].as_str() {
            ac.insert(s);
        } else {
            let a = v["aud"].as_array().ok_or_else(invalid)?;
            if a.is_empty() || a.len() > 10 {
                return Err(invalid());
            }
            for x in a {
                if !ac.insert(bounded(x, 255)?) {
                    return Err(invalid());
                }
            }
        }
        if !ac.contains(aud.as_str())
            || (ac.len() > 1 || v.get("azp").is_some()) && v["azp"] != aud.as_str()
        {
            return Err(invalid());
        }
    } else if v["aud"] != aud.as_str() {
        return Err(invalid());
    }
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
    let acr = opt_string(&v, "acr", 255)?;
    if kind != "external_step_up_proof"
        && acr
            .as_deref()
            .is_some_and(|x| !matches!(x, "urn:alxprgs:acr:pwd" | "urn:alxprgs:acr:mfa"))
    {
        return Err(invalid());
    }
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
