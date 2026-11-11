// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The KiCad project file (`.kicad_pro`, JSON): where KiCad keeps net
//! classes and the board's design-rule minimums. A board file alone does
//! not carry them, so a design that is to be re-read identically, or
//! checked by `kicad-cli pcb drc` against the same numbers as ours, needs
//! this file next to the `.kicad_pcb`, with the same base name.
//!
//! We write the keys we mean and let KiCad default the rest; we read net
//! classes and their assignments, and leave every other key alone.

use crate::kicad::Issue;
use pp_eda_core::model::{Design, NetClass};
use pp_eda_core::units::{to_mm, Nm};
use serde_json::{json, Map, Value};

/// Board-wide minimums, as KiCad's Board Setup > Constraints has them.
#[derive(Clone, Debug, PartialEq)]
pub struct Constraints {
    pub min_clearance: Nm,
    pub min_track_width: Nm,
    pub min_via_annular_width: Nm,
    pub min_via_diameter: Nm,
    pub min_through_hole_diameter: Nm,
    pub min_hole_to_hole: Nm,
    pub min_hole_clearance: Nm,
    pub min_copper_edge_clearance: Nm,
    pub min_silk_clearance: Nm,
}

impl Default for Constraints {
    fn default() -> Self {
        Constraints {
            min_clearance: 0,
            min_track_width: 0,
            min_via_annular_width: 100_000,
            min_via_diameter: 500_000,
            min_through_hole_diameter: 300_000,
            min_hole_to_hole: 250_000,
            min_hole_clearance: 250_000,
            min_copper_edge_clearance: 500_000,
            min_silk_clearance: 0,
        }
    }
}

fn mm_value(v: Nm) -> Value {
    // Millimetres with at most six decimals are exact in an f64 at board scale.
    json!(to_mm(v))
}

fn class_json(c: &NetClass, priority: i64) -> Value {
    json!({
        "bus_width": 12,
        "clearance": mm_value(c.clearance),
        "diff_pair_gap": 0.25,
        "diff_pair_via_gap": 0.25,
        "diff_pair_width": 0.2,
        "line_style": 0,
        "microvia_diameter": 0.3,
        "microvia_drill": 0.1,
        "name": c.name,
        "pcb_color": "rgba(0, 0, 0, 0.000)",
        "priority": priority,
        "schematic_color": "rgba(0, 0, 0, 0.000)",
        "track_width": mm_value(c.track_width),
        "via_diameter": mm_value(c.via_diameter),
        "via_drill": mm_value(c.via_drill),
        "wire_width": 6
    })
}

/// A net name as a pattern that matches only itself.
fn exact_pattern(name: &str) -> String {
    let mut out = String::new();
    for c in name.chars() {
        if "\\^$.|?*+()[]{}".contains(c) {
            out.push('\\');
        }
        out.push(c);
    }
    out
}

fn unescape_pattern(pattern: &str) -> Option<String> {
    let mut out = String::new();
    let mut chars = pattern.chars();
    while let Some(c) = chars.next() {
        match c {
            '\\' => out.push(chars.next()?),
            c if "^$.|?*+()[]{}".contains(c) => return None,
            c => out.push(c),
        }
    }
    Some(out)
}

/// Write a project file for `design`: its net classes, which net is in
/// which class, and `constraints` as the DRC minimums.
pub fn write_project(design: &Design, constraints: &Constraints, file_name: &str) -> String {
    let mut classes = Vec::new();
    let mut priority = 0;
    for c in &design.board.net_classes {
        if c.name == "Default" {
            classes.push(class_json(c, 2147483647));
        } else {
            classes.push(class_json(c, priority));
            priority += 1;
        }
    }
    let patterns: Vec<Value> = design.nets.iter().filter(|n| !n.class.is_empty()).map(|n| json!({ "netclass": n.class, "pattern": exact_pattern(&n.name) })).collect();
    let project = json!({
        "board": {
            "design_settings": {
                "rules": {
                    "min_clearance": mm_value(constraints.min_clearance),
                    "min_copper_edge_clearance": mm_value(constraints.min_copper_edge_clearance),
                    "min_hole_clearance": mm_value(constraints.min_hole_clearance),
                    "min_hole_to_hole": mm_value(constraints.min_hole_to_hole),
                    "min_silk_clearance": mm_value(constraints.min_silk_clearance),
                    "min_through_hole_diameter": mm_value(constraints.min_through_hole_diameter),
                    "min_track_width": mm_value(constraints.min_track_width),
                    "min_via_annular_width": mm_value(constraints.min_via_annular_width),
                    "min_via_diameter": mm_value(constraints.min_via_diameter)
                }
            }
        },
        "meta": { "filename": file_name, "version": 3 },
        "net_settings": {
            "classes": classes,
            "meta": { "version": 5 },
            "net_colors": null,
            "netclass_assignments": null,
            "netclass_patterns": patterns
        }
    });
    let mut text = serde_json::to_string_pretty(&project).expect("project JSON");
    text.push('\n');
    text
}

fn nm_of(v: Option<&Value>) -> Option<Nm> {
    v.and_then(|v| v.as_f64()).map(|mm| (mm * 1e6).round() as Nm)
}

/// Read net classes and class assignments from a project file into
/// `design`. Patterns that are not a plain net name are reported and
/// left unapplied.
pub fn read_project_into(design: &mut Design, text: &str) -> Result<Vec<Issue>, String> {
    let root: Value = serde_json::from_str(text).map_err(|e| format!("project file: {e}"))?;
    let mut issues = Vec::new();
    let empty = Map::new();
    let settings = root.get("net_settings").and_then(|v| v.as_object()).unwrap_or(&empty);
    let mut classes = Vec::new();
    for c in settings.get("classes").and_then(|v| v.as_array()).map(|v| v.as_slice()).unwrap_or(&[]) {
        let base = NetClass::default();
        classes.push(NetClass {
            name: c.get("name").and_then(|v| v.as_str()).unwrap_or("Default").to_string(),
            clearance: nm_of(c.get("clearance")).unwrap_or(base.clearance),
            track_width: nm_of(c.get("track_width")).unwrap_or(base.track_width),
            via_diameter: nm_of(c.get("via_diameter")).unwrap_or(base.via_diameter),
            via_drill: nm_of(c.get("via_drill")).unwrap_or(base.via_drill),
        });
    }
    if !classes.is_empty() {
        design.board.net_classes = classes;
    }
    let assign = |design: &mut Design, net: &str, class: &str, issues: &mut Vec<Issue>| match design.nets.iter_mut().find(|n| n.name == net) {
        Some(n) => n.class = class.to_string(),
        None => issues.push(Issue { severity: "info".into(), what: format!("net class {class} names net '{net}', which the board does not have") }),
    };
    for p in settings.get("netclass_patterns").and_then(|v| v.as_array()).map(|v| v.as_slice()).unwrap_or(&[]) {
        let (Some(class), Some(pattern)) = (p.get("netclass").and_then(|v| v.as_str()), p.get("pattern").and_then(|v| v.as_str())) else { continue };
        match unescape_pattern(pattern) {
            Some(net) => assign(design, &net, class, &mut issues),
            None => issues.push(Issue { severity: "warning".into(), what: format!("net class pattern '{pattern}' is a wildcard; not applied (class {class})") }),
        }
    }
    if let Some(map) = settings.get("netclass_assignments").and_then(|v| v.as_object()) {
        for (net, class) in map {
            let class = match class {
                Value::String(s) => Some(s.as_str()),
                Value::Array(a) => a.first().and_then(|v| v.as_str()),
                _ => None,
            };
            if let Some(class) = class {
                assign(design, net, class, &mut issues);
            }
        }
    }
    design.normalize();
    Ok(issues)
}

#[cfg(test)]
mod tests {
    use super::*;
    use pp_eda_core::model::Net;

    #[test]
    fn classes_and_assignments_round_trip() {
        let mut d = Design::new("p");
        d.nets.push(Net { name: "VDD".into(), class: "Power".into(), nodes: vec![] });
        d.nets.push(Net { name: "Net-(R1-Pad1)".into(), class: "Power".into(), nodes: vec![] });
        d.nets.push(Net { name: "SIG".into(), class: String::new(), nodes: vec![] });
        d.board.net_classes.push(NetClass { name: "Power".into(), clearance: 200_000, track_width: 400_000, via_diameter: 800_000, via_drill: 400_000 });
        d.normalize();
        let text = write_project(&d, &Constraints::default(), "p.kicad_pro");
        assert!(text.contains("\"pattern\": \"Net-\\\\(R1-Pad1\\\\)\""), "{text}");
        let mut back = d.clone();
        for n in &mut back.nets {
            n.class.clear();
        }
        back.board.net_classes.truncate(1);
        let issues = read_project_into(&mut back, &text).unwrap();
        assert!(issues.is_empty(), "{issues:?}");
        assert_eq!(back, d);
        let wild = text.replace("\"pattern\": \"VDD\"", "\"pattern\": \"VD*\"");
        let mut other = d.clone();
        let issues = read_project_into(&mut other, &wild).unwrap();
        assert!(issues.iter().any(|i| i.what.contains("wildcard")));
    }
}
