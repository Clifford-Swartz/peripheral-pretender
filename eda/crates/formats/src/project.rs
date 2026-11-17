// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Read the workspace's project graph (the JSON `tools/pp_web/project.py`
//! produces, schema version 1) into a design.
//!
//! The graph stays the owner of connectivity; this is a one-way view of it
//! for checks and export. Millimetre floats become nanometres here and
//! nowhere else. The web view's rotation is clockwise as drawn; KiCad's,
//! and the model's, is counter-clockwise, so the sign turns here.
//!
//! Which pad a logical pin lands on comes from the document's
//! `pcb_pin_maps` (component id -> pad number -> pin id) when the server
//! put it there, else from the rule `tools/pp_web/pcb.py` uses today.

use crate::kicad::Issue;
use crate::library::Library;
use pp_eda_core::board_geom::pad_position;
use pp_eda_core::geom::Pt;
use pp_eda_core::model::*;
use pp_eda_core::units::Nm;
use serde::Serialize;
use serde_json::Value;
use std::collections::BTreeMap;

/// How items of the design map back to the graph's identifiers.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct ProjectMap {
    /// reference -> component id
    pub components: BTreeMap<String, String>,
    /// `REF.pad` -> pin id
    pub pads: BTreeMap<String, String>,
    /// net name -> net id
    pub nets: BTreeMap<String, String>,
    /// route id of each track, by track index
    pub tracks: Vec<String>,
    /// route id of each via, by via index
    pub vias: Vec<String>,
}

#[derive(Clone, Debug)]
pub struct ProjectRead {
    pub design: Design,
    pub map: ProjectMap,
    pub issues: Vec<Issue>,
}

fn num(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64().filter(|f| f.is_finite()),
        _ => None,
    }
}

fn nm(v: &Value) -> Option<Nm> {
    num(v).map(|mm| (mm * 1e6).round() as Nm)
}

fn point(v: &Value) -> Option<Pt> {
    let a = v.as_array()?;
    if a.len() != 2 {
        return None;
    }
    Some(Pt::new(nm(&a[0])?, nm(&a[1])?))
}

fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v.get(key).and_then(|s| s.as_str()).unwrap_or("")
}

/// pad number -> pin id, by the rule in `tools/pp_web/pcb.py:pin_map`.
fn builtin_pin_map(component: &Value) -> BTreeMap<String, String> {
    let mut out = BTreeMap::new();
    let pins = component.get("pins").and_then(|p| p.as_array()).cloned().unwrap_or_default();
    if text(component, "kind") == "mcu" {
        for p in &pins {
            out.insert(text(p, "number").to_string(), text(p, "id").to_string());
        }
        return out;
    }
    let led = text(component, "model").starts_with("led:");
    for p in &pins {
        let pad = match (text(p, "number"), led) {
            ("a", true) => "2",
            ("k", true) => "1",
            ("a", false) => "1",
            ("b", false) => "2",
            _ => continue,
        };
        out.insert(pad.to_string(), text(p, "id").to_string());
    }
    out
}

pub fn read_project(json: &str, library: &Library) -> Result<ProjectRead, String> {
    let doc: Value = serde_json::from_str(json).map_err(|e| format!("project JSON: {e}"))?;
    let version = doc.get("schema_version").and_then(|v| v.as_i64()).unwrap_or(1);
    if version != 1 {
        return Err(format!("project schema version {version} is not supported (this build reads 1)"));
    }
    let mut issues: Vec<Issue> = Vec::new();
    let mut warn = |what: String| issues.push(Issue { severity: "warning".into(), what });
    let mut design = Design { schema: SCHEMA, id: text(&doc, "id").to_string(), name: text(&doc, "name").to_string(), ..Design::default() };
    let mut map = ProjectMap::default();
    let pcb = doc.get("views").and_then(|v| v.get("pcb")).cloned().unwrap_or(Value::Null);
    let assignments = pcb.get("assignments").and_then(|v| v.as_object()).cloned().unwrap_or_default();
    let placements = pcb.get("placements").and_then(|v| v.as_object()).cloned().unwrap_or_default();
    let rotations = pcb.get("rotations").and_then(|v| v.as_object()).cloned().unwrap_or_default();
    let pin_maps = doc.get("pcb_pin_maps").and_then(|v| v.as_object()).cloned();

    // pin id -> (reference, pin number in the design)
    let mut pin_node: BTreeMap<String, (String, String)> = BTreeMap::new();
    // pin id -> pad centre on the board
    let mut pin_at: BTreeMap<String, Pt> = BTreeMap::new();

    for c in doc.get("components").and_then(|v| v.as_array()).map(|v| v.as_slice()).unwrap_or(&[]) {
        let id = text(c, "id");
        let mut reference = text(c, "ref").to_string();
        if reference.is_empty() || map.components.contains_key(&reference) {
            let renamed = format!("{}?{}", reference, design.components.len() + 1);
            warn(format!("component reference '{reference}' is empty or repeated; read as {renamed}"));
            reference = renamed;
        }
        map.components.insert(reference.clone(), id.to_string());
        let model = text(c, "model");
        let kind = if text(c, "kind") == "mcu" { "mcu".to_string() } else { model.split(':').next().unwrap_or("").to_string() };
        let mut component = Component { reference: reference.clone(), id: id.to_string(), value: text(c, "name").to_string(), kind, ..Default::default() };
        // Display names may include package labels. Preserve the exact MCU
        // identity independently through KiCad's standard MPN property.
        if component.kind == "mcu" {
            component.mpn = c.get("properties").map(|p| text(p, "device")).unwrap_or("").to_string();
        }
        let pins = c.get("pins").and_then(|p| p.as_array()).cloned().unwrap_or_default();
        let assigned = assignments.get(id).and_then(|v| v.as_str());
        let footprint = assigned.and_then(|name| {
            let found = library.get(name).cloned();
            if found.is_none() {
                warn(format!("{reference}: footprint '{name}' is not in the library"));
            }
            found
        });
        let at = placements.get(id).and_then(point);
        match (footprint, at) {
            (Some(fp), Some(at)) => {
                let pad_to_pin: BTreeMap<String, String> = match pin_maps.as_ref().and_then(|m| m.get(id)).and_then(|m| m.as_object()) {
                    Some(m) => m.iter().filter_map(|(pad, pin)| pin.as_str().map(|p| (pad.clone(), p.to_string()))).collect(),
                    None => builtin_pin_map(c),
                };
                let clockwise = rotations.get(id).and_then(num).unwrap_or(0.0);
                let rotation = pp_eda_core::units::norm_deg(-(clockwise * 1000.0).round() as i64);
                let placement = Placement { at, rotation, side: Side::Front };
                for pad in &fp.pads {
                    let Some(pin_id) = pad_to_pin.get(&pad.number) else { continue };
                    let name = pins.iter().find(|p| text(p, "id") == pin_id).map(|p| text(p, "name").to_string()).unwrap_or_default();
                    if !component.pins.iter().any(|p| p.number == pad.number) {
                        component.pins.push(Pin { number: pad.number.clone(), name, ..Default::default() });
                    }
                    pin_node.insert(pin_id.clone(), (reference.clone(), pad.number.clone()));
                    pin_at.entry(pin_id.clone()).or_insert_with(|| pad_position(pad, &placement).pt());
                    map.pads.insert(format!("{reference}.{}", pad.number), pin_id.clone());
                }
                component.footprint = Some(fp);
                component.placement = Some(placement);
            }
            _ => {
                for p in &pins {
                    let number = text(p, "number").to_string();
                    component.pins.push(Pin { number: number.clone(), name: text(p, "name").to_string(), ..Default::default() });
                    pin_node.insert(text(p, "id").to_string(), (reference.clone(), number));
                }
            }
        }
        design.components.push(component);
    }

    let mut net_names: BTreeMap<String, String> = BTreeMap::new();
    for n in doc.get("nets").and_then(|v| v.as_array()).map(|v| v.as_slice()).unwrap_or(&[]) {
        let id = text(n, "id").to_string();
        let mut name = text(n, "name").to_string();
        if name.is_empty() {
            name = id.clone();
        }
        if map.nets.contains_key(&name) {
            let renamed = format!("{name}#{}", design.nets.len() + 1);
            warn(format!("two nets are called '{name}'; the second is read as '{renamed}'"));
            name = renamed;
        }
        map.nets.insert(name.clone(), id.clone());
        net_names.insert(id, name.clone());
        let mut net = Net { name, ..Default::default() };
        for pin in n.get("pins").and_then(|v| v.as_array()).map(|v| v.as_slice()).unwrap_or(&[]) {
            if let Some((reference, number)) = pin.as_str().and_then(|p| pin_node.get(p)) {
                net.nodes.push(Node { reference: reference.clone(), pin: number.clone() });
            }
        }
        design.nets.push(net);
    }

    let outline: Vec<Pt> = pcb.get("outline").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(point).collect()).unwrap_or_default();
    if outline.len() >= 3 {
        design.board.outline = outline;
    }

    let mut seen_vias: Vec<(Pt, Nm, Nm)> = Vec::new();
    for r in pcb.get("routes").and_then(|v| v.as_array()).map(|v| v.as_slice()).unwrap_or(&[]) {
        let id = text(r, "id").to_string();
        let net = net_names.get(text(r, "net")).cloned().unwrap_or_else(|| format!("~route:{}", text(r, "net")));
        let mut points: Vec<Pt> = r.get("points").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(point).collect()).unwrap_or_default();
        let layers: Vec<String> = r.get("layers").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|l| l.as_str()).map(str::to_string).collect()).unwrap_or_default();
        if points.len() < 2 || layers.len() != points.len() - 1 {
            warn(format!("route {id} has no usable geometry; skipped"));
            continue;
        }
        // A route is anchored on its two pads wherever they now are.
        if let Some(p) = pin_at.get(text(r, "a")) {
            points[0] = *p;
        }
        if let Some(p) = pin_at.get(text(r, "b")) {
            let last = points.len() - 1;
            points[last] = *p;
        }
        let width = r.get("width").and_then(nm).unwrap_or(250_000);
        let via_diameter = r.get("via_diameter").and_then(nm).unwrap_or(600_000);
        let via_drill = r.get("via_drill").and_then(nm).unwrap_or(300_000);
        for i in 0..points.len() - 1 {
            if points[i] != points[i + 1] {
                design.board.tracks.push(Track { start: points[i], end: points[i + 1], width, layer: layers[i].clone(), net: net.clone(), ..Default::default() });
                map.tracks.push(id.clone());
            }
            if i > 0 && layers[i - 1] != layers[i] {
                let key = (points[i], via_diameter, via_drill);
                if !seen_vias.contains(&key) {
                    seen_vias.push(key);
                    design.board.vias.push(Via { at: points[i], diameter: via_diameter, drill: via_drill, layers: vec![F_CU.into(), B_CU.into()], net: net.clone(), ..Default::default() });
                    map.vias.push(id.clone());
                }
            }
        }
    }
    // Track and via order is the graph's route order: the map's indices
    // depend on it, and `normalize` leaves it alone.
    design.normalize();
    Ok(ProjectRead { design, map, issues })
}

#[cfg(test)]
mod tests {
    use super::*;

    const R0805: &str = r#"(footprint "R_0805_2012Metric" (version 20241229) (generator "g") (layer "F.Cu")
  (property "Reference" "REF**" (at 0 -1.65 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
  (pad "1" smd roundrect (at -0.9125 0) (size 1.025 1.4) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.243902))
  (pad "2" smd roundrect (at 0.9125 0) (size 1.025 1.4) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.243902)))"#;

    fn doc() -> String {
        r#"{"schema_version":1,"id":"7b0c1f0e-0000-4000-8000-000000000001","name":"Electronics workspace",
        "components":[
          {"id":"c1","source":"part:R1","model":"resistor:","kind":"part","ref":"R1","name":"Resistor","pins":[{"id":"p1a","number":"a","name":"a"},{"id":"p1b","number":"b","name":"b"}]},
          {"id":"c2","source":"part:R2","model":"resistor:","kind":"part","ref":"R2","name":"Resistor","pins":[{"id":"p2a","number":"a","name":"a"},{"id":"p2b","number":"b","name":"b"}]},
          {"id":"c3","source":"part:D1","model":"led:","kind":"part","ref":"D1","name":"LED","pins":[{"id":"p3a","number":"a","name":"a"},{"id":"p3k","number":"k","name":"k"}]}],
        "nets":[{"id":"n1","name":"N$1","pins":["p1a","p2a","p3a"],"rails":[]}],
        "views":{"pcb":{"placements":{"c1":[10,15],"c2":[30,15]},"assignments":{"c1":"R_0805_2012Metric","c2":"R_0805_2012Metric"},"rotations":{"c1":0,"c2":90},
          "outline":[[0,0],[50,0],[50,40],[0,40]],
          "routes":[{"id":"r1","a":"p1a","b":"p2a","net":"n1","points":[[0,0],[9.0875,10],[30,10],[0,0]],"layers":["F.Cu","B.Cu","F.Cu"],"width":0.25,"via_diameter":0.6,"via_drill":0.3}]}}}"#
            .to_string()
    }

    #[test]
    fn graph_becomes_a_design() {
        let mut lib = Library::default();
        lib.add("", "R_0805_2012Metric", R0805).unwrap();
        let read = read_project(&doc(), &lib).unwrap();
        let d = &read.design;
        assert_eq!(d.components.len(), 3);
        let r2 = d.component("R2").unwrap();
        // 90 degrees clockwise in the view is 270 in KiCad's sense.
        assert_eq!(r2.placement.unwrap().rotation, 270_000);
        assert_eq!(d.nets[0].nodes.len(), 3);
        assert_eq!(d.nets[0].nodes[0], Node { reference: "D1".into(), pin: "a".into() }, "an unplaced part keeps its logical pin");
        assert_eq!(d.nets[0].nodes[1], Node { reference: "R1".into(), pin: "1".into() });
        assert_eq!(d.board.tracks.len(), 3);
        assert_eq!(d.board.vias.len(), 2);
        // Ends are re-anchored on the pads: R1.1 at (10 - 0.9125, 15).
        assert_eq!(d.board.tracks[0].start, Pt::new(9_087_500, 15_000_000));
        // R2 pad 1 at local (-0.9125, 0), turned clockwise by 90: (30, 15 - 0.9125).
        assert_eq!(d.board.tracks[2].end, Pt::new(30_000_000, 14_087_500));
        assert_eq!(read.map.tracks, ["r1", "r1", "r1"]);
        assert_eq!(read.map.pads["R1.1"], "p1a");
        assert_eq!(read.map.nets["N$1"], "n1");
        assert!(read.issues.is_empty(), "{:?}", read.issues);
    }

    #[test]
    fn document_pin_maps_win_and_bad_input_is_reported() {
        let mut lib = Library::default();
        lib.add("", "R_0805_2012Metric", R0805).unwrap();
        let with_map = doc().replace("\"views\"", "\"pcb_pin_maps\":{\"c1\":{\"1\":\"p1b\",\"2\":\"p1a\"}},\"views\"");
        let read = read_project(&with_map, &lib).unwrap();
        assert_eq!(read.map.pads["R1.2"], "p1a");
        let missing = doc().replace("\"c2\":\"R_0805_2012Metric\"", "\"c2\":\"Nope\"");
        let read = read_project(&missing, &lib).unwrap();
        assert!(read.issues.iter().any(|i| i.what.contains("'Nope' is not in the library")));
        assert!(read_project("{\"schema_version\": 2}", &lib).is_err());
    }

    #[test]
    fn mcu_identity_survives_kicad_without_changing_display_name() {
        let mut lib = Library::default();
        lib.add("", "R_0805_2012Metric", R0805).unwrap();
        let mut json: Value = serde_json::from_str(&doc()).unwrap();
        json["components"][0]["kind"] = "mcu".into();
        json["components"][0]["name"] = "CHIP123 · QFN48".into();
        json["components"][0]["properties"] = serde_json::json!({"device": "chip123"});
        let read = read_project(&json.to_string(), &lib).unwrap();
        let board = crate::kicad::write_board(&read.design);
        let (parsed, _) = crate::kicad::read_board(&board).unwrap();
        let chip = parsed.component("R1").unwrap();
        assert_eq!(chip.kind, "mcu");
        assert_eq!(chip.value, "CHIP123 · QFN48");
        assert_eq!(chip.mpn, "chip123");
    }
}
