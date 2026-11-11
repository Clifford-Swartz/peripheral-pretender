// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! A small stroke font for reference designators on the legend layer: the
//! fourteen-segment letters and digits the Python exporter already drew
//! (tools/pp_web/pcb_export.py), so both paths print the same shapes. It is
//! not KiCad's font: a board opened in KiCad shows KiCad's own lettering at
//! the same place and size.

use crate::geom::{rotate, V};
use crate::units::Mdeg;

const SEGMENTS: [(u8, (f64, f64), (f64, f64)); 13] = [
    (b'a', (0.0, 1.0), (0.6, 1.0)),
    (b'b', (0.6, 1.0), (0.6, 0.5)),
    (b'c', (0.6, 0.5), (0.6, 0.0)),
    (b'd', (0.0, 0.0), (0.6, 0.0)),
    (b'e', (0.0, 0.5), (0.0, 0.0)),
    (b'f', (0.0, 1.0), (0.0, 0.5)),
    (b'g', (0.0, 0.5), (0.6, 0.5)),
    (b'h', (0.0, 1.0), (0.3, 0.5)),
    (b'i', (0.6, 1.0), (0.3, 0.5)),
    (b'j', (0.3, 0.5), (0.0, 0.0)),
    (b'k', (0.3, 0.5), (0.6, 0.0)),
    (b'l', (0.3, 1.0), (0.3, 0.5)),
    (b'm', (0.3, 0.5), (0.3, 0.0)),
];

fn glyph(c: char) -> &'static str {
    match c.to_ascii_uppercase() {
        '0' => "abcdef",
        '1' => "bc",
        '2' => "abged",
        '3' => "abgcd",
        '4' => "fgbc",
        '5' => "afgcd",
        '6' => "afgecd",
        '7' => "abc",
        '8' => "abcdefg",
        '9' => "abfgcd",
        'A' => "abcefg",
        'B' => "abcdefg",
        'C' => "afed",
        'D' => "abcdelm",
        'E' => "afged",
        'F' => "afge",
        'G' => "afedcg",
        'H' => "fbgec",
        'I' => "adlm",
        'J' => "bcde",
        'K' => "feik",
        'L' => "fed",
        'M' => "febchi",
        'N' => "febchk",
        'O' => "abcdef",
        'P' => "abfge",
        'Q' => "abcdefk",
        'R' => "abfgek",
        'S' => "afgcd",
        'T' => "alm",
        'U' => "fbcde",
        'V' => "feij",
        'W' => "febcjk",
        'X' => "hijk",
        'Y' => "him",
        'Z' => "aijd",
        '-' => "g",
        '_' => "d",
        '.' => "m",
        '+' => "glm",
        '/' => "ij",
        ' ' => "",
        _ => "abcdef",
    }
}

/// Width of `text` in units of the font width.
fn width_units(count: usize) -> f64 {
    (count as f64 * 0.9 - 0.3).max(0.0)
}

/// The strokes of `text` centred on `at`, turned by the KiCad angle
/// `angle`, in a font `size.0` wide and `size.1` high (nanometres).
pub fn text_strokes(text: &str, at: V, angle: Mdeg, size: (f64, f64)) -> Vec<(V, V)> {
    let count = text.chars().count();
    let total = width_units(count) * size.0;
    let mut out = Vec::new();
    for (index, c) in text.chars().enumerate() {
        let x0 = -total / 2.0 + index as f64 * 0.9 * size.0;
        for s in glyph(c).bytes() {
            let (_, a, b) = SEGMENTS.iter().find(|(name, _, _)| *name == s).expect("glyph table uses known segments");
            let p = V::new(x0 + a.0 * size.0, size.1 / 2.0 - a.1 * size.1);
            let q = V::new(x0 + b.0 * size.0, size.1 / 2.0 - b.1 * size.1);
            out.push((rotate(p, angle).add(at), rotate(q, angle).add(at)));
        }
    }
    out
}

/// KiCad keeps text readable: an angle that would print upside down is
/// turned by half a turn.
pub fn upright(angle: i64) -> Mdeg {
    let a = angle.rem_euclid(360_000);
    (if a > 90_000 && a <= 270_000 { a - 180_000 } else { a }).rem_euclid(360_000) as Mdeg
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_is_centred_and_rotates() {
        let strokes = text_strokes("R1", V::new(0.0, 0.0), 0, (1000.0, 1000.0));
        assert!(!strokes.is_empty());
        let xs: Vec<f64> = strokes.iter().flat_map(|(a, b)| [a.x, b.x]).collect();
        let (lo, hi) = (xs.iter().cloned().fold(f64::INFINITY, f64::min), xs.iter().cloned().fold(f64::NEG_INFINITY, f64::max));
        assert!((lo + hi).abs() < 1e-9, "centred: {lo} {hi}");
        assert!((hi - lo - 1500.0).abs() < 1e-9);
        let turned = text_strokes("R1", V::new(0.0, 0.0), 90_000, (1000.0, 1000.0));
        let ys: Vec<f64> = turned.iter().flat_map(|(a, b)| [a.y, b.y]).collect();
        let span = ys.iter().cloned().fold(f64::NEG_INFINITY, f64::max) - ys.iter().cloned().fold(f64::INFINITY, f64::min);
        assert!((span - 1500.0).abs() < 1e-9);
        assert_eq!(upright(180_000), 0);
        assert_eq!(upright(90_000), 90_000);
        assert_eq!(upright(270_000), 90_000);
        assert_eq!(upright(-90_000), 90_000);
    }
}
