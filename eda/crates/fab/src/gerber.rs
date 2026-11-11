// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Gerber X2 writer (Ucamco "The Gerber Layer Format Specification",
//! revision 2023.08): one file per layer, millimetres, 4.6 coordinates so
//! that one coordinate unit is one nanometre and nothing is rounded.
//!
//! Pads are flashed, tracks are drawn, filled legend areas are regions.
//! A pad that is not an axis-aligned rectangle, circle or obround is an
//! aperture macro, so every pad stays one flash that a fabricator's tools
//! and a netlist comparison see as a pad.

use crate::frame::Frame;
use pp_eda_core::board_geom::{self as bg, CopperKind, ItemRef};
use pp_eda_core::geom::{Shape, V};
use pp_eda_core::model::Design;
use pp_eda_core::units::fmt_mm;
use std::collections::BTreeMap;
use std::fmt::Write as _;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Layer {
    FCu,
    BCu,
    FMask,
    BMask,
    FPaste,
    BPaste,
    FSilk,
    BSilk,
    Edge,
}

pub const LAYERS: [Layer; 9] = [Layer::FCu, Layer::BCu, Layer::FMask, Layer::BMask, Layer::FPaste, Layer::BPaste, Layer::FSilk, Layer::BSilk, Layer::Edge];

impl Layer {
    /// KiCad's layer name with the dot as an underscore: the file stem.
    pub fn stem(self) -> &'static str {
        match self {
            Layer::FCu => "F_Cu",
            Layer::BCu => "B_Cu",
            Layer::FMask => "F_Mask",
            Layer::BMask => "B_Mask",
            Layer::FPaste => "F_Paste",
            Layer::BPaste => "B_Paste",
            Layer::FSilk => "F_SilkS",
            Layer::BSilk => "B_SilkS",
            Layer::Edge => "Edge_Cuts",
        }
    }
    /// The Protel extension fabricators sort files by.
    pub fn extension(self) -> &'static str {
        match self {
            Layer::FCu => "gtl",
            Layer::BCu => "gbl",
            Layer::FMask => "gts",
            Layer::BMask => "gbs",
            Layer::FPaste => "gtp",
            Layer::BPaste => "gbp",
            Layer::FSilk => "gto",
            Layer::BSilk => "gbo",
            Layer::Edge => "gm1",
        }
    }
    pub fn file_function(self) -> &'static str {
        match self {
            Layer::FCu => "Copper,L1,Top,Signal",
            Layer::BCu => "Copper,L2,Bot,Signal",
            Layer::FMask => "Soldermask,Top",
            Layer::BMask => "Soldermask,Bot",
            Layer::FPaste => "Paste,Top",
            Layer::BPaste => "Paste,Bot",
            Layer::FSilk => "Legend,Top",
            Layer::BSilk => "Legend,Bot",
            Layer::Edge => "Profile,NP",
        }
    }
    pub fn negative(self) -> bool {
        matches!(self, Layer::FMask | Layer::BMask)
    }
    pub fn front(self) -> bool {
        matches!(self, Layer::FCu | Layer::FMask | Layer::FPaste | Layer::FSilk)
    }
}

/// One drawable thing on a layer, in board coordinates. The same list
/// feeds the writer and, as plain shapes, the read-back comparison.
#[derive(Clone, Debug)]
pub enum Item {
    /// A pad or via: one flash.
    Flash { shape: Shape, function: &'static str, net: String, pin: Option<(String, String)> },
    /// A stroke with round ends.
    Draw { a: V, b: V, width: f64, function: &'static str, net: String },
    /// A filled polygon.
    Region { pts: Vec<V> },
    /// A flash that clears what is under it (legend trimmed off pads).
    Clear { shape: Shape },
}

impl Item {
    /// The item as a shape and whether it adds (true) or clears.
    pub fn shape(&self) -> (Shape, bool) {
        match self {
            Item::Flash { shape, .. } => (shape.clone(), true),
            Item::Draw { a, b, width, .. } => (Shape::capsule(*a, *b, width / 2.0), true),
            Item::Region { pts } => (Shape::polygon(pts.clone()), true),
            Item::Clear { shape } => (shape.clone(), false),
        }
    }
}

#[derive(Clone, Debug)]
pub struct LayerOptions {
    /// Solder-mask opening beyond the pad, each side (nm).
    pub mask_expansion: i64,
    /// The legend is cleared this far around every mask opening (nm).
    pub silk_clearance: i64,
    /// Width of the board-edge stroke (nm); its centre is the edge.
    pub edge_width: i64,
}

impl Default for LayerOptions {
    fn default() -> Self {
        LayerOptions { mask_expansion: 0, silk_clearance: 150_000, edge_width: 50_000 }
    }
}

/// What is on `layer`, in board coordinates and drawing order.
pub fn layer_items(design: &Design, layer: Layer, options: &LayerOptions) -> Vec<Item> {
    let mut out = Vec::new();
    match layer {
        Layer::FCu | Layer::BCu => {
            let front = layer == Layer::FCu;
            for item in bg::copper_items(design) {
                if (front && !item.front) || (!front && !item.back) {
                    continue;
                }
                let net = if item.net.starts_with('~') { String::new() } else { item.net.clone() };
                match item.kind {
                    CopperKind::Track => {
                        let (a, b) = (item.shape.pts[0], *item.shape.pts.last().unwrap());
                        out.push(Item::Draw { a, b, width: item.shape.r * 2.0, function: "Conductor", net });
                    }
                    CopperKind::Via => out.push(Item::Flash { shape: item.shape, function: "ViaPad", net, pin: None }),
                    CopperKind::SmdPad | CopperKind::ThroughPad => {
                        let pin = match &item.item {
                            ItemRef::Pad { reference, number, .. } => Some((reference.clone(), number.clone())),
                            _ => None,
                        };
                        let function = if item.kind == CopperKind::SmdPad { "SMDPad,CuDef" } else { "ComponentPad" };
                        out.push(Item::Flash { shape: item.shape, function, net, pin });
                    }
                }
            }
        }
        Layer::FMask | Layer::BMask | Layer::FPaste | Layer::BPaste => {
            let paste = matches!(layer, Layer::FPaste | Layer::BPaste);
            for o in bg::openings(design, paste, options.mask_expansion) {
                if o.front == layer.front() {
                    out.push(Item::Flash { shape: o.shape, function: "Material", net: String::new(), pin: None });
                }
            }
        }
        Layer::FSilk | Layer::BSilk => {
            let front = layer == Layer::FSilk;
            let (strokes, regions) = bg::silk(design);
            for r in regions.into_iter().filter(|r| r.front == front) {
                out.push(Item::Region { pts: r.pts });
            }
            for s in strokes.into_iter().filter(|s| s.front == front) {
                out.push(Item::Draw { a: s.a, b: s.b, width: s.width, function: "", net: String::new() });
            }
            if !out.is_empty() {
                for o in bg::openings(design, false, options.mask_expansion + options.silk_clearance) {
                    if o.front == front {
                        out.push(Item::Clear { shape: o.shape });
                    }
                }
            }
        }
        Layer::Edge => {
            for (a, b) in bg::edge_segments(design) {
                out.push(Item::Draw { a, b, width: options.edge_width as f64, function: "Profile", net: String::new() });
            }
        }
    }
    out
}

/// A field of an attribute: commas, asterisks and percent signs cannot
/// appear in one, nor anything outside printable ASCII; they become
/// `\uXXXX` escapes as the specification defines.
pub fn field(text: &str) -> String {
    let mut out = String::new();
    for c in text.chars() {
        if c == ',' || c == '*' || c == '%' || c == '\\' || !(' '..='~').contains(&c) {
            let mut units = [0u16; 2];
            for u in c.encode_utf16(&mut units) {
                let _ = write!(out, "\\u{:04X}", u);
            }
        } else {
            out.push(c);
        }
    }
    out
}

fn n(v: f64) -> String {
    fmt_mm(v.round() as i64)
}

const MACRO_ROUNDRECT: &str = "%AMPPRoundRect*\n0 Rectangle with rounded corners: $1 corner radius, $2..$9 the four corners*\n4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*\n1,1,$1+$1,$2,$3*\n1,1,$1+$1,$4,$5*\n1,1,$1+$1,$6,$7*\n1,1,$1+$1,$8,$9*\n20,1,$1+$1,$2,$3,$4,$5,0*\n20,1,$1+$1,$4,$5,$6,$7,0*\n20,1,$1+$1,$6,$7,$8,$9,0*\n20,1,$1+$1,$8,$9,$2,$3,0*%\n";
const MACRO_POLY4: &str = "%AMPPPoly4*\n0 Four-corner polygon: $1..$8 the corners*\n4,1,4,$1,$2,$3,$4,$5,$6,$7,$8,$1,$2,0*%\n";
const MACRO_OVAL: &str = "%AMPPOval*\n0 Obround at any angle: $1 width, $2 $3 and $4 $5 the end centres*\n20,1,$1,$2,$3,$4,$5,0*\n1,1,$1,$2,$3*\n1,1,$1,$4,$5*%\n";

/// The aperture template and parameters that flash `shape` at its centre.
/// Returns (macro definition needed, `ADD` body after the D-code).
fn aperture_for(shape: &Shape, frame: &Frame) -> Result<(Option<&'static str>, String), String> {
    let c = shape.center();
    // Offsets from the flash point, in the Gerber frame (Y up).
    let rel: Vec<V> = shape.pts.iter().map(|p| V::new(p.x - c.x, -(p.y - c.y))).collect();
    let _ = frame;
    let r = shape.r;
    match rel.len() {
        1 => Ok((None, format!("C,{}", n(2.0 * r)))),
        2 => {
            let d = rel[1].sub(rel[0]);
            if d.y.abs() < 0.5 {
                Ok((None, format!("O,{}X{}", n(d.x.abs() + 2.0 * r), n(2.0 * r))))
            } else if d.x.abs() < 0.5 {
                Ok((None, format!("O,{}X{}", n(2.0 * r), n(d.y.abs() + 2.0 * r))))
            } else {
                Ok((Some(MACRO_OVAL), format!("PPOval,{}X{}X{}X{}X{}", n(2.0 * r), n(rel[0].x), n(rel[0].y), n(rel[1].x), n(rel[1].y))))
            }
        }
        4 => {
            let xs: Vec<f64> = rel.iter().map(|p| p.x).collect();
            let ys: Vec<f64> = rel.iter().map(|p| p.y).collect();
            let (w, h) = (xs.iter().cloned().fold(f64::MIN, f64::max) - xs.iter().cloned().fold(f64::MAX, f64::min), ys.iter().cloned().fold(f64::MIN, f64::max) - ys.iter().cloned().fold(f64::MAX, f64::min));
            let aligned = rel.iter().all(|p| (p.x.abs() - w / 2.0).abs() < 0.5 && (p.y.abs() - h / 2.0).abs() < 0.5);
            let corners = rel.iter().map(|p| format!("{}X{}", n(p.x), n(p.y))).collect::<Vec<_>>().join("X");
            if r > 0.0 {
                Ok((Some(MACRO_ROUNDRECT), format!("PPRoundRect,{}X{}", n(r), corners)))
            } else if aligned {
                Ok((None, format!("R,{}X{}", n(w), n(h))))
            } else {
                Ok((Some(MACRO_POLY4), format!("PPPoly4,{corners}")))
            }
        }
        other => Err(format!("a {other}-corner pad has no aperture")),
    }
}

pub struct FileInfo<'a> {
    pub software: (&'a str, &'a str, &'a str),
    /// ISO 8601; left out when `None` so that output is reproducible.
    pub creation_date: Option<&'a str>,
    pub project: (&'a str, &'a str),
}

/// Write one layer.
pub fn write_layer(items: &[Item], layer: Layer, frame: &Frame, info: &FileInfo) -> Result<String, String> {
    // Collect apertures first: every definition precedes its first use.
    let mut defs: Vec<(String, &'static str)> = Vec::new();
    let mut index: BTreeMap<(String, &'static str), usize> = BTreeMap::new();
    let mut macros: Vec<&'static str> = Vec::new();
    let mut codes: Vec<Option<usize>> = Vec::with_capacity(items.len());
    for item in items {
        let (body, function, needs) = match item {
            Item::Flash { shape, function, .. } => {
                let (m, body) = aperture_for(shape, frame)?;
                (body, *function, m)
            }
            Item::Clear { shape } => {
                let (m, body) = aperture_for(shape, frame)?;
                (body, "", m)
            }
            Item::Draw { width, function, .. } => (format!("C,{}", n(*width)), *function, None),
            Item::Region { .. } => {
                codes.push(None);
                continue;
            }
        };
        if let Some(m) = needs {
            if !macros.contains(&m) {
                macros.push(m);
            }
        }
        let key = (body.clone(), function);
        let id = *index.entry(key).or_insert_with(|| {
            defs.push((body, function));
            defs.len() - 1
        });
        codes.push(Some(id));
    }

    let mut out = String::new();
    let _ = writeln!(out, "%TF.GenerationSoftware,{},{},{}*%", field(info.software.0), field(info.software.1), field(info.software.2));
    if let Some(date) = info.creation_date {
        let _ = writeln!(out, "%TF.CreationDate,{}*%", field(date));
    }
    let _ = writeln!(out, "%TF.ProjectId,{},{},rev?*%", field(info.project.0), field(info.project.1));
    out.push_str("%TF.SameCoordinates,Original*%\n");
    let _ = writeln!(out, "%TF.FileFunction,{}*%", layer.file_function());
    let _ = writeln!(out, "%TF.FilePolarity,{}*%", if layer.negative() { "Negative" } else { "Positive" });
    out.push_str("%TF.Part,Single*%\n%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\nG01*\nG75*\n");
    for m in &macros {
        out.push_str(m);
    }
    for (i, (body, function)) in defs.iter().enumerate() {
        if !function.is_empty() {
            let _ = writeln!(out, "%TA.AperFunction,{function}*%");
        }
        let _ = writeln!(out, "%ADD{}{}*%", i + 10, body);
        if !function.is_empty() {
            out.push_str("%TD*%\n");
        }
    }
    let xy = |p: V| {
        let q = frame.to_fab(p);
        format!("X{}Y{}", q.x, q.y)
    };
    let mut current: Option<usize> = None;
    let mut dark = true;
    let mut attrs: (String, Option<(String, String)>) = (String::new(), None);
    let copper = matches!(layer, Layer::FCu | Layer::BCu);
    for (item, code) in items.iter().zip(&codes) {
        let want_dark = !matches!(item, Item::Clear { .. });
        if want_dark != dark {
            out.push_str(if want_dark { "%LPD*%\n" } else { "%LPC*%\n" });
            dark = want_dark;
        }
        if copper {
            let (net, pin) = match item {
                Item::Flash { net, pin, .. } => (net.clone(), pin.clone()),
                Item::Draw { net, .. } => (net.clone(), None),
                _ => (String::new(), None),
            };
            if (net.clone(), pin.clone()) != attrs {
                if !attrs.0.is_empty() || attrs.1.is_some() {
                    out.push_str("%TD*%\n");
                }
                if let Some((reference, number)) = &pin {
                    let _ = writeln!(out, "%TO.P,{},{}*%", field(reference), field(number));
                }
                if !net.is_empty() {
                    let _ = writeln!(out, "%TO.N,{}*%", field(&net));
                } else if pin.is_some() {
                    out.push_str("%TO.N,N/C*%\n");
                }
                attrs = (net, pin);
            }
        }
        if let Some(id) = code {
            if current != Some(*id) {
                let _ = writeln!(out, "D{}*", id + 10);
                current = Some(*id);
            }
        }
        match item {
            Item::Flash { shape, .. } | Item::Clear { shape } => {
                let _ = writeln!(out, "{}D03*", xy(shape.center()));
            }
            Item::Draw { a, b, .. } => {
                let _ = writeln!(out, "{}D02*", xy(*a));
                let _ = writeln!(out, "{}D01*", xy(*b));
            }
            Item::Region { pts } => {
                out.push_str("G36*\n");
                let _ = writeln!(out, "{}D02*", xy(pts[0]));
                for p in pts.iter().skip(1).chain(std::iter::once(&pts[0])) {
                    let _ = writeln!(out, "{}D01*", xy(*p));
                }
                out.push_str("G37*\n");
            }
        }
    }
    if copper && (!attrs.0.is_empty() || attrs.1.is_some()) {
        out.push_str("%TD*%\n");
    }
    out.push_str("M02*\n");
    Ok(out)
}
