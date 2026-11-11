// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Drill files: Excellon in the XNC subset (metric, absolute, explicit
//! decimal point), one file for plated holes and one for non-plated, as
//! fabricators ask for them. Slots are routed with G85. The reader takes
//! back what the writer makes and what KiCad writes.

use crate::frame::Frame;
use pp_eda_core::board_geom::Hole;
use pp_eda_core::geom::Pt;
use std::collections::BTreeMap;
use std::fmt::Write as _;

/// A drilled hole or routed slot in fabrication coordinates (nm).
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Hit {
    pub diameter: i64,
    pub at: Pt,
    /// The other end of a slot's centre line.
    pub to: Option<Pt>,
}

fn decimal(v: i64) -> String {
    let sign = if v < 0 { "-" } else { "" };
    let m = v.unsigned_abs();
    format!("{sign}{}.{:06}", m / 1_000_000, m % 1_000_000)
}

fn xy(p: Pt) -> String {
    format!("X{}Y{}", decimal(p.x), decimal(p.y))
}

/// The holes of one kind (plated or not) as hits in the fab frame.
pub fn hits(holes: &[Hole], plated: bool, frame: &Frame) -> Vec<Hit> {
    holes
        .iter()
        .filter(|h| h.plated == plated)
        .map(|h| {
            let a = frame.to_fab(h.shape.pts[0]);
            let b = frame.to_fab(*h.shape.pts.last().unwrap());
            Hit { diameter: h.diameter, at: a, to: if a == b { None } else { Some(b) } }
        })
        .collect()
}

/// Write a drill file. Tools are numbered by ascending diameter; hits keep
/// their order within a tool.
pub fn write(hits: &[Hit], plated: bool) -> String {
    let mut tools: Vec<i64> = hits.iter().map(|h| h.diameter).collect();
    tools.sort();
    tools.dedup();
    let mut out = String::new();
    let _ = writeln!(out, "M48\n;TYPE={}\nMETRIC", if plated { "PLATED" } else { "NON_PLATED" });
    for (i, d) in tools.iter().enumerate() {
        let _ = writeln!(out, "T{:02}C{}", i + 1, decimal(*d));
    }
    out.push_str("%\nG05\n");
    for (i, d) in tools.iter().enumerate() {
        let _ = writeln!(out, "T{:02}", i + 1);
        for h in hits.iter().filter(|h| h.diameter == *d) {
            match h.to {
                None => {
                    let _ = writeln!(out, "{}", xy(h.at));
                }
                Some(to) => {
                    let _ = writeln!(out, "{}G85{}", xy(h.at), xy(to));
                }
            }
        }
    }
    out.push_str("M30\n");
    out
}

/// Read a drill file: (hits, plated if the file says). Coordinates must
/// carry a decimal point, or the header must give the format KiCad's
/// writer uses (`METRIC` with decimal coordinates).
pub fn parse(text: &str) -> Result<(Vec<Hit>, Option<bool>), String> {
    let mut tools: BTreeMap<u32, i64> = BTreeMap::new();
    let mut plated = None;
    let mut metric = true;
    let mut current: Option<i64> = None;
    let mut out = Vec::new();
    let mut last = Pt::default();
    let number = |text: &str, scale: f64| -> Result<i64, String> {
        if !text.contains('.') {
            return Err(format!("coordinate '{text}' has no decimal point: the zero-suppression format is not read"));
        }
        let v: f64 = text.parse().map_err(|_| format!("number '{text}'"))?;
        Ok((v * scale).round() as i64)
    };
    let point = |text: &str, last: Pt, scale: f64| -> Result<Pt, String> {
        let mut p = last;
        let mut rest = text;
        while !rest.is_empty() {
            let axis = rest.as_bytes()[0];
            let end = rest[1..].find(|c: char| c.is_ascii_alphabetic()).map(|i| i + 1).unwrap_or(rest.len());
            let v = number(&rest[1..end], scale)?;
            match axis {
                b'X' => p.x = v,
                b'Y' => p.y = v,
                other => return Err(format!("axis {} in '{text}'", other as char)),
            }
            rest = &rest[end..];
        }
        Ok(p)
    };
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        let scale = if metric { 1e6 } else { 25.4e6 };
        if let Some(comment) = line.strip_prefix(';') {
            let c = comment.trim();
            if c == "TYPE=PLATED" || c.contains("TF.FileFunction,Plated") {
                plated = Some(true);
            } else if c == "TYPE=NON_PLATED" || c.contains("TF.FileFunction,NonPlated") {
                plated = Some(false);
            }
            continue;
        }
        if line == "M48" || line == "%" || line == "G05" || line == "G90" || line == "M30" || line == "M95" || line.starts_with("FMAT") || line == "G00" || line == "M15" || line == "M16" || line == "M17" || line == "T0" || line == "T00" {
            continue;
        }
        if line.starts_with("METRIC") {
            metric = true;
            continue;
        }
        if line.starts_with("INCH") {
            metric = false;
            continue;
        }
        if let Some(rest) = line.strip_prefix('T') {
            if let Some((n, d)) = rest.split_once('C') {
                let d = d.split(|c: char| c.is_ascii_alphabetic()).next().unwrap_or(d);
                tools.insert(n.parse().map_err(|_| format!("tool '{line}'"))?, number(d, scale)?);
            } else {
                let n: u32 = rest.parse().map_err(|_| format!("tool '{line}'"))?;
                current = Some(*tools.get(&n).ok_or_else(|| format!("tool T{n} is used but not defined"))?);
            }
            continue;
        }
        if line.starts_with('X') || line.starts_with('Y') {
            let diameter = current.ok_or("a hit before any tool is selected")?;
            match line.split_once("G85") {
                Some((a, b)) => {
                    let at = point(a, last, scale)?;
                    let to = point(b, at, scale)?;
                    out.push(Hit { diameter, at, to: Some(to) });
                    last = to;
                }
                None => {
                    let at = point(line, last, scale)?;
                    out.push(Hit { diameter, at, to: None });
                    last = at;
                }
            }
            continue;
        }
        return Err(format!("drill file line '{line}' is not read"));
    }
    Ok((out, plated))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drill_file_round_trips_exactly() {
        let hits = vec![
            Hit { diameter: 1_000_000, at: Pt::new(2_540_000, 5_000_000), to: None },
            Hit { diameter: 300_000, at: Pt::new(19_087_500, 32_000_000), to: None },
            Hit { diameter: 1_000_000, at: Pt::new(5_080_000, 5_000_000), to: None },
            Hit { diameter: 600_000, at: Pt::new(1_000_000, 1_000_000), to: Some(Pt::new(2_000_000, 1_000_000)) },
        ];
        let text = write(&hits, true);
        assert_eq!(text, "M48\n;TYPE=PLATED\nMETRIC\nT01C0.300000\nT02C0.600000\nT03C1.000000\n%\nG05\nT01\nX19.087500Y32.000000\nT02\nX1.000000Y1.000000G85X2.000000Y1.000000\nT03\nX2.540000Y5.000000\nX5.080000Y5.000000\nM30\n");
        let (back, plated) = parse(&text).unwrap();
        assert_eq!(plated, Some(true));
        let mut want = hits.clone();
        want.sort();
        let mut got = back;
        got.sort();
        assert_eq!(got, want);
        assert_eq!(write(&[], false), "M48\n;TYPE=NON_PLATED\nMETRIC\n%\nG05\nM30\n");
        assert!(parse("M48\nMETRIC\nT01C0.3\n%\nT01\nX19087Y32000\nM30\n").is_err());
        assert!(parse("M48\nMETRIC\n%\nT05\nM30\n").is_err());
    }
}
