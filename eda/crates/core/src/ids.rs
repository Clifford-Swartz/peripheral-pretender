// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Deterministic identifiers and hashes. An item's UUID is derived from
//! what it is (design, component reference, index), so the same design
//! always writes the same file.

use sha2::{Digest, Sha256};

pub fn sha256_hex(data: &[u8]) -> String {
    let digest = Sha256::digest(data);
    let mut out = String::with_capacity(64);
    for b in digest {
        out.push_str(&format!("{b:02x}"));
    }
    out
}

/// A UUID (version 8, RFC 9562 "custom") from a list of name parts. Each
/// part is length-prefixed so that parts cannot run into each other.
pub fn uuid_from(parts: &[&str]) -> String {
    let mut hasher = Sha256::new();
    for part in parts {
        hasher.update((part.len() as u64).to_le_bytes());
        hasher.update(part.as_bytes());
    }
    let digest = hasher.finalize();
    let mut b = [0u8; 16];
    b.copy_from_slice(&digest[..16]);
    b[6] = (b[6] & 0x0f) | 0x80;
    b[8] = (b[8] & 0x3f) | 0x80;
    let hex: String = b.iter().map(|v| format!("{v:02x}")).collect();
    format!("{}-{}-{}-{}-{}", &hex[0..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..32])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_are_stable_and_distinct() {
        let a = uuid_from(&["design", "x"]);
        assert_eq!(a, uuid_from(&["design", "x"]));
        assert_ne!(a, uuid_from(&["designx", ""]));
        assert_ne!(a, uuid_from(&["desig", "nx"]));
        assert_eq!(a.len(), 36);
        assert_eq!(&a[14..15], "8");
        assert_eq!(sha256_hex(b"abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    }
}
