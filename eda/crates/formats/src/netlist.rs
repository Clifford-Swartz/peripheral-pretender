// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! A board described as data: parts with their footprint names, pin nets
//! and positions, in millimetres. The input of the pipeline from netlist
//! to fabrication files, small enough to write by hand or from a
//! support-circuit record. Footprints are looked up in a library at read
//! time; nothing about a footprint is in this file but its name.
//!
//! ```json
//! { "schema": 1, "name": "...", "outline": [[0,0],[40,0],[40,30],[0,30]],
//!   "net_classes": [{"name":"Power","clearance":0.2,"track_width":0.3,"via_diameter":0.6,"via_drill":0.3,"nets":["VDD","GND"]}],
//!   "parts": [{"ref":"C1","value":"100nF","kind":"capacitor","footprint":"Capacitor_SMD:C_0805_2012Metric",
//!              "at":[10,5],"rotation":90,"source":"DS... 46.3",
//!              "pins":[{"number":"1","net":"VDD","type":"passive"},{"number":"2","net":"GND"}]}] }
//! ```

use crate::kicad::Issue;
use crate::library::Library;
use pp_eda_core::geom::Pt;
use pp_eda_core::model::*;
use pp_eda_core::units::{norm_deg, Nm};
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FilePin {
    number: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    net: Option<String>,
    #[serde(default, rename = "type")]
    etype: Option<String>,
    #[serde(default)]
    no_connect: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FilePart {
    #[serde(rename = "ref")]
    reference: String,
    #[serde(default)]
    value: String,
    #[serde(default)]
    kind: String,
    footprint: String,
    #[serde(default)]
    description: String,
    #[serde(default)]
    manufacturer: String,
    #[serde(default)]
    mpn: String,
    #[serde(default)]
    fab_parts: BTreeMap<String, String>,
    #[serde(default)]
    source: String,
    #[serde(default)]
    dnp: bool,
    at: (f64, f64),
    #[serde(default)]
    rotation: f64,
    /// Where the reference text goes, relative to the part, if the
    /// footprint's own place for it does not suit: [x, y] or [x, y, angle].
    #[serde(default)]
    reference_at: Option<Vec<f64>>,
    pins: Vec<FilePin>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FileClass {
    name: String,
    clearance: f64,
    track_width: f64,
    via_diameter: f64,
    via_drill: f64,
    #[serde(default)]
    nets: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    schema: u32,
    name: String,
    #[serde(default)]
    id: String,
    #[serde(default)]
    notes: Vec<String>,
    outline: Vec<(f64, f64)>,
    #[serde(default)]
    thickness: Option<f64>,
    #[serde(default)]
    net_classes: Vec<FileClass>,
    parts: Vec<FilePart>,
}

fn nm(mm: f64) -> Nm {
    (mm * 1e6).round() as Nm
}

pub fn read_netlist(json: &str, library: &Library) -> Result<(Design, Vec<Issue>), String> {
    let file: File = serde_json::from_str(json).map_err(|e| format!("board description: {e}"))?;
    if file.schema != 1 {
        return Err(format!("board description schema {} is not supported", file.schema));
    }
    let _ = &file.notes;
    let mut issues = Vec::new();
    let mut design = Design::new(&file.name);
    if !file.id.is_empty() {
        design.id = file.id.clone();
    }
    design.board.outline = file.outline.iter().map(|p| Pt::new(nm(p.0), nm(p.1))).collect();
    if let Some(t) = file.thickness {
        design.board.thickness = nm(t);
    }
    let mut nets: BTreeMap<String, Vec<Node>> = BTreeMap::new();
    for part in &file.parts {
        if design.components.iter().any(|c| c.reference == part.reference) {
            return Err(format!("two parts are called {}", part.reference));
        }
        let mut footprint = library.get(&part.footprint).cloned().ok_or_else(|| format!("{}: footprint '{}' is not in the library", part.reference, part.footprint))?;
        if let Some(at) = &part.reference_at {
            if at.len() < 2 {
                return Err(format!("{}: reference_at needs x and y", part.reference));
            }
            if let Some(p) = footprint.properties.iter_mut().find(|p| p.key == "Reference") {
                p.at = Pt::new(nm(at[0]), nm(at[1]));
                p.rotation = norm_deg((at.get(2).copied().unwrap_or(0.0) * 1000.0).round() as i64);
            }
        }
        let mut pins = Vec::new();
        for pin in &part.pins {
            if !footprint.pads.iter().any(|p| p.number == pin.number) {
                return Err(format!("{}: pin {} has no pad on {}", part.reference, pin.number, part.footprint));
            }
            let etype = match &pin.etype {
                None => PinType::Passive,
                Some(t) => PinType::parse(t).ok_or_else(|| format!("{}.{}: pin type '{t}'", part.reference, pin.number))?,
            };
            pins.push(Pin { number: pin.number.clone(), name: pin.name.clone(), etype, no_connect: pin.no_connect });
            if let Some(net) = &pin.net {
                nets.entry(net.clone()).or_default().push(Node { reference: part.reference.clone(), pin: pin.number.clone() });
            }
        }
        let mut seen: Vec<&str> = Vec::new();
        for pad in footprint.pads.iter().filter(|p| !p.number.is_empty()) {
            if !seen.contains(&pad.number.as_str()) {
                seen.push(&pad.number);
                if !pins.iter().any(|p| p.number == pad.number) {
                    issues.push(Issue { severity: "warning".into(), what: format!("{}: pad {} of {} has no pin in the description", part.reference, pad.number, part.footprint) });
                }
            }
        }
        design.components.push(Component {
            reference: part.reference.clone(),
            value: part.value.clone(),
            kind: part.kind.clone(),
            description: part.description.clone(),
            manufacturer: part.manufacturer.clone(),
            mpn: part.mpn.clone(),
            fab_parts: part.fab_parts.clone(),
            source: part.source.clone(),
            dnp: part.dnp,
            pins,
            footprint: Some(footprint),
            placement: Some(Placement { at: Pt::new(nm(part.at.0), nm(part.at.1)), rotation: norm_deg((part.rotation * 1000.0).round() as i64), side: Side::Front }),
            ..Default::default()
        });
    }
    let mut class_of: BTreeMap<String, String> = BTreeMap::new();
    for c in &file.net_classes {
        let class = NetClass { name: c.name.clone(), clearance: nm(c.clearance), track_width: nm(c.track_width), via_diameter: nm(c.via_diameter), via_drill: nm(c.via_drill) };
        match design.board.net_classes.iter_mut().find(|k| k.name == c.name) {
            Some(k) => *k = class,
            None => design.board.net_classes.push(class),
        }
        for n in &c.nets {
            if !nets.contains_key(n) {
                return Err(format!("net class {} names net '{n}', which no pin is on", c.name));
            }
            class_of.insert(n.clone(), c.name.clone());
        }
    }
    for (name, nodes) in nets {
        let class = class_of.get(&name).cloned().unwrap_or_default();
        design.nets.push(Net { name, class, nodes });
    }
    design.normalize();
    Ok((design, issues))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_description_becomes_a_placed_design() {
        let mut lib = Library::default();
        lib.add("Lib", "R", "(footprint \"R\" (version 20260206) (layer \"F.Cu\") (property \"Reference\" \"REF**\" (at 0 -1.5 0) (layer \"F.SilkS\")) (pad \"1\" smd rect (at -1 0) (size 1 1) (layers \"F.Cu\")) (pad \"2\" smd rect (at 1 0) (size 1 1) (layers \"F.Cu\")))").unwrap();
        let json = r#"{"schema":1,"name":"t","outline":[[0,0],[10,0],[10,10],[0,10]],
          "net_classes":[{"name":"Power","clearance":0.2,"track_width":0.3,"via_diameter":0.6,"via_drill":0.3,"nets":["VDD"]}],
          "parts":[{"ref":"R1","value":"1k","kind":"resistor","footprint":"Lib:R","at":[2.5,5],"rotation":90,"reference_at":[2,0,90],
                    "pins":[{"number":"1","net":"VDD","type":"power_in"},{"number":"2","no_connect":true}]}]}"#;
        let (d, issues) = read_netlist(json, &lib).unwrap();
        assert!(issues.is_empty());
        let r1 = d.component("R1").unwrap();
        assert_eq!(r1.placement.unwrap(), Placement { at: Pt::new(2_500_000, 5_000_000), rotation: 90_000, side: Side::Front });
        assert_eq!(r1.pins[0].etype, PinType::PowerIn);
        assert!(r1.pins[1].no_connect);
        assert_eq!(r1.footprint.as_ref().unwrap().properties[0].at, Pt::new(2_000_000, 0));
        assert_eq!(d.net_class("VDD").track_width, 300_000);
        assert_eq!(d.nets[0].class, "Power");
        for (bad, why) in [
            (json.replace("Lib:R", "Lib:Nope"), "not in the library"),
            (json.replace("\"number\":\"2\"", "\"number\":\"7\""), "has no pad"),
            (json.replace("\"nets\":[\"VDD\"]", "\"nets\":[\"VEE\"]"), "no pin is on"),
            (json.replace("\"kind\"", "\"knid\""), "unknown field"),
        ] {
            let e = read_netlist(&bad, &lib).unwrap_err();
            assert!(e.contains(why), "{e}");
        }
    }
}
