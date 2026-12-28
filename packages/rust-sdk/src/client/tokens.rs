//! Key cache and signed token entry points.
use super::*;
impl Cache {
    fn key_within(
        &self,
        kid: &str,
        age: Option<Duration>,
        limit: Duration,
    ) -> Option<Arc<DecodingKey>> {
        if age.is_some_and(|age| age < limit) {
            return self.keys.get(kid).cloned();
        }
        None
    }

    fn refresh_throttled(&self) -> bool {
        self.last_try
            .is_some_and(|t| t.elapsed() < Duration::from_secs(5))
    }

    // Only a transport failure can permit an old, previously authenticated
    // key. A successful response without this kid means an invalid token.
    fn throttled_key(
        &self,
        kid: &str,
        age: Option<Duration>,
        stale_limit: Duration,
    ) -> R<Arc<DecodingKey>> {
        if self.failed == Some(SsoError::Network)
            && let Some(key) = self.key_within(kid, age, stale_limit)
        {
            return Ok(key);
        }
        Err(if self.failed.is_some() {
            SsoError::JwksUnavailable
        } else {
            SsoError::InvalidToken
        })
    }
}

impl SsoClient {
    async fn cached(&self, kid: &str) -> Option<R<Arc<DecodingKey>>> {
        let c = self.0.cache.read().await;
        let age = c.updated.map(|t| t.elapsed());
        if let Some(key) = c.key_within(kid, age, self.cfg().ttl) {
            return Some(Ok(key));
        }
        if c.refresh_throttled() {
            return Some(c.throttled_key(kid, age, self.cfg().ttl + self.cfg().stale));
        }
        None
    }

    pub(super) async fn key(&self, kid: &str) -> R<Arc<DecodingKey>> {
        if let Some(key) = self.cached(kid).await {
            return key;
        }
        let _guard = self.0.refresh.lock().await;
        if let Some(key) = self.cached(kid).await {
            return key;
        }
        let was_warm = self.0.cache.read().await.updated.is_some();
        let fetched = self.fetch_keys().await;
        let mut c = self.0.cache.write().await;
        c.last_try = Some(Instant::now());
        Self::apply_key_refresh(
            &mut c,
            kid,
            fetched,
            was_warm,
            self.cfg().ttl + self.cfg().stale,
        )
    }

    async fn fetch_keys(&self) -> R<verify::Keys> {
        let d = self.discovery().await?;
        let url = self.back(&d.jwks_uri)?;
        let (status, b) = self.request(self.0.http.get(url)).await?;
        if status != 200 {
            return Err(SsoError::JwksUnavailable);
        }
        verify::keys(&b)
    }

    // Only the single-flight caller holding the write guard can install the
    // newly fetched set or retain a trusted key during a transport outage.
    fn apply_key_refresh(
        c: &mut Cache,
        kid: &str,
        fetched: R<verify::Keys>,
        was_warm: bool,
        stale_limit: Duration,
    ) -> R<Arc<DecodingKey>> {
        match fetched {
            Ok(keys) => Self::install_keys(c, kid, keys, was_warm),
            Err(err) => Self::failed_refresh(c, kid, err, stale_limit),
        }
    }

    fn install_keys(
        c: &mut Cache,
        kid: &str,
        keys: verify::Keys,
        was_warm: bool,
    ) -> R<Arc<DecodingKey>> {
        let hit = keys.get(kid).cloned();
        c.keys = keys;
        c.updated = Some(Instant::now());
        c.failed = None;
        // Permit one immediate refresh after a *successful cold hit*, to handle key rotation.
        if !was_warm && hit.is_some() {
            c.last_try = None
        }
        hit.ok_or(SsoError::InvalidToken)
    }

    fn failed_refresh(
        c: &mut Cache,
        kid: &str,
        err: SsoError,
        stale_limit: Duration,
    ) -> R<Arc<DecodingKey>> {
        c.failed = Some(err);
        if err == SsoError::Network
            && c.updated.is_some_and(|t| t.elapsed() < stale_limit)
            && let Some(k) = c.keys.get(kid)
        {
            return Ok(k.clone());
        }
        if err != SsoError::Network {
            c.keys.clear();
            c.updated = None
        }
        Err(SsoError::JwksUnavailable)
    }

    async fn signed(
        &self,
        t: &SecretString,
        a: &Audience,
        kind: &str,
    ) -> R<(IdentityClaims, Value)> {
        let k = verify::kid(t)?;
        let key = self.key(&k).await?;
        verify::claims(t, &key, &self.cfg().issuer, a, kind)
    }
    /// Verify signature, temporal claims, issuer, exact audience, token use, scope and assurance.
    pub async fn validate_access_token(&self, t: &SecretString, aud: &Audience) -> R<UserClaims> {
        let (identity, v) = self.signed(t, aud, "access_token").await?;
        Ok(UserClaims {
            identity,
            scope: Scope::parse(v["scope"].as_str().ok_or(SsoError::InvalidToken)?)?,
        })
    }
    /// Verify an ID token, authorized party, and if requested the initiating nonce and authentication age.
    pub async fn validate_id_token(
        &self,
        t: &SecretString,
        nonce: Option<&SecretString>,
        max_age: Option<u64>,
    ) -> R<IdTokenClaims> {
        let aud = Audience::exact(self.cfg().client_id.clone())?;
        let (identity, v) = self.signed(t, &aud, "id_token").await?;
        if nonce.is_some_and(|n| {
            !v["nonce"]
                .as_str()
                .is_some_and(|s| verify::same(s, n.expose()))
        }) {
            return Err(SsoError::InvalidToken);
        }
        if let Some(max) = max_age {
            let auth = identity.auth_time.ok_or(SsoError::InvalidToken)?;
            if verify::now()?.saturating_sub(auth) > if max == 0 { 5 } else { max } {
                return Err(SsoError::InvalidToken);
            }
        }
        Ok(IdTokenClaims {
            identity,
            nonce: v["nonce"].as_str().map(|n| n.to_owned().into()),
        })
    }
    /// Verify a signed proof against a caller-owned binding. Does not itself consume or prevent replay.
    /// Use `redeem_step_up` for one-time server-side redemption.
    pub async fn validate_step_up_proof(
        &self,
        t: &SecretString,
        b: &StepUpBinding,
    ) -> R<StepUpProofClaims> {
        let a = Audience::exact(&self.cfg().client_id)?;
        let (id, v) = self
            .signed(t, &a, "external_step_up_proof")
            .await
            .map_err(|e| match e {
                SsoError::InvalidToken => SsoError::StepUpBinding,
                SsoError::TokenExpired => SsoError::StepUpExpired,
                other => other,
            })?;
        verify::proof(id, &v, b)
    }
}
