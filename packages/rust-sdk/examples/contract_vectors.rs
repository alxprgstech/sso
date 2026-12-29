//! Run each ephemeral shared vector using actual public SDK calls.
use alxprgs_sso::*;
use serde::Deserialize;
use serde_json::Value;
use std::{collections::BTreeMap, error::Error};
#[derive(Deserialize)]
struct Bundle {
    version: String,
    issuer: String,
    audience: String,
    cases: Vec<Case>,
}
#[derive(Deserialize)]
struct Case {
    name: String,
    kind: String,
    token: SecretString,
    #[serde(default)]
    bindings: Value,
}
fn binding(v: &Value, k: &str) -> Result<String, SsoError> {
    v[k].as_str()
        .map(str::to_owned)
        .ok_or(SsoError::Configuration)
}
async fn run(c: &SsoClient, a: &Audience, x: &Case) -> Result<(), SsoError> {
    let b = &x.bindings;
    match x.kind.as_str() {
        "access" => c.validate_access_token(&x.token, a).await.map(|_| ()),
        "id" => c
            .validate_id_token(
                &x.token,
                b["nonce"].as_str().map(|n| n.to_owned().into()).as_ref(),
                b["max_age"].as_u64(),
            )
            .await
            .map(|_| ()),
        "step_up" => c
            .validate_step_up_proof(
                &x.token,
                &StepUpBinding {
                    subject: binding(b, "subject")?,
                    action: binding(b, "action")?,
                    payload_hash: binding(b, "payload_hash")?,
                    assurance: binding(b, "assurance")?,
                    nonce: binding(b, "nonce")?.into(),
                },
            )
            .await
            .map(|_| ()),
        _ => Err(SsoError::Configuration),
    }
}
#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn Error>> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    if args.len() != 2 {
        return Err("usage: contract_vectors BUNDLE MOCK_BASE".into());
    }
    let b: Bundle = serde_json::from_slice(&std::fs::read(&args[0])?)?;
    if b.version != "1" {
        return Err("unknown vector version".into());
    }
    let c = SsoClient::new(SsoConfig::local(&b.issuer, &args[1], &b.audience)?)?;
    let a = Audience::exact(b.audience)?;
    let mut out = BTreeMap::new();
    for x in &b.cases {
        let code = run(&c, &a, x)
            .await
            .map(|_| "ok")
            .unwrap_or_else(SsoError::code);
        if out.insert(&x.name, code).is_some() {
            return Err("duplicate case name".into());
        }
    }
    println!("{}", serde_json::to_string(&out)?);
    Ok(())
}
