//! Token format and HMAC verification.

use base64::Engine;
use hmac::{Hmac, Mac};
use sha2::Sha256;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedToken {
    pub key_id: String,
    pub payload: Vec<u8>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum TokenError {
    Malformed,
    BadSignature,
    UnknownKey,
}

/// Token format: `<key_id>.<base64url-payload>.<base64url-signature>`
///
/// The payload is opaque to this service — typically a JSON blob like
/// `{"sub": "user-123", "scopes": ["read"]}`. The shared secret keyed by
/// `key_id` produces the HMAC-SHA256 of (key_id || '.' || payload).
pub fn parse_and_verify(token: &str, secret_for: impl Fn(&str) -> Option<Vec<u8>>) -> Result<ParsedToken, TokenError> {
    let mut parts = token.splitn(3, '.');
    let key_id = parts.next().ok_or(TokenError::Malformed)?;
    let payload_b64 = parts.next().ok_or(TokenError::Malformed)?;
    let sig_b64 = parts.next().ok_or(TokenError::Malformed)?;
    if key_id.is_empty() || payload_b64.is_empty() || sig_b64.is_empty() {
        return Err(TokenError::Malformed);
    }

    let engine = base64::engine::general_purpose::URL_SAFE_NO_PAD;
    let payload = engine.decode(payload_b64).map_err(|_| TokenError::Malformed)?;
    let sig = engine.decode(sig_b64).map_err(|_| TokenError::Malformed)?;

    let secret = secret_for(key_id).ok_or(TokenError::UnknownKey)?;

    let mut mac = Hmac::<Sha256>::new_from_slice(&secret).map_err(|_| TokenError::Malformed)?;
    mac.update(key_id.as_bytes());
    mac.update(b".");
    mac.update(payload_b64.as_bytes());
    mac.verify_slice(&sig).map_err(|_| TokenError::BadSignature)?;

    Ok(ParsedToken { key_id: key_id.to_string(), payload })
}

/// Mint a token. Used by `/admin/keys` and tests.
pub fn mint(key_id: &str, payload: &[u8], secret: &[u8]) -> String {
    let engine = base64::engine::general_purpose::URL_SAFE_NO_PAD;
    let payload_b64 = engine.encode(payload);
    let mut mac = Hmac::<Sha256>::new_from_slice(secret).expect("HMAC key");
    mac.update(key_id.as_bytes());
    mac.update(b".");
    mac.update(payload_b64.as_bytes());
    let sig = engine.encode(mac.finalize().into_bytes());
    format!("{key_id}.{payload_b64}.{sig}")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lookup<'a>(key_id: &str, secret: &'a [u8]) -> impl Fn(&str) -> Option<Vec<u8>> + 'a {
        let key_id = key_id.to_string();
        let secret = secret.to_vec();
        move |k: &str| if k == key_id { Some(secret.clone()) } else { None }
    }

    #[test]
    fn round_trip() {
        let token = mint("k1", b"{\"sub\":\"u1\"}", b"shhh");
        let parsed = parse_and_verify(&token, lookup("k1", b"shhh")).unwrap();
        assert_eq!(parsed.key_id, "k1");
        assert_eq!(parsed.payload, b"{\"sub\":\"u1\"}");
    }

    #[test]
    fn rejects_tampered_payload() {
        let token = mint("k1", b"hello", b"shhh");
        let (head, sig) = token.rsplit_once('.').unwrap();
        let tampered = format!("{}.{}", head.replace("aGVsbG8", "Z29vZGJ5ZQ"), sig);
        assert_eq!(
            parse_and_verify(&tampered, lookup("k1", b"shhh")).unwrap_err(),
            TokenError::BadSignature
        );
    }

    #[test]
    fn rejects_unknown_key() {
        let token = mint("k2", b"x", b"shhh");
        assert_eq!(
            parse_and_verify(&token, lookup("k1", b"shhh")).unwrap_err(),
            TokenError::UnknownKey
        );
    }

    #[test]
    fn rejects_malformed() {
        assert_eq!(parse_and_verify("nope", lookup("k1", b"shhh")).unwrap_err(), TokenError::Malformed);
        assert_eq!(parse_and_verify("a.b", lookup("k1", b"shhh")).unwrap_err(), TokenError::Malformed);
    }
}
