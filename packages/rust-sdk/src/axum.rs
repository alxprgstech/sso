//! Optional Axum extractor and Tower layer. Role and scope checks are explicit.
use super::{SsoClient, SsoError, UserClaims};
use ::axum::{
    Json,
    extract::FromRequestParts,
    http::{HeaderMap, Request, StatusCode, header, request::Parts},
    response::{IntoResponse, Response},
};
use serde_json::json;
use std::task::{Context, Poll};
use tower_layer::Layer;
use tower_service::Service;

/// Tower layer providing the verified client to downstream extractors.
#[derive(Clone)]
pub struct SsoLayer(SsoClient);
impl SsoLayer {
    /// Install a clone of the shared client; no extra connection pool.
    pub fn new(client: SsoClient) -> Self {
        Self(client)
    }
}
/// Layer-generated service; forwards readiness/backpressure without spawning tasks.
#[derive(Clone)]
pub struct SsoService<S> {
    inner: S,
    client: SsoClient,
}
impl<S> Layer<S> for SsoLayer {
    type Service = SsoService<S>;
    fn layer(&self, inner: S) -> Self::Service {
        SsoService {
            inner,
            client: self.0.clone(),
        }
    }
}
impl<S, B> Service<Request<B>> for SsoService<S>
where
    S: Service<Request<B>>,
{
    type Response = S::Response;
    type Error = S::Error;
    type Future = S::Future;
    fn poll_ready(&mut self, cx: &mut Context<'_>) -> Poll<Result<(), Self::Error>> {
        self.inner.poll_ready(cx)
    }
    fn call(&mut self, mut req: Request<B>) -> Self::Future {
        req.extensions_mut().insert(self.client.clone());
        self.inner.call(req)
    }
}
/// Bearer authentication or authorization rejection with sanitized JSON.
pub struct Rejection(SsoError);
impl IntoResponse for Rejection {
    fn into_response(self) -> Response {
        let (status, challenge) = match self.0 {
            SsoError::InvalidToken | SsoError::TokenExpired => (
                StatusCode::UNAUTHORIZED,
                Some("Bearer error=\"invalid_token\""),
            ),
            SsoError::Authorization => (
                StatusCode::FORBIDDEN,
                Some("Bearer error=\"insufficient_scope\""),
            ),
            SsoError::Configuration => (StatusCode::INTERNAL_SERVER_ERROR, None),
            _ => (StatusCode::SERVICE_UNAVAILABLE, None),
        };
        let mut res = (status, Json(json!({"error":self.0.code()}))).into_response();
        if let Some(v) = challenge {
            res.headers_mut()
                .insert(header::WWW_AUTHENTICATE, v.parse().expect("static header"));
        }
        res
    }
}
/// Verified access token subject. This extractor does not authorize business actions.
pub struct AuthenticatedUser(pub UserClaims);
impl AuthenticatedUser {
    /// Enforce one exact OAuth scope.
    pub fn require_scope(&self, scope: &str) -> Result<(), Rejection> {
        self.0
            .scope
            .contains(scope)
            .then_some(())
            .ok_or(Rejection(SsoError::Authorization))
    }
    /// Enforce one exact issuer role.
    pub fn require_role(&self, role: &str) -> Result<(), Rejection> {
        self.0
            .identity
            .roles
            .iter()
            .any(|r| r == role)
            .then_some(())
            .ok_or(Rejection(SsoError::Authorization))
    }
}
fn valid_bearer_value(token: &str) -> bool {
    !token.is_empty() && token.len() <= 16384 && !token.bytes().any(|c| c.is_ascii_whitespace())
}

// Header syntax and duplicate rejection are independent of JWT validation.
fn bearer_token(headers: &HeaderMap) -> Result<&str, Rejection> {
    let invalid = || Rejection(SsoError::InvalidToken);
    let mut headers = headers.get_all(header::AUTHORIZATION).iter();
    let (scheme, token) = headers
        .next()
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.split_once(' '))
        .ok_or_else(invalid)?;
    if headers.next().is_some() || !scheme.eq_ignore_ascii_case("Bearer") {
        return Err(invalid());
    }
    if !valid_bearer_value(token) {
        return Err(invalid());
    }
    Ok(token)
}

impl<S: Send + Sync> FromRequestParts<S> for AuthenticatedUser {
    type Rejection = Rejection;
    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self, Self::Rejection> {
        let client = parts
            .extensions
            .get::<SsoClient>()
            .ok_or(Rejection(SsoError::Configuration))?;
        let token = bearer_token(&parts.headers)?;
        client
            .validate_access_token(
                &token.to_owned().into(),
                &client.audience().map_err(Rejection)?,
            )
            .await
            .map(Self)
            .map_err(Rejection)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use ::axum::{Router, body::Body, http::Request, routing::get};
    use tower::ServiceExt;
    #[tokio::test]
    async fn extractor_and_layer_reject_missing_bearer() {
        let client =
            SsoClient::new(crate::SsoConfig::new("https://issuer.example.test", "app").unwrap())
                .unwrap();
        let app = Router::new()
            .route("/", get(|_: AuthenticatedUser| async { "ok" }))
            .layer(SsoLayer::new(client));
        let req = Request::builder().uri("/").body(Body::empty()).unwrap();
        let res = app.oneshot(req).await.unwrap();
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
        assert_eq!(
            res.headers()[header::WWW_AUTHENTICATE],
            "Bearer error=\"invalid_token\""
        );
    }
    #[test]
    fn bearer_header_rejects_duplicates_and_non_exact_syntax() {
        for value in [
            "Bearer ",
            "Bearer  token",
            "Bearer one two",
            "Basic token",
            "Bearer",
        ] {
            let mut headers = HeaderMap::new();
            headers.insert(header::AUTHORIZATION, value.parse().unwrap());
            assert!(matches!(
                bearer_token(&headers),
                Err(Rejection(SsoError::InvalidToken))
            ));
        }
        let mut headers = HeaderMap::new();
        headers.insert(header::AUTHORIZATION, "bEaReR token".parse().unwrap());
        assert!(matches!(bearer_token(&headers), Ok("token")));
        headers.append(header::AUTHORIZATION, "Bearer token".parse().unwrap());
        assert!(matches!(
            bearer_token(&headers),
            Err(Rejection(SsoError::InvalidToken))
        ));
    }
    #[test]
    fn distinguishes_permissions_and_outage() {
        let forbidden = Rejection(SsoError::Authorization).into_response();
        assert_eq!(forbidden.status(), StatusCode::FORBIDDEN);
        assert_eq!(
            forbidden.headers()[header::WWW_AUTHENTICATE],
            "Bearer error=\"insufficient_scope\""
        );
        let down = Rejection(SsoError::JwksUnavailable).into_response();
        assert_eq!(down.status(), StatusCode::SERVICE_UNAVAILABLE);
        assert!(!down.headers().contains_key(header::WWW_AUTHENTICATE));
    }
}
