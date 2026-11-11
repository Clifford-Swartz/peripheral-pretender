// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The design database: schematic and board as one design.
//!
//! Connectivity lives in one place (`Design::nets`, by component reference
//! and pin number); a pad's net is looked up, never stored on the pad.
//! Everything physical is integer nanometres. Items the model does not
//! understand are kept as text in the `unknown` lists of the item they were
//! found in, so a reader never drops what a writer could put back.

use crate::geom::Pt;
use crate::units::{Mdeg, Nm};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const SCHEMA: u32 = 1;

pub const F_CU: &str = "F.Cu";
pub const B_CU: &str = "B.Cu";
pub const F_SILK: &str = "F.SilkS";
pub const B_SILK: &str = "B.SilkS";
pub const F_MASK: &str = "F.Mask";
pub const B_MASK: &str = "B.Mask";
pub const F_PASTE: &str = "F.Paste";
pub const B_PASTE: &str = "B.Paste";
pub const F_FAB: &str = "F.Fab";
pub const B_FAB: &str = "B.Fab";
pub const F_CRTYD: &str = "F.CrtYd";
pub const B_CRTYD: &str = "B.CrtYd";
pub const EDGE_CUTS: &str = "Edge.Cuts";

fn is_false(v: &bool) -> bool {
    !*v
}
fn is_zero(v: &i32) -> bool {
    *v == 0
}
fn is_zero_nm(v: &Nm) -> bool {
    *v == 0
}
fn is_zero_u32(v: &u32) -> bool {
    *v == 0
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Design {
    pub schema: u32,
    pub id: String,
    pub name: String,
    pub components: Vec<Component>,
    pub nets: Vec<Net>,
    pub board: Board,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Component {
    pub reference: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub id: String,
    pub value: String,
    /// What the part is: `mcu`, `capacitor`, `resistor`, `led`,
    /// `ferrite_bead`, `connector`, `button`, ... Checks use it (a ferrite
    /// bead passes power; a connector is not placed by a pick-and-place).
    #[serde(skip_serializing_if = "String::is_empty")]
    pub kind: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub description: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub manufacturer: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub mpn: String,
    /// Fab part numbers by fab: `{"jlcpcb": "C49678"}`.
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub fab_parts: BTreeMap<String, String>,
    /// Where the part and its value come from (document, section).
    #[serde(skip_serializing_if = "String::is_empty")]
    pub source: String,
    #[serde(skip_serializing_if = "is_false")]
    pub dnp: bool,
    pub pins: Vec<Pin>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub footprint: Option<Footprint>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub placement: Option<Placement>,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PinType {
    Input,
    Output,
    Bidirectional,
    TriState,
    Passive,
    Free,
    #[default]
    Unspecified,
    PowerIn,
    PowerOut,
    OpenCollector,
    OpenEmitter,
    NoConnect,
}

impl PinType {
    /// KiCad's `pintype` spelling, which is also the JSON spelling.
    pub fn as_str(self) -> &'static str {
        match self {
            PinType::Input => "input",
            PinType::Output => "output",
            PinType::Bidirectional => "bidirectional",
            PinType::TriState => "tri_state",
            PinType::Passive => "passive",
            PinType::Free => "free",
            PinType::Unspecified => "unspecified",
            PinType::PowerIn => "power_in",
            PinType::PowerOut => "power_out",
            PinType::OpenCollector => "open_collector",
            PinType::OpenEmitter => "open_emitter",
            PinType::NoConnect => "no_connect",
        }
    }
    pub fn parse(text: &str) -> Option<PinType> {
        Some(match text {
            "input" => PinType::Input,
            "output" => PinType::Output,
            "bidirectional" => PinType::Bidirectional,
            "tri_state" => PinType::TriState,
            "passive" => PinType::Passive,
            "free" => PinType::Free,
            "unspecified" => PinType::Unspecified,
            "power_in" => PinType::PowerIn,
            "power_out" => PinType::PowerOut,
            "open_collector" => PinType::OpenCollector,
            "open_emitter" => PinType::OpenEmitter,
            "no_connect" => PinType::NoConnect,
            _ => return None,
        })
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Pin {
    pub number: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub name: String,
    pub etype: PinType,
    /// Left unconnected on purpose (KiCad's no-connect flag): the ERC
    /// does not report it, and does report it if it is wired after all.
    #[serde(skip_serializing_if = "is_false")]
    pub no_connect: bool,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Side {
    #[default]
    Front,
    Back,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Placement {
    pub at: Pt,
    /// KiCad angle: positive is counter-clockwise as drawn.
    #[serde(skip_serializing_if = "is_zero")]
    pub rotation: Mdeg,
    pub side: Side,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub struct Node {
    pub reference: String,
    pub pin: String,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Net {
    pub name: String,
    /// Net class name; empty means `Default`.
    #[serde(skip_serializing_if = "String::is_empty")]
    pub class: String,
    pub nodes: Vec<Node>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Footprint {
    /// Library id as KiCad writes it: `Package_QFP:TQFP-48_7x7mm_P0.5mm`.
    pub name: String,
    pub layer: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub descr: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub tags: String,
    /// `smd`, `through_hole`, `exclude_from_pos_files`, `exclude_from_bom`, `dnp`, ...
    pub attr: Vec<String>,
    pub properties: Vec<Property>,
    pub pads: Vec<Pad>,
    pub graphics: Vec<Graphic>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct TextStyle {
    /// Height then width, the order KiCad writes `(size h w)`.
    pub size: (Nm, Nm),
    pub thickness: Nm,
    /// Other children of `font` and of `effects`, as written.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub font_unknown: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub effects_unknown: Vec<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Property {
    pub key: String,
    pub value: String,
    pub at: Pt,
    /// Relative to the footprint (a board file stores it absolute).
    #[serde(skip_serializing_if = "is_zero")]
    pub rotation: Mdeg,
    pub layer: String,
    #[serde(skip_serializing_if = "is_false")]
    pub hide: bool,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub uuid: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub style: Option<TextStyle>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PadKind {
    #[default]
    Smd,
    ThruHole,
    NpThruHole,
    Connect,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PadShape {
    Circle,
    #[default]
    Rect,
    Oval,
    Roundrect,
    Trapezoid,
    Custom,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Drill {
    /// Width; a round hole has `h == w`.
    pub w: Nm,
    pub h: Nm,
    #[serde(skip_serializing_if = "is_false")]
    pub oval: bool,
    /// Offset of the pad copper from the hole centre.
    pub offset: Pt,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Pad {
    pub number: String,
    pub kind: PadKind,
    pub shape: PadShape,
    pub at: Pt,
    /// Relative to the footprint (a board file stores it absolute).
    #[serde(skip_serializing_if = "is_zero")]
    pub rotation: Mdeg,
    pub size: (Nm, Nm),
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drill: Option<Drill>,
    pub layers: Vec<String>,
    /// Corner radius over the shorter side, in parts per million.
    #[serde(skip_serializing_if = "is_zero_u32")]
    pub roundrect_ppm: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub solder_mask_margin: Option<Nm>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub uuid: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

impl Pad {
    /// Whether the pad has copper (or an opening) on `layer`, resolving
    /// KiCad's `*.Cu` and `F&B.Cu` wildcards.
    pub fn on_layer(&self, layer: &str) -> bool {
        self.layers.iter().any(|l| layer_matches(l, layer))
    }
    pub fn has_copper(&self) -> bool {
        self.kind != PadKind::NpThruHole && (self.on_layer(F_CU) || self.on_layer(B_CU))
    }
    pub fn corner_radius(&self) -> Nm {
        match self.shape {
            PadShape::Roundrect => (self.size.0.min(self.size.1) as i128 * self.roundrect_ppm as i128 / 1_000_000) as Nm,
            _ => 0,
        }
    }
}

pub fn layer_matches(pattern: &str, layer: &str) -> bool {
    if pattern == layer {
        return true;
    }
    match pattern.split_once('.') {
        Some(("*", rest)) => layer.split_once('.').map(|(_, r)| r == rest).unwrap_or(false),
        Some(("F&B", rest)) => layer == format!("F.{rest}") || layer == format!("B.{rest}"),
        _ => false,
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum GraphicKind {
    Line { start: Pt, end: Pt },
    Rect { start: Pt, end: Pt },
    Circle { center: Pt, end: Pt },
    Arc { start: Pt, mid: Pt, end: Pt },
    Poly { pts: Vec<Pt> },
    /// `fp_text` / `gr_text`. `role` is KiCad's text kind (`user`, ...).
    Text { role: String, text: String, at: Pt, rotation: Mdeg, style: Option<TextStyle>, hide: bool },
}

impl Default for GraphicKind {
    fn default() -> Self {
        GraphicKind::Line { start: Pt::default(), end: Pt::default() }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Graphic {
    #[serde(flatten)]
    pub kind: GraphicKind,
    pub layer: String,
    #[serde(skip_serializing_if = "is_zero_nm")]
    pub width: Nm,
    /// `solid`, `dash`, ... (empty when the item has no stroke).
    #[serde(skip_serializing_if = "String::is_empty")]
    pub stroke: String,
    /// The `fill` token as written (`no`, `yes`, `solid`, `none`; empty if absent).
    #[serde(skip_serializing_if = "String::is_empty")]
    pub fill: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub uuid: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

impl Graphic {
    pub fn filled(&self) -> bool {
        matches!(self.fill.as_str(), "yes" | "solid")
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Track {
    pub start: Pt,
    pub end: Pt,
    pub width: Nm,
    pub layer: String,
    pub net: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub uuid: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Via {
    pub at: Pt,
    pub diameter: Nm,
    pub drill: Nm,
    pub layers: Vec<String>,
    pub net: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub uuid: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

/// A copper zone: data only at this stage. The outline and the fields a
/// check or a pour will need are parsed; `raw` is the whole item as read
/// and is what a writer puts back, so fills and settings survive untouched.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Zone {
    pub net: String,
    pub layers: Vec<String>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub name: String,
    #[serde(skip_serializing_if = "is_zero")]
    pub priority: i32,
    #[serde(skip_serializing_if = "is_zero_nm")]
    pub clearance: Nm,
    #[serde(skip_serializing_if = "is_zero_nm")]
    pub min_thickness: Nm,
    pub polygon: Vec<Pt>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub uuid: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub raw: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct NetClass {
    pub name: String,
    pub clearance: Nm,
    pub track_width: Nm,
    pub via_diameter: Nm,
    pub via_drill: Nm,
}

impl Default for NetClass {
    fn default() -> Self {
        NetClass { name: "Default".into(), clearance: 200_000, track_width: 200_000, via_diameter: 600_000, via_drill: 300_000 }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct StackLayer {
    pub name: String,
    /// `copper`, `core`, `prepreg`, `mask`, `silk`, `paste`.
    pub kind: String,
    pub thickness: Nm,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub material: String,
}

impl Default for StackLayer {
    fn default() -> Self {
        StackLayer { name: String::new(), kind: "copper".into(), thickness: 35_000, material: String::new() }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Stackup {
    /// Top to bottom. Two copper layers at this stage.
    pub layers: Vec<StackLayer>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub finish: String,
}

impl Default for Stackup {
    fn default() -> Self {
        let l = |name: &str, kind: &str, thickness: Nm, material: &str| StackLayer { name: name.into(), kind: kind.into(), thickness, material: material.into() };
        Stackup {
            layers: vec![l(F_CU, "copper", 35_000, ""), l("dielectric 1", "core", 1_510_000, "FR4"), l(B_CU, "copper", 35_000, "")],
            finish: String::new(),
        }
    }
}

impl Stackup {
    pub fn copper_layers(&self) -> Vec<&str> {
        self.layers.iter().filter(|l| l.kind == "copper").map(|l| l.name.as_str()).collect()
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Board {
    /// The board edge: one closed polygon (the last point joins the first).
    pub outline: Vec<Pt>,
    /// Closed polygons cut out of the board.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub cutouts: Vec<Vec<Pt>>,
    pub thickness: Nm,
    pub stackup: Stackup,
    pub net_classes: Vec<NetClass>,
    pub tracks: Vec<Track>,
    pub vias: Vec<Via>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub zones: Vec<Zone>,
    /// Board-level drawings (silk, fab notes), not the outline.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub graphics: Vec<Graphic>,
    /// File-format items kept as text: `header` before the footprints
    /// (`general`, `paper`, `layers`, `setup`, ...), `unknown` after.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub header: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unknown: Vec<String>,
}

impl Default for Board {
    fn default() -> Self {
        Board {
            outline: Vec::new(),
            cutouts: Vec::new(),
            thickness: 1_600_000,
            stackup: Stackup::default(),
            net_classes: vec![NetClass::default()],
            tracks: Vec::new(),
            vias: Vec::new(),
            zones: Vec::new(),
            graphics: Vec::new(),
            header: Vec::new(),
            unknown: Vec::new(),
        }
    }
}

/// Order references the way people read them: `C2` before `C10`.
pub fn natural_key(text: &str) -> (String, u64, String) {
    let split = text.find(|c: char| c.is_ascii_digit()).unwrap_or(text.len());
    let (prefix, rest) = text.split_at(split);
    let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
    let number = digits.parse().unwrap_or(0);
    (prefix.to_string(), number, rest[digits.len()..].to_string())
}

impl Design {
    pub fn new(name: &str) -> Design {
        Design { schema: SCHEMA, id: crate::ids::uuid_from(&["design", name]), name: name.to_string(), ..Design::default() }
    }

    pub fn component(&self, reference: &str) -> Option<&Component> {
        self.components.iter().find(|c| c.reference == reference)
    }

    pub fn net_class(&self, net: &str) -> &NetClass {
        let class = self.nets.iter().find(|n| n.name == net).map(|n| n.class.as_str()).unwrap_or("");
        let class = if class.is_empty() { "Default" } else { class };
        self.board
            .net_classes
            .iter()
            .find(|c| c.name == class)
            .or_else(|| self.board.net_classes.iter().find(|c| c.name == "Default"))
            .unwrap_or_else(|| default_class())
    }

    /// (reference, pin number) -> net name.
    pub fn pin_nets(&self) -> BTreeMap<(String, String), String> {
        let mut map = BTreeMap::new();
        for net in &self.nets {
            for node in &net.nodes {
                map.insert((node.reference.clone(), node.pin.clone()), net.name.clone());
            }
        }
        map
    }

    /// Bring the design into its canonical order and fill identifiers, so
    /// that two designs that mean the same serialise to the same bytes.
    /// Idempotent. Track and via order is the order they were made in: a
    /// router's output order is part of its result.
    pub fn normalize(&mut self) {
        self.schema = SCHEMA;
        if self.id.is_empty() {
            self.id = crate::ids::uuid_from(&["design", &self.name]);
        }
        self.components.sort_by_key(|c| natural_key(&c.reference));
        for net in &mut self.nets {
            net.nodes.sort_by_key(|n| (natural_key(&n.reference), natural_key(&n.pin)));
            net.nodes.dedup();
            if net.class == "Default" {
                net.class.clear();
            }
        }
        self.nets.sort_by(|a, b| a.name.cmp(&b.name));
        if !self.board.net_classes.iter().any(|c| c.name == "Default") {
            self.board.net_classes.insert(0, NetClass::default());
        }
        self.board.net_classes.sort_by(|a, b| (a.name != "Default", &a.name).cmp(&(b.name != "Default", &b.name)));
        let design_id = self.id.clone();
        for c in &mut self.components {
            c.pins.sort_by_key(|p| natural_key(&p.number));
            if c.id.is_empty() {
                c.id = crate::ids::uuid_from(&[&design_id, "component", &c.reference]);
            }
            let cid = c.id.clone();
            if let Some(fp) = &mut c.footprint {
                for (i, p) in fp.properties.iter_mut().enumerate() {
                    if p.uuid.is_empty() {
                        p.uuid = crate::ids::uuid_from(&[&cid, "property", &p.key, &i.to_string()]);
                    }
                }
                for (i, p) in fp.pads.iter_mut().enumerate() {
                    if p.uuid.is_empty() {
                        p.uuid = crate::ids::uuid_from(&[&cid, "pad", &p.number, &i.to_string()]);
                    }
                }
                for (i, g) in fp.graphics.iter_mut().enumerate() {
                    if g.uuid.is_empty() {
                        g.uuid = crate::ids::uuid_from(&[&cid, "graphic", &i.to_string()]);
                    }
                }
            }
        }
        for (i, t) in self.board.tracks.iter_mut().enumerate() {
            if t.uuid.is_empty() {
                t.uuid = crate::ids::uuid_from(&[&design_id, "track", &i.to_string(), &t.net, &t.layer, &format!("{:?}{:?}", t.start, t.end)]);
            }
        }
        for (i, v) in self.board.vias.iter_mut().enumerate() {
            if v.uuid.is_empty() {
                v.uuid = crate::ids::uuid_from(&[&design_id, "via", &i.to_string(), &v.net, &format!("{:?}", v.at)]);
            }
        }
        for (i, g) in self.board.graphics.iter_mut().enumerate() {
            if g.uuid.is_empty() {
                g.uuid = crate::ids::uuid_from(&[&design_id, "graphic", &i.to_string()]);
            }
        }
        for (i, z) in self.board.zones.iter_mut().enumerate() {
            if z.uuid.is_empty() {
                z.uuid = crate::ids::uuid_from(&[&design_id, "zone", &i.to_string(), &z.net]);
            }
        }
    }

    /// Canonical JSON: fixed field order, sorted maps, two-space indent, a
    /// final newline. `normalize` first for a stable result.
    pub fn to_json(&self) -> String {
        let mut text = serde_json::to_string_pretty(self).expect("the design model always serialises");
        text.push('\n');
        text
    }

    pub fn from_json(text: &str) -> Result<Design, String> {
        let design: Design = serde_json::from_str(text).map_err(|e| format!("design JSON: {e}"))?;
        if design.schema != SCHEMA {
            return Err(format!("design schema {} is not supported (this build reads {})", design.schema, SCHEMA));
        }
        Ok(design)
    }
}

fn default_class() -> &'static NetClass {
    use std::sync::OnceLock;
    static CLASS: OnceLock<NetClass> = OnceLock::new();
    CLASS.get_or_init(NetClass::default)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn natural_order_and_wildcards() {
        let mut refs = vec!["C10", "C2", "R1", "C1", "U1", "J2"];
        refs.sort_by_key(|r| natural_key(r));
        assert_eq!(refs, ["C1", "C2", "C10", "J2", "R1", "U1"]);
        assert!(layer_matches("*.Cu", "B.Cu"));
        assert!(layer_matches("F&B.Cu", "F.Cu"));
        assert!(!layer_matches("*.Cu", "F.Mask"));
        assert!(layer_matches("F.Paste", "F.Paste"));
    }

    #[test]
    fn serialisation_is_deterministic_and_round_trips() {
        let mut d = Design::new("demo");
        d.components.push(Component { reference: "R2".into(), value: "10k".into(), ..Default::default() });
        d.components.push(Component { reference: "R1".into(), value: "1k".into(), fab_parts: [("jlcpcb".to_string(), "C1".to_string())].into(), ..Default::default() });
        d.nets.push(Net { name: "B".into(), class: "Default".into(), nodes: vec![Node { reference: "R2".into(), pin: "1".into() }, Node { reference: "R1".into(), pin: "2".into() }] });
        d.nets.push(Net { name: "A".into(), ..Default::default() });
        d.board.tracks.push(Track { start: Pt::new(0, 0), end: Pt::new(1_000_000, 0), width: 200_000, layer: F_CU.into(), net: "B".into(), ..Default::default() });
        let mut shuffled = d.clone();
        shuffled.components.reverse();
        shuffled.nets.reverse();
        d.normalize();
        shuffled.normalize();
        assert_eq!(d.to_json(), shuffled.to_json());
        assert_eq!(d.components[0].reference, "R1");
        assert_eq!(d.nets[1].nodes[0].reference, "R1");
        assert!(!d.board.tracks[0].uuid.is_empty());
        let again = Design::from_json(&d.to_json()).unwrap();
        assert_eq!(again, d);
        let mut twice = again.clone();
        twice.normalize();
        assert_eq!(twice, again);
        assert!(Design::from_json("{\"schema\": 99}").is_err());
    }
}
