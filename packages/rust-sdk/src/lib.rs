#![forbid(unsafe_code)]
#![deny(missing_docs)]
#![doc = include_str!("../README.md")]
//! ALXPRGS SSO relying-party client. Store authorization flows on the server,
//! bind them to a browser session and consume them exactly once.
//! The SDK owns neither browser sessions nor application authorization policy.
mod types;
pub use types::*;
#[cfg(feature = "client")]
mod client;
#[cfg(feature = "client")]
mod verify;
#[cfg(feature = "client")]
pub use client::{
    AuthorizationOptions, AuthorizationRequest, Discovery, SsoClient, SsoConfig, StepUpAction,
    StepUpRequest, UserInfo,
};
#[cfg(feature = "axum")]
pub mod axum;
