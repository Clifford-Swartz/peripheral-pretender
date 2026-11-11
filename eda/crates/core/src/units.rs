// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Units. Lengths are integer nanometres (`Nm`), as KiCad's board database
//! uses; angles are integer millidegrees (`Mdeg`). Text goes in and out as
//! exact decimals: no length ever passes through a float on its way to or
//! from a file.

/// A length in nanometres.
pub type Nm = i64;
/// An angle in thousandths of a degree.
pub type Mdeg = i32;

pub const NM_PER_MM: Nm = 1_000_000;

/// Millimetres (as a float literal in code or a computed value) to nanometres.
pub fn mm(v: f64) -> Nm {
    (v * NM_PER_MM as f64).round() as Nm
}

pub fn to_mm(v: Nm) -> f64 {
    v as f64 / NM_PER_MM as f64
}

/// Parse a decimal number scaled by 10^`digits` into an integer, rounding
/// half away from zero past `digits` places. Accepts `-1.5`, `.5`, `2.`, `+3`
/// and an exponent (`1e-3`), which KiCad does not write but JSON may.
pub fn parse_decimal(text: &str, digits: u32) -> Option<i64> {
    let s = text.trim();
    if s.is_empty() {
        return None;
    }
    if s.contains(['e', 'E']) {
        let v: f64 = s.parse().ok()?;
        if !v.is_finite() {
            return None;
        }
        return Some((v * 10f64.powi(digits as i32)).round() as i64);
    }
    let (negative, body) = match s.as_bytes()[0] {
        b'-' => (true, &s[1..]),
        b'+' => (false, &s[1..]),
        _ => (false, s),
    };
    let (whole, frac) = match body.split_once('.') {
        Some((w, f)) => (w, f),
        None => (body, ""),
    };
    if whole.is_empty() && frac.is_empty() {
        return None;
    }
    if !whole.bytes().all(|b| b.is_ascii_digit()) || !frac.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let mut value: i64 = 0;
    for b in whole.bytes() {
        value = value.checked_mul(10)?.checked_add((b - b'0') as i64)?;
    }
    let mut round_up = false;
    for i in 0..digits as usize {
        let d = frac.as_bytes().get(i).map(|b| (b - b'0') as i64).unwrap_or(0);
        value = value.checked_mul(10)?.checked_add(d)?;
    }
    if let Some(b) = frac.as_bytes().get(digits as usize) {
        round_up = *b >= b'5';
    }
    if round_up {
        value += 1;
    }
    Some(if negative { -value } else { value })
}

/// Format an integer scaled by 10^`digits` as the shortest exact decimal.
pub fn format_decimal(value: i64, digits: u32) -> String {
    let scale = 10i64.pow(digits);
    let negative = value < 0;
    let magnitude = value.unsigned_abs();
    let whole = magnitude / scale as u64;
    let frac = magnitude % scale as u64;
    let mut out = String::new();
    if negative {
        out.push('-');
    }
    out.push_str(&whole.to_string());
    if frac != 0 {
        let mut f = format!("{:0width$}", frac, width = digits as usize);
        while f.ends_with('0') {
            f.pop();
        }
        out.push('.');
        out.push_str(&f);
    }
    out
}

/// Millimetre text (`"1.27"`) to nanometres, exactly.
pub fn parse_mm(text: &str) -> Option<Nm> {
    parse_decimal(text, 6)
}

/// Nanometres to the shortest millimetre text (`1270000` -> `"1.27"`).
pub fn fmt_mm(value: Nm) -> String {
    format_decimal(value, 6)
}

pub fn parse_deg(text: &str) -> Option<Mdeg> {
    parse_decimal(text, 3).and_then(|v| i32::try_from(v).ok())
}

pub fn fmt_deg(value: Mdeg) -> String {
    format_decimal(value as i64, 3)
}

/// Bring an angle into [0, 360000).
pub fn norm_deg(value: i64) -> Mdeg {
    value.rem_euclid(360_000) as Mdeg
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decimals_are_exact_both_ways() {
        assert_eq!(parse_mm("1.27"), Some(1_270_000));
        assert_eq!(parse_mm("-0.000001"), Some(-1));
        assert_eq!(parse_mm(".5"), Some(500_000));
        assert_eq!(parse_mm("2."), Some(2_000_000));
        assert_eq!(parse_mm("0.0000005"), Some(1));
        assert_eq!(parse_mm("0.0000004"), Some(0));
        assert_eq!(parse_mm("1e-3"), Some(1_000));
        assert_eq!(parse_mm("abc"), None);
        assert_eq!(parse_mm(""), None);
        assert_eq!(parse_mm("1.2.3"), None);
        assert_eq!(fmt_mm(1_270_000), "1.27");
        assert_eq!(fmt_mm(-1), "-0.000001");
        assert_eq!(fmt_mm(0), "0");
        assert_eq!(fmt_mm(25_000_000), "25");
        assert_eq!(fmt_deg(90_000), "90");
        assert_eq!(fmt_deg(-12_500), "-12.5");
        assert_eq!(norm_deg(-90_000), 270_000);
    }

    #[test]
    fn every_nanometre_survives_text() {
        // A cheap property test: a deterministic walk over 200k values.
        let mut x: u64 = 0x9E3779B97F4A7C15;
        for _ in 0..200_000 {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            let v = (x % 2_000_000_000_000) as i64 - 1_000_000_000_000;
            assert_eq!(parse_mm(&fmt_mm(v)), Some(v));
        }
    }
}
