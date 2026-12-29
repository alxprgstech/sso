//! Local interoperability harness. Only use isolated, synthetic data and trusted pipes.
use alxprgs_sso::*;
use serde_json::{Value, json};
use std::io::{self, Read};
fn field<'a>(v: &'a Value, k: &str) -> Result<&'a str, SsoError> {
    v[k].as_str().ok_or(SsoError::Configuration)
}
fn secret(v: &Value, k: &str) -> Result<SecretString, SsoError> {
    Ok(field(v, k)?.to_owned().into())
}
fn set(t: TokenSet) -> Value {
    json!({"access_token":t.access_token.expose(),"id_token":t.id_token.as_ref().map(SecretString::expose),"refresh_token":t.refresh_token.as_ref().map(SecretString::expose),"token_type":t.token_type,"expires_in":t.expires_in})
}
fn configured_client(data: &Value, aud: &str) -> Result<SsoClient, SsoError> {
    let mut cfg = SsoConfig::local(field(data, "issuer")?, field(data, "transport")?, aud)?;
    if let Some(s) = data["secret"].as_str() {
        cfg = cfg.confidential(s.to_owned().into())?;
    }
    if let Some(origin) = data["frontend_url"]
        .as_str()
        .or_else(|| data["frontend"].as_str())
    {
        cfg = cfg.with_frontend(origin)?;
    }
    SsoClient::new(cfg)
}

async fn authorize(c: &SsoClient, data: &Value) -> Result<Value, SsoError> {
    let f = c
        .start_authorization_with_options(
            field(data, "redirect_uri")?,
            &Scope::parse(data["scope"].as_str().unwrap_or("openid profile email"))?,
            data["prompt"].as_str(),
            data["max_age"].as_u64(),
        )
        .await?;
    Ok(
        json!({"url":f.url.expose(),"state":f.state.expose(),"nonce":f.nonce.expose(),"verifier":f.server_verifier().expose()}),
    )
}

async fn exchange(c: &SsoClient, data: &Value) -> Result<Value, SsoError> {
    let f = c.restore_authorization_with_max_age(
        field(data, "redirect_uri")?,
        secret(data, "state")?,
        secret(data, "nonce")?,
        secret(data, "verifier")?,
        data["max_age"].as_u64(),
    )?;
    Ok(set(c
        .exchange_code(&secret(data, "code")?, field(data, "state")?, f)
        .await?))
}

async fn step_create(c: &SsoClient, data: &Value) -> Result<Value, SsoError> {
    let req = c
        .create_step_up(StepUpAction {
            subject: field(data, "subject")?,
            action: field(data, "action")?,
            payload_hash: field(data, "payload_hash")?,
            assurance: field(data, "assurance")?,
            description: field(data, "description")?,
            redirect_uri: field(data, "redirect_uri")?,
            ttl_seconds: u16::try_from(data["ttl_seconds"].as_u64().unwrap_or(120))
                .map_err(|_| SsoError::Configuration)?,
        })
        .await?;
    Ok(
        json!({"request_token":req.request_token(),"state":req.state.expose(),"request":req.to_server_record().expose()}),
    )
}

async fn step_redeem(c: &SsoClient, data: &Value) -> Result<Value, SsoError> {
    let f = c.restore_step_up(&secret(data, "request")?, field(data, "subject")?)?;
    let proof = c
        .redeem_step_up(&secret(data, "code")?, field(data, "state")?, f)
        .await?;
    Ok(json!({"sub":proof.identity.sub,"action":proof.action}))
}

async fn run(data: &Value) -> Result<Value, SsoError> {
    let aud = field(data, "audience")?;
    let c = configured_client(data, aud)?;
    match field(data, "op")? {
        "authorize" => authorize(&c, data).await,
        "exchange" => exchange(&c, data).await,
        "refresh" => Ok(set(c.refresh(&secret(data, "refresh_token")?).await?)),
        "revoke" => {
            c.revoke(&secret(data, "token")?).await?;
            Ok(json!({}))
        }
        "userinfo" => {
            let v = c
                .userinfo(&secret(data, "access_token")?, &Audience::exact(aud)?)
                .await?;
            Ok(json!({"sub":v.sub}))
        }
        "logout" => {
            let url = c
                .logout_url(
                    &secret(data, "id_token")?,
                    data["post_logout_redirect_uri"].as_str(),
                )
                .await?;
            Ok(json!({"url":url.expose()}))
        }
        "step_create" => step_create(&c, data).await,
        "step_redeem" => step_redeem(&c, data).await,
        _ => Err(SsoError::Configuration),
    }
}
#[tokio::main(flavor = "current_thread")]
async fn main() {
    let mut b = Vec::new();
    let out = if io::stdin().take(262145).read_to_end(&mut b).is_ok() && b.len() <= 262144 {
        match serde_json::from_slice(&b) {
            Ok(v) => run(&v).await,
            Err(_) => Err(SsoError::Configuration),
        }
    } else {
        Err(SsoError::Configuration)
    };
    println!("{}", out.unwrap_or_else(|e| json!({"error":e.code()})));
}
