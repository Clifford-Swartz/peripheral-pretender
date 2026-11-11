// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! KiCad footprints (`.kicad_mod`) and boards (`.kicad_pcb`).
//!
//! Dialect. We write exactly one: format version 20260206, which is what
//! KiCad 10.0.8 writes (checked against `kicad-cli pcb upgrade` output):
//! nets are referenced by name and there is no net table. We read that
//! and the KiCad 9 form (20241229: a net table and numeric references).
//! Anything newer or older is read as far as the tokens are understood,
//! with a note.
//!
//! What is not understood is never dropped. An unknown child of a pad, a
//! drawing, a footprint or the board is kept as text in that item's
//! `unknown` list and written back; an item that cannot be parsed at all is
//! kept whole in its parent's list. Every such case is in the `Issue` list
//! a read returns.
//!
//! The format was learned from KiCad's file-format documentation and from
//! files KiCad wrote, never from KiCad's source code.

use crate::sexpr::{list, q, sym, Sx};
use pp_eda_core::geom::{polygon_area, Pt, V};
use pp_eda_core::model::*;
use pp_eda_core::units::{fmt_deg, fmt_mm, norm_deg, parse_deg, parse_mm, Mdeg, Nm};
use serde::Serialize;
use std::collections::BTreeMap;

/// The dialect this crate writes: KiCad 10.0.x.
pub const PINNED_VERSION: u32 = 20260206;
/// The oldest dialect read without a warning: KiCad 9.0.
pub const OLDEST_VERSION: u32 = 20241229;
pub const GENERATOR: &str = "pp_eda";
pub const GENERATOR_VERSION: &str = "0.1";

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Issue {
    /// `info` (kept, nothing lost) or `warning` (kept, but the model does
    /// not act on it, so a check or an export may differ from KiCad's).
    pub severity: String,
    pub what: String,
}

fn info(issues: &mut Vec<Issue>, what: String) {
    issues.push(Issue { severity: "info".into(), what });
}

fn warn(issues: &mut Vec<Issue>, what: String) {
    issues.push(Issue { severity: "warning".into(), what });
}

fn mm_atom(sx: &Sx, index: usize) -> Result<Nm, String> {
    let text = sx.atom(index).ok_or_else(|| format!("({} ...) has no value {}", sx.head().unwrap_or("?"), index))?;
    parse_mm(text).ok_or_else(|| format!("({} ...): '{}' is not a length", sx.head().unwrap_or("?"), text))
}

fn pt(sx: &Sx) -> Result<Pt, String> {
    Ok(Pt::new(mm_atom(sx, 0)?, mm_atom(sx, 1)?))
}

fn angle(sx: &Sx, index: usize) -> Result<Mdeg, String> {
    match sx.atom(index) {
        None => Ok(0),
        Some(text) => parse_deg(text).ok_or_else(|| format!("'{text}' is not an angle")),
    }
}

fn pt_sx(name: &str, p: Pt) -> Sx {
    list(name, vec![sym(&fmt_mm(p.x)), sym(&fmt_mm(p.y))])
}

fn raw(text: &str) -> Sx {
    Sx::parse(text).unwrap_or_else(|_| list("pp_unparsed", vec![q(text)]))
}

fn is_yes(sx: &Sx) -> bool {
    // `(hide yes)`; a bare `(hide)` also means yes.
    sx.atom(0).map(|a| a == "yes").unwrap_or(true)
}

// ---------------------------------------------------------------- text style

fn read_style(effects: &Sx) -> Result<(TextStyle, bool), String> {
    let mut style = TextStyle { size: (1_000_000, 1_000_000), thickness: 150_000, ..Default::default() };
    let mut hide = false;
    for item in effects.items() {
        match item.head() {
            Some("font") => {
                for f in item.items() {
                    match f.head() {
                        Some("size") => style.size = (mm_atom(f, 0)?, mm_atom(f, 1)?),
                        Some("thickness") => style.thickness = mm_atom(f, 0)?,
                        _ => style.font_unknown.push(f.to_compact()),
                    }
                }
            }
            Some("hide") => hide = is_yes(item),
            None if item.as_atom() == Some("hide") => hide = true,
            _ => style.effects_unknown.push(item.to_compact()),
        }
    }
    Ok((style, hide))
}

fn style_sx(style: &TextStyle) -> Sx {
    let mut font = vec![list("size", vec![sym(&fmt_mm(style.size.0)), sym(&fmt_mm(style.size.1))]), list("thickness", vec![sym(&fmt_mm(style.thickness))])];
    font.extend(style.font_unknown.iter().map(|u| raw(u)));
    let mut effects = vec![list("font", font)];
    effects.extend(style.effects_unknown.iter().map(|u| raw(u)));
    list("effects", effects)
}

// ------------------------------------------------------------------ graphics

fn read_graphic(sx: &Sx, prefix: &str, fp_rotation: Mdeg) -> Result<Graphic, String> {
    let head = sx.head().unwrap_or("");
    let kind_name = head.strip_prefix(prefix).ok_or("not a drawing")?;
    let mut g = Graphic::default();
    let mut start = None;
    let mut end = None;
    let mut mid = None;
    let mut center = None;
    let mut pts: Option<Vec<Pt>> = None;
    let mut at = Pt::default();
    let mut rotation: Mdeg = 0;
    let mut style = None;
    let mut hide = false;
    let mut have_layer = false;
    let text_atoms = if kind_name == "text" { if prefix == "fp_" { 2 } else { 1 } } else { 0 };
    for (i, item) in sx.items().iter().enumerate() {
        if i < text_atoms {
            if item.as_atom().is_none() {
                return Err("text item without its text".into());
            }
            continue;
        }
        match item.head() {
            Some("start") => start = Some(pt(item)?),
            Some("end") => end = Some(pt(item)?),
            Some("mid") => mid = Some(pt(item)?),
            Some("center") => center = Some(pt(item)?),
            Some("at") if kind_name == "text" => {
                at = pt(item)?;
                rotation = angle(item, 2)?;
            }
            Some("pts") => {
                let mut v = Vec::new();
                for p in item.items() {
                    if p.head() != Some("xy") {
                        return Err("a polygon with arcs is not modelled".into());
                    }
                    v.push(pt(p)?);
                }
                pts = Some(v);
            }
            Some("stroke") => {
                for s in item.items() {
                    match s.head() {
                        Some("width") => g.width = mm_atom(s, 0)?,
                        Some("type") => g.stroke = s.atom(0).unwrap_or("solid").to_string(),
                        _ => return Err("a stroke with more than width and type".into()),
                    }
                }
            }
            Some("width") => {
                g.width = mm_atom(item, 0)?;
                g.stroke = "solid".into();
            }
            Some("fill") => {
                if item.items().len() != 1 {
                    return Err("a fill with settings".into());
                }
                g.fill = item.atom(0).unwrap_or("").to_string();
            }
            Some("layer") => {
                if item.items().len() != 1 {
                    return Err("a layer with options (knockout)".into());
                }
                g.layer = item.atom(0).unwrap_or("").to_string();
                have_layer = true;
            }
            Some("uuid") => g.uuid = item.atom(0).unwrap_or("").to_string(),
            Some("effects") if kind_name == "text" => {
                let (s, h) = read_style(item)?;
                style = Some(s);
                hide |= h;
            }
            Some("hide") if kind_name == "text" => hide = is_yes(item),
            _ => g.unknown.push(item.to_compact()),
        }
    }
    if !have_layer {
        return Err("no layer".into());
    }
    let need = |v: Option<Pt>, what: &str| v.ok_or_else(|| format!("{head} without ({what} ...)"));
    g.kind = match kind_name {
        "line" => GraphicKind::Line { start: need(start, "start")?, end: need(end, "end")? },
        "rect" => GraphicKind::Rect { start: need(start, "start")?, end: need(end, "end")? },
        "circle" => GraphicKind::Circle { center: need(center, "center")?, end: need(end, "end")? },
        "arc" => GraphicKind::Arc { start: need(start, "start")?, mid: need(mid, "mid")?, end: need(end, "end")? },
        "poly" => GraphicKind::Poly { pts: pts.ok_or("polygon without points")? },
        "text" => GraphicKind::Text {
            role: if prefix == "fp_" { sx.atom(0).unwrap_or("user").to_string() } else { String::new() },
            text: sx.atom(text_atoms - 1).unwrap_or("").to_string(),
            at,
            rotation: norm_deg(rotation as i64 - fp_rotation as i64),
            style,
            hide,
        },
        other => return Err(format!("drawing kind '{other}' is not modelled")),
    };
    Ok(g)
}

fn graphic_sx(g: &Graphic, prefix: &str, fp_rotation: Mdeg) -> Sx {
    let stroke = || list("stroke", vec![list("width", vec![sym(&fmt_mm(g.width))]), list("type", vec![sym(if g.stroke.is_empty() { "solid" } else { &g.stroke })])]);
    let mut items: Vec<Sx> = Vec::new();
    let name;
    match &g.kind {
        GraphicKind::Line { start, end } => {
            name = "line";
            items.extend([pt_sx("start", *start), pt_sx("end", *end), stroke()]);
        }
        GraphicKind::Rect { start, end } => {
            name = "rect";
            items.extend([pt_sx("start", *start), pt_sx("end", *end), stroke()]);
        }
        GraphicKind::Circle { center, end } => {
            name = "circle";
            items.extend([pt_sx("center", *center), pt_sx("end", *end), stroke()]);
        }
        GraphicKind::Arc { start, mid, end } => {
            name = "arc";
            items.extend([pt_sx("start", *start), pt_sx("mid", *mid), pt_sx("end", *end), stroke()]);
        }
        GraphicKind::Poly { pts } => {
            name = "poly";
            items.push(list("pts", pts.iter().map(|p| pt_sx("xy", *p)).collect()));
            items.push(stroke());
        }
        GraphicKind::Text { role, text, at, rotation, style, hide } => {
            let mut v: Vec<Sx> = Vec::new();
            if prefix == "fp_" {
                v.push(sym(if role.is_empty() { "user" } else { role }));
            }
            v.push(q(text));
            v.push(list("at", vec![sym(&fmt_mm(at.x)), sym(&fmt_mm(at.y)), sym(&fmt_deg(norm_deg(*rotation as i64 + fp_rotation as i64)))]));
            v.extend(g.unknown.iter().map(|u| raw(u)));
            v.push(list("layer", vec![q(&g.layer)]));
            if *hide {
                v.push(list("hide", vec![sym("yes")]));
            }
            if !g.uuid.is_empty() {
                v.push(list("uuid", vec![q(&g.uuid)]));
            }
            if let Some(s) = style {
                v.push(style_sx(s));
            }
            return list(&format!("{prefix}text"), v);
        }
    }
    if !g.fill.is_empty() {
        items.push(list("fill", vec![sym(&g.fill)]));
    }
    items.push(list("layer", vec![q(&g.layer)]));
    items.extend(g.unknown.iter().map(|u| raw(u)));
    if !g.uuid.is_empty() {
        items.push(list("uuid", vec![q(&g.uuid)]));
    }
    list(&format!("{prefix}{name}"), items)
}

// ---------------------------------------------------------------------- pads

/// What a board file says about a pad beyond its geometry.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct PadLink {
    pub net: Option<String>,
    pub net_code: Option<i64>,
    pub pin_function: String,
    pub pin_type: String,
}

fn read_pad(sx: &Sx, fp_rotation: Mdeg) -> Result<(Pad, PadLink), String> {
    let mut pad = Pad { number: sx.atom(0).ok_or("pad without a number")?.to_string(), ..Default::default() };
    pad.kind = match sx.atom(1) {
        Some("smd") => PadKind::Smd,
        Some("thru_hole") => PadKind::ThruHole,
        Some("np_thru_hole") => PadKind::NpThruHole,
        Some("connect") => PadKind::Connect,
        other => return Err(format!("pad type {other:?}")),
    };
    pad.shape = match sx.atom(2) {
        Some("circle") => PadShape::Circle,
        Some("rect") => PadShape::Rect,
        Some("oval") => PadShape::Oval,
        Some("roundrect") => PadShape::Roundrect,
        Some("trapezoid") => PadShape::Trapezoid,
        Some("custom") => PadShape::Custom,
        other => return Err(format!("pad shape {other:?}")),
    };
    let mut link = PadLink::default();
    let mut have = (false, false);
    for item in sx.items().iter().skip(3) {
        match item.head() {
            Some("at") => {
                pad.at = pt(item)?;
                pad.rotation = norm_deg(angle(item, 2)? as i64 - fp_rotation as i64);
                have.0 = true;
            }
            Some("size") => {
                pad.size = (mm_atom(item, 0)?, mm_atom(item, 1)?);
                have.1 = true;
            }
            Some("drill") => {
                let mut d = Drill::default();
                let mut numbers = Vec::new();
                for part in item.items() {
                    match part {
                        Sx::Atom { text, .. } if text == "oval" => d.oval = true,
                        Sx::Atom { text, .. } => numbers.push(parse_mm(text).ok_or_else(|| format!("drill '{text}'"))?),
                        other if other.head() == Some("offset") => d.offset = pt(other)?,
                        _ => return Err("drill with unknown settings".into()),
                    }
                }
                match numbers.as_slice() {
                    [] => {}
                    [w] => (d.w, d.h) = (*w, *w),
                    [w, h] => (d.w, d.h) = (*w, *h),
                    _ => return Err("drill with more than two sizes".into()),
                }
                pad.drill = Some(d);
            }
            Some("layers") => pad.layers = item.items().iter().filter_map(|a| a.as_atom()).map(str::to_string).collect(),
            Some("roundrect_rratio") => {
                pad.roundrect_ppm = pp_eda_core::units::parse_decimal(item.atom(0).unwrap_or(""), 6).and_then(|v| u32::try_from(v).ok()).ok_or("roundrect_rratio")?;
            }
            Some("solder_mask_margin") => pad.solder_mask_margin = Some(mm_atom(item, 0)?),
            Some("net") => match item.items() {
                [Sx::Atom { text, quoted: true }] => link.net = Some(text.clone()),
                [Sx::Atom { text, quoted: false }] => link.net_code = Some(text.parse().map_err(|_| "net code")?),
                [Sx::Atom { text: code, .. }, Sx::Atom { text: name, .. }] => {
                    link.net_code = code.parse().ok();
                    link.net = Some(name.clone());
                }
                _ => return Err("net reference".into()),
            },
            Some("pinfunction") => link.pin_function = item.atom(0).unwrap_or("").to_string(),
            Some("pintype") => link.pin_type = item.atom(0).unwrap_or("").to_string(),
            Some("uuid") => pad.uuid = item.atom(0).unwrap_or("").to_string(),
            _ => pad.unknown.push(item.to_compact()),
        }
    }
    if !have.0 || !have.1 {
        return Err("pad without position or size".into());
    }
    Ok((pad, link))
}

fn pad_sx(pad: &Pad, fp_rotation: Mdeg, link: Option<&PadLink>) -> Sx {
    let kind = match pad.kind {
        PadKind::Smd => "smd",
        PadKind::ThruHole => "thru_hole",
        PadKind::NpThruHole => "np_thru_hole",
        PadKind::Connect => "connect",
    };
    let shape = match pad.shape {
        PadShape::Circle => "circle",
        PadShape::Rect => "rect",
        PadShape::Oval => "oval",
        PadShape::Roundrect => "roundrect",
        PadShape::Trapezoid => "trapezoid",
        PadShape::Custom => "custom",
    };
    let mut items = vec![q(&pad.number), sym(kind), sym(shape)];
    let rotation = norm_deg(pad.rotation as i64 + fp_rotation as i64);
    let mut at = vec![sym(&fmt_mm(pad.at.x)), sym(&fmt_mm(pad.at.y))];
    if rotation != 0 {
        at.push(sym(&fmt_deg(rotation)));
    }
    items.push(list("at", at));
    items.push(list("size", vec![sym(&fmt_mm(pad.size.0)), sym(&fmt_mm(pad.size.1))]));
    if let Some(d) = &pad.drill {
        let mut v = Vec::new();
        if d.oval {
            v.push(sym("oval"));
        }
        if d.w != 0 || d.h != 0 {
            v.push(sym(&fmt_mm(d.w)));
            if d.oval || d.h != d.w {
                v.push(sym(&fmt_mm(d.h)));
            }
        }
        if d.offset != Pt::default() {
            v.push(pt_sx("offset", d.offset));
        }
        items.push(list("drill", v));
    }
    items.push(list("layers", pad.layers.iter().map(|l| q(l)).collect()));
    if pad.shape == PadShape::Roundrect || pad.roundrect_ppm != 0 {
        items.push(list("roundrect_rratio", vec![sym(&pp_eda_core::units::format_decimal(pad.roundrect_ppm as i64, 6))]));
    }
    if let Some(m) = pad.solder_mask_margin {
        items.push(list("solder_mask_margin", vec![sym(&fmt_mm(m))]));
    }
    items.extend(pad.unknown.iter().map(|u| raw(u)));
    if let Some(link) = link {
        if let Some(net) = &link.net {
            items.push(list("net", vec![q(net)]));
        }
        if !link.pin_function.is_empty() {
            items.push(list("pinfunction", vec![q(&link.pin_function)]));
        }
        if !link.pin_type.is_empty() {
            items.push(list("pintype", vec![q(&link.pin_type)]));
        }
    }
    if !pad.uuid.is_empty() {
        items.push(list("uuid", vec![q(&pad.uuid)]));
    }
    list("pad", items)
}

// ---------------------------------------------------------------- properties

fn read_property(sx: &Sx, fp_rotation: Mdeg) -> Result<Property, String> {
    let (Some(Sx::Atom { text: key, quoted: true }), Some(Sx::Atom { text: value, quoted: true })) = (sx.items().first(), sx.items().get(1)) else {
        return Err("a short property".into());
    };
    let mut p = Property { key: key.clone(), value: value.clone(), ..Default::default() };
    let mut have_at = false;
    for item in sx.items().iter().skip(2) {
        match item.head() {
            Some("at") => {
                p.at = pt(item)?;
                p.rotation = norm_deg(angle(item, 2)? as i64 - fp_rotation as i64);
                have_at = true;
            }
            Some("layer") => {
                if item.items().len() != 1 {
                    return Err("a layer with options".into());
                }
                p.layer = item.atom(0).unwrap_or("").to_string();
            }
            Some("hide") => p.hide = is_yes(item),
            Some("uuid") => p.uuid = item.atom(0).unwrap_or("").to_string(),
            Some("effects") => {
                let (style, hide) = read_style(item)?;
                p.style = Some(style);
                p.hide |= hide;
            }
            _ => p.unknown.push(item.to_compact()),
        }
    }
    if !have_at {
        return Err("a property without a position".into());
    }
    Ok(p)
}

fn property_sx(p: &Property, value: &str, fp_rotation: Mdeg) -> Sx {
    let mut items = vec![q(&p.key), q(value)];
    items.push(list("at", vec![sym(&fmt_mm(p.at.x)), sym(&fmt_mm(p.at.y)), sym(&fmt_deg(norm_deg(p.rotation as i64 + fp_rotation as i64)))]));
    items.extend(p.unknown.iter().map(|u| raw(u)));
    items.push(list("layer", vec![q(&p.layer)]));
    if p.hide {
        items.push(list("hide", vec![sym("yes")]));
    }
    if !p.uuid.is_empty() {
        items.push(list("uuid", vec![q(&p.uuid)]));
    }
    if let Some(style) = &p.style {
        items.push(style_sx(style));
    }
    list("property", items)
}

// ---------------------------------------------------------------- footprints

/// A footprint as read, with what a board file adds to it.
#[derive(Clone, Debug, Default)]
pub struct FootprintRead {
    pub footprint: Footprint,
    pub at: Option<Pt>,
    pub rotation: Mdeg,
    pub uuid: String,
    /// One per pad, in pad order.
    pub links: Vec<PadLink>,
    pub version: Option<u32>,
}

const AFTER_PADS: [&str; 5] = ["embedded_fonts", "model", "zone", "group", "embedded_files"];

fn read_footprint(sx: &Sx, in_board: bool, issues: &mut Vec<Issue>) -> Result<FootprintRead, String> {
    if !matches!(sx.head(), Some("footprint") | Some("module")) {
        return Err("not a footprint".into());
    }
    let mut out = FootprintRead::default();
    let fp = &mut out.footprint;
    fp.name = sx.atom(0).ok_or("footprint without a name")?.to_string();
    if let Some(at) = sx.child("at") {
        out.at = Some(pt(at)?);
        out.rotation = angle(at, 2)?;
    }
    let rot = if in_board { out.rotation } else { 0 };
    let label = fp.name.clone();
    for item in sx.items().iter().skip(1) {
        let keep = |fp: &mut Footprint, why: Option<String>, issues: &mut Vec<Issue>| {
            if let Some(why) = why {
                warn(issues, format!("footprint {label}: ({} ...) kept as text: {why}", item.head().unwrap_or("?")));
            }
            fp.unknown.push(item.to_compact());
        };
        match item.head() {
            Some("version") => out.version = item.atom(0).and_then(|v| v.parse().ok()),
            Some("generator") | Some("generator_version") => {}
            Some("layer") => fp.layer = item.atom(0).unwrap_or("").to_string(),
            Some("at") => {}
            Some("uuid") => out.uuid = item.atom(0).unwrap_or("").to_string(),
            Some("descr") => fp.descr = item.atom(0).unwrap_or("").to_string(),
            Some("tags") => fp.tags = item.atom(0).unwrap_or("").to_string(),
            Some("attr") => fp.attr = item.items().iter().filter_map(|a| a.as_atom()).map(str::to_string).collect(),
            Some("property") => match read_property(item, rot) {
                Ok(p) => fp.properties.push(p),
                Err(_) => keep(fp, None, issues),
            },
            Some("pad") => match read_pad(item, rot) {
                Ok((pad, link)) => {
                    if matches!(pad.shape, PadShape::Custom | PadShape::Trapezoid) {
                        warn(issues, format!("footprint {label}: pad {} is a {:?} pad; checks and exports use its anchor rectangle", pad.number, pad.shape));
                    }
                    fp.pads.push(pad);
                    out.links.push(link);
                }
                Err(why) => keep(fp, Some(why), issues),
            },
            Some(h) if h.starts_with("fp_") => match read_graphic(item, "fp_", rot) {
                Ok(g) => fp.graphics.push(g),
                Err(why) => keep(fp, Some(why), issues),
            },
            _ => keep(fp, None, issues),
        }
    }
    if fp.layer.is_empty() {
        fp.layer = F_CU.into();
    }
    Ok(out)
}

struct BoardFootprint<'a> {
    placement: &'a Placement,
    uuid: &'a str,
    component: &'a Component,
    links: Vec<PadLink>,
}

fn footprint_sx(fp: &Footprint, board: Option<&BoardFootprint>) -> Sx {
    let rot = board.map(|b| b.placement.rotation).unwrap_or(0);
    let mut items = vec![q(&fp.name)];
    if board.is_none() {
        items.push(list("version", vec![sym(&PINNED_VERSION.to_string())]));
        items.push(list("generator", vec![q(GENERATOR)]));
        items.push(list("generator_version", vec![q(GENERATOR_VERSION)]));
    }
    items.push(list("layer", vec![q(&fp.layer)]));
    if let Some(b) = board {
        if !b.uuid.is_empty() {
            items.push(list("uuid", vec![q(b.uuid)]));
        }
        let mut at = vec![sym(&fmt_mm(b.placement.at.x)), sym(&fmt_mm(b.placement.at.y))];
        if rot != 0 {
            at.push(sym(&fmt_deg(rot)));
        }
        items.push(list("at", at));
    }
    if !fp.descr.is_empty() {
        items.push(list("descr", vec![q(&fp.descr)]));
    }
    if !fp.tags.is_empty() {
        items.push(list("tags", vec![q(&fp.tags)]));
    }
    for p in &fp.properties {
        let value = match board {
            Some(b) => field_value(b.component, &p.key).unwrap_or_else(|| p.value.clone()),
            None => p.value.clone(),
        };
        items.push(property_sx(p, &value, rot));
    }
    let (late, early): (Vec<&String>, Vec<&String>) = fp.unknown.iter().partition(|u| AFTER_PADS.iter().any(|h| u.starts_with(&format!("({h} ")) || u.as_str() == format!("({h})")));
    if !fp.attr.is_empty() {
        items.push(list("attr", fp.attr.iter().map(|a| sym(a)).collect()));
    }
    items.extend(early.iter().map(|u| raw(u)));
    items.extend(fp.graphics.iter().map(|g| graphic_sx(g, "fp_", rot)));
    for (i, pad) in fp.pads.iter().enumerate() {
        items.push(pad_sx(pad, rot, board.and_then(|b| b.links.get(i))));
    }
    items.extend(late.iter().map(|u| raw(u)));
    list("footprint", items)
}

/// Read a `.kicad_mod` file.
pub fn read_footprint_file(text: &str) -> Result<(Footprint, Vec<Issue>), String> {
    let sx = Sx::parse(text)?;
    let mut issues = Vec::new();
    let read = read_footprint(&sx, false, &mut issues)?;
    note_version(read.version, "footprint", &mut issues);
    for u in &read.footprint.unknown {
        info(&mut issues, format!("kept as text: {}", head_of(u)));
    }
    Ok((read.footprint, issues))
}

/// Write a `.kicad_mod` file in the pinned dialect.
pub fn write_footprint_file(fp: &Footprint) -> String {
    footprint_sx(fp, None).to_pretty()
}

fn head_of(compact: &str) -> String {
    let end = compact.find([' ', ')']).unwrap_or(compact.len());
    format!("{})", &compact[..end.min(compact.len())]).replace("))", ")")
}

fn note_version(version: Option<u32>, what: &str, issues: &mut Vec<Issue>) {
    match version {
        Some(v) if v > PINNED_VERSION => warn(issues, format!("{what} format {v} is newer than the pinned dialect {PINNED_VERSION}; read as far as understood")),
        Some(v) if v < OLDEST_VERSION => warn(issues, format!("{what} format {v} is older than {OLDEST_VERSION}; run `kicad-cli pcb upgrade` first for a faithful read")),
        Some(_) => {}
        None => warn(issues, format!("{what} has no format version")),
    }
}

// --------------------------------------------------------------------- board

/// Component fields that travel as footprint properties.
const FIELD_KEYS: [&str; 7] = ["Reference", "Value", "Description", "MPN", "Manufacturer", "LCSC", "PP_Kind"];
const SOURCE_KEY: &str = "PP_Source";
const FAB_PREFIX: &str = "FabPart:";
const ID_COMMENT: &str = "pp-design-id: ";

fn field_value(c: &Component, key: &str) -> Option<String> {
    Some(match key {
        "Reference" => c.reference.clone(),
        "Value" => c.value.clone(),
        "Description" => c.description.clone(),
        "MPN" => c.mpn.clone(),
        "Manufacturer" => c.manufacturer.clone(),
        "LCSC" => c.fab_parts.get("jlcpcb").cloned().unwrap_or_default(),
        "PP_Kind" => c.kind.clone(),
        SOURCE_KEY => c.source.clone(),
        k if k.starts_with(FAB_PREFIX) => c.fab_parts.get(&k[FAB_PREFIX.len()..]).cloned().unwrap_or_default(),
        _ => return None,
    })
}

fn default_header() -> Vec<String> {
    let layers = "(layers (0 \"F.Cu\" signal) (2 \"B.Cu\" signal) (9 \"F.Adhes\" user \"F.Adhesive\") (11 \"B.Adhes\" user \"B.Adhesive\") (13 \"F.Paste\" user) (15 \"B.Paste\" user) (5 \"F.SilkS\" user \"F.Silkscreen\") (7 \"B.SilkS\" user \"B.Silkscreen\") (1 \"F.Mask\" user) (3 \"B.Mask\" user) (17 \"Dwgs.User\" user \"User.Drawings\") (19 \"Cmts.User\" user \"User.Comments\") (21 \"Eco1.User\" user \"User.Eco1\") (23 \"Eco2.User\" user \"User.Eco2\") (25 \"Edge.Cuts\" user) (27 \"Margin\" user) (31 \"F.CrtYd\" user \"F.Courtyard\") (29 \"B.CrtYd\" user \"B.Courtyard\") (35 \"F.Fab\" user) (33 \"B.Fab\" user))";
    let setup = "(setup (pad_to_mask_clearance 0) (allow_soldermask_bridges_in_footprints no) (tenting (front yes) (back yes)))";
    vec!["(general (thickness 1.6) (legacy_teardrops no))".into(), "(paper \"A4\")".into(), "(title_block)".into(), layers.into(), setup.into()]
}

/// Make the design carry everything a board file holds, so that reading
/// back what `write_board` wrote gives an equal design: the file header,
/// the title block with the design's name and id, one property per
/// component field, identifiers. Idempotent; `write_board` applies it to a
/// copy, so calling it is only needed before comparing.
pub fn prepare(design: &mut Design) {
    design.normalize();
    let b = &mut design.board;
    if b.header.is_empty() {
        b.header = default_header();
    }
    // general: thickness follows the model.
    let thickness = b.thickness;
    let mut have_title = false;
    for h in b.header.iter_mut() {
        let Ok(Sx::List(mut items)) = Sx::parse(h) else { continue };
        match items.first().and_then(|a| a.as_atom()) {
            Some("general") => {
                let t = list("thickness", vec![sym(&fmt_mm(thickness))]);
                match items.iter().position(|i| i.head() == Some("thickness")) {
                    Some(i) => items[i] = t,
                    None => items.insert(1, t),
                }
            }
            Some("title_block") => {
                have_title = true;
                let title = list("title", vec![q(&design.name)]);
                match items.iter().position(|i| i.head() == Some("title")) {
                    Some(i) => items[i] = title,
                    None => items.insert(1, title),
                }
                let comment = |n: &str| list("comment", vec![sym(n), q(&format!("{ID_COMMENT}{}", design.id))]);
                match items.iter().position(|i| i.head() == Some("comment") && i.atom(1).map(|t| t.starts_with(ID_COMMENT)).unwrap_or(false)) {
                    Some(i) => {
                        let n = items[i].atom(0).unwrap_or("9").to_string();
                        items[i] = comment(&n);
                    }
                    None => {
                        let used: Vec<String> = items.iter().filter(|i| i.head() == Some("comment")).filter_map(|i| i.atom(0).map(str::to_string)).collect();
                        let n = (1..=9).map(|n| n.to_string()).find(|n| !used.contains(n)).unwrap_or_else(|| "9".into());
                        items.push(comment(&n));
                    }
                }
            }
            _ => continue,
        }
        *h = Sx::List(items).to_compact();
    }
    if !have_title {
        let at = b.header.iter().position(|h| h.starts_with("(layers")).unwrap_or(b.header.len());
        b.header.insert(at, list("title_block", vec![list("title", vec![q(&design.name)]), list("comment", vec![sym("1"), q(&format!("{ID_COMMENT}{}", design.id))])]).to_compact());
    }
    for c in &mut design.components {
        let cid = c.id.clone();
        let mut wanted: Vec<String> = FIELD_KEYS.iter().map(|k| k.to_string()).collect();
        wanted.push(SOURCE_KEY.to_string());
        wanted.extend(c.fab_parts.keys().filter(|k| k.as_str() != "jlcpcb").map(|k| format!("{FAB_PREFIX}{k}")));
        let values: Vec<(String, String)> = wanted.iter().map(|k| (k.clone(), field_value(c, k).unwrap_or_default())).collect();
        let dnp = c.dnp;
        let Some(fp) = &mut c.footprint else { continue };
        fp.attr.retain(|a| a != "dnp");
        if dnp {
            fp.attr.push("dnp".into());
        }
        for (key, value) in values {
            match fp.properties.iter_mut().find(|p| p.key == key) {
                Some(p) => p.value = value,
                None if value.is_empty() => {}
                None => {
                    let visible = key == "Reference" || key == "Value";
                    fp.properties.push(Property {
                        uuid: pp_eda_core::ids::uuid_from(&[&cid, "property", &key]),
                        key,
                        value,
                        layer: if visible { F_SILK.into() } else { F_FAB.into() },
                        hide: !visible,
                        style: Some(TextStyle { size: (1_000_000, 1_000_000), thickness: 150_000, ..Default::default() }),
                        ..Default::default()
                    });
                }
            }
        }
    }
}

fn track_sx(t: &Track) -> Sx {
    let mut items = vec![pt_sx("start", t.start), pt_sx("end", t.end), list("width", vec![sym(&fmt_mm(t.width))]), list("layer", vec![q(&t.layer)])];
    items.extend(t.unknown.iter().map(|u| raw(u)));
    if !t.net.is_empty() {
        items.push(list("net", vec![q(&t.net)]));
    }
    if !t.uuid.is_empty() {
        items.push(list("uuid", vec![q(&t.uuid)]));
    }
    list("segment", items)
}

fn via_sx(v: &Via) -> Sx {
    let mut items = vec![pt_sx("at", v.at), list("size", vec![sym(&fmt_mm(v.diameter))]), list("drill", vec![sym(&fmt_mm(v.drill))]), list("layers", v.layers.iter().map(|l| q(l)).collect())];
    items.extend(v.unknown.iter().map(|u| raw(u)));
    if !v.net.is_empty() {
        items.push(list("net", vec![q(&v.net)]));
    }
    if !v.uuid.is_empty() {
        items.push(list("uuid", vec![q(&v.uuid)]));
    }
    list("via", items)
}

fn zone_sx(z: &Zone) -> Sx {
    if !z.raw.is_empty() {
        if let Ok(Sx::List(mut items)) = Sx::parse(&z.raw) {
            // The pinned dialect names the net; drop a numeric reference.
            items.retain(|i| !matches!(i.head(), Some("net") | Some("net_name")));
            if !z.net.is_empty() {
                items.insert(1, list("net", vec![q(&z.net)]));
            }
            return Sx::List(items);
        }
    }
    let mut items = Vec::new();
    if !z.net.is_empty() {
        items.push(list("net", vec![q(&z.net)]));
    }
    match z.layers.as_slice() {
        [one] => items.push(list("layer", vec![q(one)])),
        many => items.push(list("layers", many.iter().map(|l| q(l)).collect())),
    }
    if !z.uuid.is_empty() {
        items.push(list("uuid", vec![q(&z.uuid)]));
    }
    if !z.name.is_empty() {
        items.push(list("name", vec![q(&z.name)]));
    }
    items.push(list("hatch", vec![sym("edge"), sym("0.5")]));
    if z.priority != 0 {
        items.push(list("priority", vec![sym(&z.priority.to_string())]));
    }
    items.push(list("connect_pads", vec![list("clearance", vec![sym(&fmt_mm(z.clearance))])]));
    items.push(list("min_thickness", vec![sym(&fmt_mm(z.min_thickness))]));
    items.push(list("fill", vec![list("thermal_gap", vec![sym("0.5")]), list("thermal_bridge_width", vec![sym("0.5")])]));
    items.push(list("polygon", vec![list("pts", z.polygon.iter().map(|p| pt_sx("xy", *p)).collect())]));
    list("zone", items)
}

fn read_zone(sx: &Sx, codes: &BTreeMap<i64, String>) -> Result<Zone, String> {
    let mut z = Zone { raw: sx.to_compact(), ..Default::default() };
    for item in sx.items() {
        match item.head() {
            Some("net") => match item.items() {
                [Sx::Atom { text, quoted: true }] => z.net = text.clone(),
                [Sx::Atom { text, quoted: false }] => {
                    let code: i64 = text.parse().map_err(|_| "zone net code")?;
                    z.net = codes.get(&code).cloned().unwrap_or_default();
                }
                _ => {}
            },
            Some("net_name") => {
                if z.net.is_empty() {
                    z.net = item.atom(0).unwrap_or("").to_string();
                }
            }
            Some("layer") | Some("layers") => z.layers = item.items().iter().filter_map(|a| a.as_atom()).map(str::to_string).collect(),
            Some("name") => z.name = item.atom(0).unwrap_or("").to_string(),
            Some("priority") => z.priority = item.atom(0).and_then(|v| v.parse().ok()).unwrap_or(0),
            Some("uuid") => z.uuid = item.atom(0).unwrap_or("").to_string(),
            Some("min_thickness") => z.min_thickness = mm_atom(item, 0)?,
            Some("connect_pads") => {
                if let Some(c) = item.child("clearance") {
                    z.clearance = mm_atom(c, 0)?;
                }
            }
            Some("polygon") if z.polygon.is_empty() => {
                if let Some(pts) = item.child("pts") {
                    for p in pts.children("xy") {
                        z.polygon.push(pt(p)?);
                    }
                }
            }
            _ => {}
        }
    }
    Ok(z)
}

/// Join edge segments into closed loops. `None` if any segment is left
/// over or a loop does not close.
fn chain_loops(segments: &[(Pt, Pt)]) -> Option<Vec<Vec<Pt>>> {
    let mut used = vec![false; segments.len()];
    let mut loops = Vec::new();
    for first in 0..segments.len() {
        if used[first] {
            continue;
        }
        used[first] = true;
        let origin = segments[first].0;
        let mut ring = vec![origin];
        let mut here = segments[first].1;
        while here != origin {
            ring.push(here);
            let next = (0..segments.len()).find(|&i| !used[i] && (segments[i].0 == here || segments[i].1 == here))?;
            used[next] = true;
            here = if segments[next].0 == here { segments[next].1 } else { segments[next].0 };
        }
        if ring.len() < 3 {
            return None;
        }
        loops.push(ring);
    }
    Some(loops)
}

/// Read a `.kicad_pcb` file into a design. Net classes live in the
/// project file: see `kicad_pro`.
pub fn read_board(text: &str) -> Result<(Design, Vec<Issue>), String> {
    let root = Sx::parse(text)?;
    if root.head() != Some("kicad_pcb") {
        return Err("not a KiCad board: the file does not start with (kicad_pcb".into());
    }
    let mut issues = Vec::new();
    let mut design = Design { schema: SCHEMA, ..Design::default() };
    design.board.thickness = 1_600_000;
    let version = root.child("version").and_then(|v| v.atom(0)).and_then(|v| v.parse::<u32>().ok());
    note_version(version, "board", &mut issues);

    let mut codes: BTreeMap<i64, String> = BTreeMap::new();
    for net in root.children("net") {
        if let (Some(code), Some(name)) = (net.atom(0).and_then(|c| c.parse::<i64>().ok()), net.atom(1)) {
            codes.insert(code, name.to_string());
        }
    }
    let net_name = |link_net: &Option<String>, code: Option<i64>| -> String {
        match (link_net, code) {
            (Some(n), _) => n.clone(),
            (None, Some(c)) => codes.get(&c).cloned().unwrap_or_default(),
            _ => String::new(),
        }
    };
    let track_net = |sx: &Sx| -> Result<String, String> {
        match sx.child("net").map(|n| n.items()) {
            None => Ok(String::new()),
            Some([Sx::Atom { text, quoted: true }]) => Ok(text.clone()),
            Some([Sx::Atom { text, quoted: false }]) => Ok(codes.get(&text.parse::<i64>().map_err(|_| "net code")?).cloned().unwrap_or_default()),
            Some(_) => Err("net reference".into()),
        }
    };

    let mut nets: BTreeMap<String, Vec<Node>> = BTreeMap::new();
    for name in codes.values().filter(|n| !n.is_empty()) {
        nets.entry(name.clone()).or_default();
    }
    let mut edge: Vec<(Pt, Pt)> = Vec::new();
    let mut edge_items: Vec<Graphic> = Vec::new();
    let mut edge_curved = false;
    let mut kept: BTreeMap<String, usize> = BTreeMap::new();
    let mut seen_body = false;

    for item in root.items() {
        let head = item.head().unwrap_or("");
        match head {
            "version" | "generator" | "generator_version" | "net" => {}
            "general" => {
                if let Some(t) = item.child("thickness") {
                    design.board.thickness = mm_atom(t, 0)?;
                }
                design.board.header.push(item.to_compact());
            }
            "title_block" => {
                if let Some(t) = item.child("title").and_then(|t| t.atom(0)) {
                    design.name = t.to_string();
                }
                for c in item.children("comment") {
                    if let Some(id) = c.atom(1).and_then(|t| t.strip_prefix(ID_COMMENT)) {
                        design.id = id.to_string();
                    }
                }
                design.board.header.push(item.to_compact());
            }
            "paper" | "layers" | "setup" | "property" if !seen_body => {
                if head == "layers" {
                    let copper = item.items().iter().filter(|l| l.atom(1) == Some("signal") || l.atom(1) == Some("power") || l.atom(1) == Some("mixed") || l.atom(1) == Some("jumper")).count();
                    if copper != 2 {
                        warn(&mut issues, format!("the board has {copper} copper layers; this stage checks and exports two (F.Cu, B.Cu)"));
                    }
                }
                design.board.header.push(item.to_compact());
            }
            "footprint" | "module" => {
                seen_body = true;
                let mut fp_issues = Vec::new();
                let read = match read_footprint(item, true, &mut fp_issues) {
                    Ok(r) => r,
                    Err(why) => {
                        warn(&mut issues, format!("a footprint kept as text: {why}"));
                        design.board.unknown.push(item.to_compact());
                        continue;
                    }
                };
                issues.extend(fp_issues);
                let fp = read.footprint;
                let prop = |key: &str| fp.properties.iter().find(|p| p.key == key).map(|p| p.value.clone()).unwrap_or_default();
                let mut c = Component {
                    reference: prop("Reference"),
                    id: read.uuid.clone(),
                    value: prop("Value"),
                    kind: prop("PP_Kind"),
                    description: prop("Description"),
                    manufacturer: prop("Manufacturer"),
                    mpn: prop("MPN"),
                    source: prop(SOURCE_KEY),
                    dnp: fp.attr.iter().any(|a| a == "dnp"),
                    ..Default::default()
                };
                if !prop("LCSC").is_empty() {
                    c.fab_parts.insert("jlcpcb".into(), prop("LCSC"));
                }
                for p in fp.properties.iter().filter(|p| p.key.starts_with(FAB_PREFIX) && !p.value.is_empty()) {
                    c.fab_parts.insert(p.key[FAB_PREFIX.len()..].to_string(), p.value.clone());
                }
                if c.reference.is_empty() {
                    c.reference = format!("?{}", design.components.len() + 1);
                    warn(&mut issues, format!("a {} footprint has no reference; called {}", fp.name, c.reference));
                }
                if design.components.iter().any(|o| o.reference == c.reference) {
                    let renamed = format!("{}?{}", c.reference, design.components.len() + 1);
                    warn(&mut issues, format!("two footprints are called {}; the second is read as {renamed}", c.reference));
                    c.reference = renamed;
                }
                for (pad, link) in fp.pads.iter().zip(&read.links) {
                    if !c.pins.iter().any(|p| p.number == pad.number) && !(pad.number.is_empty()) {
                        let (base, no_connect) = match link.pin_type.strip_suffix("+no_connect") {
                            Some(base) => (base, true),
                            None => (link.pin_type.as_str(), false),
                        };
                        let etype = if base.is_empty() {
                            PinType::Unspecified
                        } else {
                            PinType::parse(base).unwrap_or_else(|| {
                                warn(&mut issues, format!("{}.{}: pin type '{}' read as unspecified", c.reference, pad.number, link.pin_type));
                                PinType::Unspecified
                            })
                        };
                        c.pins.push(Pin { number: pad.number.clone(), name: link.pin_function.clone(), etype, no_connect });
                    }
                    let name = net_name(&link.net, link.net_code);
                    if !name.is_empty() && !pad.number.is_empty() {
                        let nodes = nets.entry(name).or_default();
                        let node = Node { reference: c.reference.clone(), pin: pad.number.clone() };
                        if !nodes.contains(&node) {
                            nodes.push(node);
                        }
                    }
                }
                c.placement = Some(Placement { at: read.at.unwrap_or_default(), rotation: norm_deg(read.rotation as i64), side: if fp.layer == B_CU { Side::Back } else { Side::Front } });
                c.footprint = Some(fp);
                design.components.push(c);
            }
            "segment" => {
                seen_body = true;
                let parsed = (|| -> Result<Track, String> {
                    let mut t = Track { net: track_net(item)?, ..Default::default() };
                    for part in item.items() {
                        match part.head() {
                            Some("start") => t.start = pt(part)?,
                            Some("end") => t.end = pt(part)?,
                            Some("width") => t.width = mm_atom(part, 0)?,
                            Some("layer") => t.layer = part.atom(0).unwrap_or("").to_string(),
                            Some("net") => {}
                            Some("uuid") => t.uuid = part.atom(0).unwrap_or("").to_string(),
                            _ => t.unknown.push(part.to_compact()),
                        }
                    }
                    Ok(t)
                })();
                match parsed {
                    Ok(t) => {
                        if !t.net.is_empty() {
                            nets.entry(t.net.clone()).or_default();
                        }
                        design.board.tracks.push(t);
                    }
                    Err(why) => {
                        warn(&mut issues, format!("a segment kept as text: {why}"));
                        design.board.unknown.push(item.to_compact());
                    }
                }
            }
            "via" => {
                seen_body = true;
                let parsed = (|| -> Result<Via, String> {
                    let mut v = Via { net: track_net(item)?, ..Default::default() };
                    for part in item.items() {
                        match part.head() {
                            Some("at") => v.at = pt(part)?,
                            Some("size") => v.diameter = mm_atom(part, 0)?,
                            Some("drill") => v.drill = mm_atom(part, 0)?,
                            Some("layers") => v.layers = part.items().iter().filter_map(|a| a.as_atom()).map(str::to_string).collect(),
                            Some("net") => {}
                            Some("uuid") => v.uuid = part.atom(0).unwrap_or("").to_string(),
                            None => return Err(format!("a {} via is not modelled", part.as_atom().unwrap_or("?"))),
                            _ => v.unknown.push(part.to_compact()),
                        }
                    }
                    Ok(v)
                })();
                match parsed {
                    Ok(v) => {
                        if !v.net.is_empty() {
                            nets.entry(v.net.clone()).or_default();
                        }
                        design.board.vias.push(v);
                    }
                    Err(why) => {
                        warn(&mut issues, format!("a via kept as text: {why}"));
                        design.board.unknown.push(item.to_compact());
                    }
                }
            }
            "zone" => {
                seen_body = true;
                match read_zone(item, &codes) {
                    Ok(z) => {
                        if !z.net.is_empty() {
                            nets.entry(z.net.clone()).or_default();
                        }
                        design.board.zones.push(z);
                    }
                    Err(why) => {
                        warn(&mut issues, format!("a zone kept as text: {why}"));
                        design.board.unknown.push(item.to_compact());
                    }
                }
            }
            h if h.starts_with("gr_") => {
                seen_body = true;
                match read_graphic(item, "gr_", 0) {
                    Ok(g) if g.layer == EDGE_CUTS => {
                        match &g.kind {
                            GraphicKind::Line { start, end } => edge.push((*start, *end)),
                            GraphicKind::Rect { start, end } => {
                                let c = [*start, Pt::new(end.x, start.y), *end, Pt::new(start.x, end.y)];
                                for i in 0..4 {
                                    edge.push((c[i], c[(i + 1) % 4]));
                                }
                            }
                            GraphicKind::Poly { pts } => {
                                for i in 0..pts.len() {
                                    edge.push((pts[i], pts[(i + 1) % pts.len()]));
                                }
                            }
                            _ => edge_curved = true,
                        }
                        edge_items.push(g);
                    }
                    Ok(g) => design.board.graphics.push(g),
                    Err(why) => {
                        warn(&mut issues, format!("({h} ...) kept as text: {why}"));
                        design.board.unknown.push(item.to_compact());
                    }
                }
            }
            _ => {
                seen_body = true;
                *kept.entry(head.to_string()).or_default() += 1;
                design.board.unknown.push(item.to_compact());
            }
        }
    }
    for (head, count) in kept {
        let what = format!("{count} ({head} ...) item(s) kept as text");
        if matches!(head.as_str(), "embedded_fonts" | "group" | "embedded_files") {
            info(&mut issues, what);
        } else {
            warn(&mut issues, format!("{what}; not checked or exported"));
        }
    }
    let loops = if edge_curved { None } else { chain_loops(&edge) };
    match loops {
        Some(mut loops) if !loops.is_empty() => {
            let area = |r: &Vec<Pt>| polygon_area(&r.iter().map(|p| p.v()).collect::<Vec<V>>()).abs();
            let outer = (0..loops.len()).max_by(|a, b| area(&loops[*a]).total_cmp(&area(&loops[*b]))).unwrap();
            design.board.outline = loops.remove(outer);
            design.board.cutouts = loops;
        }
        Some(_) => {}
        None => {
            warn(&mut issues, "the board edge has arcs or circles, or does not close; it is kept as drawings and the board has no outline for checks or export".into());
            design.board.graphics.extend(edge_items);
        }
    }
    for (name, nodes) in nets {
        design.nets.push(Net { name, class: String::new(), nodes });
    }
    if !design.board.zones.is_empty() {
        warn(&mut issues, format!("{} zone(s) read as data; copper pours are not filled, checked or exported at this stage", design.board.zones.len()));
    }
    let had_id = !design.id.is_empty();
    design.normalize();
    if !had_id {
        info(&mut issues, "the board carries no design id; one was derived from its title".into());
    }
    Ok((design, issues))
}

/// Write a `.kicad_pcb` file in the pinned dialect.
pub fn write_board(design: &Design) -> String {
    let mut d = design.clone();
    prepare(&mut d);
    let nets = d.pin_nets();
    let mut items: Vec<Sx> = vec![
        list("version", vec![sym(&PINNED_VERSION.to_string())]),
        list("generator", vec![q(GENERATOR)]),
        list("generator_version", vec![q(GENERATOR_VERSION)]),
    ];
    items.extend(d.board.header.iter().map(|h| raw(h)));
    for c in &d.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        let links = fp
            .pads
            .iter()
            .map(|pad| {
                let pin = c.pins.iter().find(|p| p.number == pad.number);
                PadLink {
                    net: nets.get(&(c.reference.clone(), pad.number.clone())).cloned(),
                    net_code: None,
                    pin_function: pin.map(|p| p.name.clone()).unwrap_or_default(),
                    pin_type: pin.filter(|_| !pad.number.is_empty()).map(|p| format!("{}{}", p.etype.as_str(), if p.no_connect { "+no_connect" } else { "" })).unwrap_or_default(),
                }
            })
            .collect();
        items.push(footprint_sx(fp, Some(&BoardFootprint { placement, uuid: &c.id, component: c, links })));
    }
    let n = d.board.outline.len();
    let mut edge_index = 0;
    let mut ring = |pts: &Vec<Pt>, items: &mut Vec<Sx>| {
        for i in 0..pts.len() {
            let g = Graphic {
                kind: GraphicKind::Line { start: pts[i], end: pts[(i + 1) % pts.len()] },
                layer: EDGE_CUTS.into(),
                width: 50_000,
                stroke: "solid".into(),
                uuid: pp_eda_core::ids::uuid_from(&[&d.id, "edge", &edge_index.to_string()]),
                ..Default::default()
            };
            edge_index += 1;
            items.push(graphic_sx(&g, "gr_", 0));
        }
    };
    if n >= 3 {
        ring(&d.board.outline, &mut items);
    }
    for c in &d.board.cutouts {
        ring(c, &mut items);
    }
    items.extend(d.board.graphics.iter().map(|g| graphic_sx(g, "gr_", 0)));
    items.extend(d.board.tracks.iter().map(track_sx));
    items.extend(d.board.vias.iter().map(via_sx));
    items.extend(d.board.zones.iter().map(zone_sx));
    items.extend(d.board.unknown.iter().map(|u| raw(u)));
    list("kicad_pcb", items).to_pretty()
}

#[cfg(test)]
mod tests {
    use super::*;

    const MOD: &str = r#"(footprint "R_0805_2012Metric"
	(version 20241229)
	(generator "kicad-footprint-generator")
	(layer "F.Cu")
	(descr "Resistor SMD 0805")
	(tags "resistor")
	(property "Reference" "REF**" (at 0 -1.65 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
	(property "Value" "R_0805_2012Metric" (at 0 1.65 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
	(attr smd)
	(fp_line (start -0.227064 -0.735) (end 0.227064 -0.735) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))
	(fp_rect (start -1.68 -0.95) (end 1.68 0.95) (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))
	(fp_poly (pts (xy 0 0) (xy 1 0) (xy 0 1)) (stroke (width 0.1) (type solid)) (fill yes) (layer "F.SilkS"))
	(fp_text user "${REFERENCE}" (at 0 0 0) (layer "F.Fab") (effects (font (size 0.5 0.5) (thickness 0.08))))
	(pad "1" smd roundrect (at -0.9125 0) (size 1.025 1.4) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.243902) (thermal_bridge_angle 45))
	(pad "2" smd roundrect (at 0.9125 0) (size 1.025 1.4) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.243902))
	(pad "" np_thru_hole circle (at 0 2) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))
	(pad "3" thru_hole oval (at 0 4 90) (size 1.7 2.5) (drill oval 1 1.8 (offset 0.1 0)) (layers "*.Cu" "*.Mask"))
	(fp_curve (pts (xy 0 0) (xy 1 1) (xy 2 2) (xy 3 3)) (layer "F.SilkS"))
	(embedded_fonts no)
	(model "${KICAD9_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0805_2012Metric.step" (offset (xyz 0 0 0)))
)"#;

    #[test]
    fn footprint_reads_typed_and_keeps_the_rest() {
        let (fp, issues) = read_footprint_file(MOD).unwrap();
        assert_eq!(fp.pads.len(), 4);
        assert_eq!(fp.pads[0].size, (1_025_000, 1_400_000));
        assert_eq!(fp.pads[0].roundrect_ppm, 243_902);
        assert_eq!(fp.pads[0].corner_radius(), 249_999);
        assert_eq!(fp.pads[0].unknown, ["(thermal_bridge_angle 45)"]);
        assert_eq!(fp.pads[3].drill, Some(Drill { w: 1_000_000, h: 1_800_000, oval: true, offset: Pt::new(100_000, 0) }));
        assert_eq!(fp.pads[3].rotation, 90_000);
        assert_eq!(fp.graphics.len(), 4);
        assert!(fp.graphics[2].filled());
        assert_eq!(fp.properties[0].key, "Reference");
        assert_eq!(fp.unknown.len(), 3, "{:?}", fp.unknown);
        assert!(issues.iter().any(|i| i.what.contains("fp_curve")));
        assert!(issues.iter().any(|i| i.what.contains("(model)")), "{issues:?}");
        // Write and read again: the model is identical.
        let text = write_footprint_file(&fp);
        let (again, _) = read_footprint_file(&text).unwrap();
        assert_eq!(again, fp);
        assert_eq!(write_footprint_file(&again), text);
        assert!(text.contains("(version 20260206)"));
        assert!(text.contains("(fp_curve"));
    }

    fn sample_design() -> Design {
        let (fp, _) = read_footprint_file(MOD).unwrap();
        let mut d = Design::new("sample");
        for (r, x, rot) in [("R1", 10_000_000, 0), ("R2", 20_000_000, 90_000)] {
            d.components.push(Component {
                reference: r.into(),
                value: "10k".into(),
                kind: "resistor".into(),
                mpn: "RC0805FR-0710KL".into(),
                manufacturer: "Yageo".into(),
                source: "test, section \"1\"".into(),
                fab_parts: [("jlcpcb".to_string(), "C17414".to_string()), ("pcbway".to_string(), "X1".to_string())].into(),
                pins: vec![Pin { number: "1".into(), name: "A".into(), etype: PinType::Passive, no_connect: false }, Pin { number: "2".into(), name: String::new(), etype: PinType::Passive, no_connect: true }, Pin { number: "3".into(), name: String::new(), etype: PinType::PowerIn, no_connect: false }],
                footprint: Some(fp.clone()),
                placement: Some(Placement { at: Pt::new(x, 10_000_000), rotation: rot, side: Side::Front }),
                ..Default::default()
            });
        }
        d.nets.push(Net { name: "/sig".into(), class: String::new(), nodes: vec![Node { reference: "R1".into(), pin: "2".into() }, Node { reference: "R2".into(), pin: "1".into() }] });
        d.nets.push(Net { name: "GND".into(), class: String::new(), nodes: vec![Node { reference: "R1".into(), pin: "1".into() }] });
        d.board.outline = vec![Pt::new(0, 0), Pt::new(30_000_000, 0), Pt::new(30_000_000, 20_000_000), Pt::new(0, 20_000_000)];
        d.board.cutouts = vec![vec![Pt::new(1_000_000, 1_000_000), Pt::new(3_000_000, 1_000_000), Pt::new(3_000_000, 3_000_000)]];
        d.board.tracks.push(Track { start: Pt::new(10_912_500, 10_000_000), end: Pt::new(20_000_000, 10_912_500), width: 250_000, layer: F_CU.into(), net: "/sig".into(), ..Default::default() });
        d.board.vias.push(Via { at: Pt::new(15_000_000, 5_000_000), diameter: 600_000, drill: 300_000, layers: vec![F_CU.into(), B_CU.into()], net: "GND".into(), ..Default::default() });
        d.board.zones.push(Zone { net: "GND".into(), layers: vec![B_CU.into()], clearance: 300_000, min_thickness: 250_000, polygon: d.board.outline.clone(), ..Default::default() });
        d
    }

    #[test]
    fn board_written_and_read_back_is_identical() {
        let mut d = sample_design();
        prepare(&mut d);
        let text = write_board(&d);
        assert!(text.starts_with("(kicad_pcb\n\t(version 20260206)\n\t(generator \"pp_eda\")"));
        let (back, issues) = read_board(&text).unwrap();
        // The zone was built from fields; reading stores the text it was
        // written as. Everything else must be equal as it stands.
        let mut expect = d.clone();
        expect.board.zones[0].raw = back.board.zones[0].raw.clone();
        assert_eq!(back.to_json(), expect.to_json());
        assert_eq!(back, expect);
        assert_eq!(write_board(&back), text, "a second write is byte-identical");
        assert!(!issues.iter().any(|i| i.what.contains("item(s) kept as text")), "{issues:?}");
        // Rotation: R2 sits at 90 degrees; its pad angles are absolute in the file.
        assert!(text.contains("(at 0 4 180)"), "pad 3 of R2 is written at 90 + 90");
        assert!(text.contains("(net \"/sig\")"));
        assert!(text.contains("(pintype \"power_in\")"));
        assert!(text.contains("(property \"LCSC\" \"C17414\""));
        assert!(text.contains("pp-design-id: "));
    }

    #[test]
    fn kicad9_net_table_and_unknown_items_survive() {
        let text = r#"(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")
  (general (thickness 1.2) (legacy_teardrops no)) (paper "A4")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (setup (pad_to_mask_clearance 0.05))
  (net 0 "") (net 1 "GND") (net 2 "VCC")
  (footprint "Lib:R" (layer "F.Cu") (uuid "aaaaaaaa-0000-0000-0000-000000000001") (at 5 5 180)
    (property "Reference" "R7" (at 0 -1 180) (layer "F.SilkS") (uuid "aaaaaaaa-0000-0000-0000-000000000002") (effects (font (size 1 1) (thickness 0.15))))
    (property "Value" "1k" (at 0 1 180) (layer "F.Fab") (uuid "aaaaaaaa-0000-0000-0000-000000000003") (effects (font (size 1 1) (thickness 0.15))))
    (pad "1" smd rect (at -1 0 180) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "GND") (uuid "aaaaaaaa-0000-0000-0000-000000000004"))
    (pad "2" smd rect (at 1 0 180) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 2 "VCC") (uuid "aaaaaaaa-0000-0000-0000-000000000005")))
  (gr_rect (start 0 0) (end 10 10) (stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts") (uuid "aaaaaaaa-0000-0000-0000-000000000006"))
  (gr_line (start 1 1) (end 2 2) (stroke (width 0.1) (type solid)) (layer "F.SilkS") (uuid "aaaaaaaa-0000-0000-0000-000000000007"))
  (segment (start 4 5) (end 2 5) (width 0.25) (layer "F.Cu") (net 2) (uuid "aaaaaaaa-0000-0000-0000-000000000008"))
  (via blind (at 1 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) (uuid "aaaaaaaa-0000-0000-0000-000000000009"))
  (arc (start 0 0) (mid 1 1) (end 2 0) (width 0.2) (layer "F.Cu") (net 1) (uuid "aaaaaaaa-0000-0000-0000-00000000000a"))
  (dimension (type aligned) (layer "Dwgs.User"))
  (embedded_fonts no))"#;
        let (d, issues) = read_board(text).unwrap();
        assert_eq!(d.board.thickness, 1_200_000);
        assert_eq!(d.components[0].reference, "R7");
        assert_eq!(d.components[0].placement.unwrap().rotation, 180_000);
        assert_eq!(d.components[0].footprint.as_ref().unwrap().pads[0].rotation, 0);
        assert_eq!(d.nets.iter().map(|n| n.name.as_str()).collect::<Vec<_>>(), ["GND", "VCC"]);
        assert_eq!(d.board.tracks[0].net, "VCC");
        assert_eq!(d.board.outline.len(), 4);
        assert_eq!(d.board.graphics.len(), 1);
        assert_eq!(d.board.unknown.len(), 4, "{:?}", d.board.unknown);
        for needle in ["blind via", "(arc ...)", "(dimension ...)"] {
            assert!(issues.iter().any(|i| i.what.contains(needle)), "{needle}: {issues:?}");
        }
        let out = write_board(&d);
        for needle in ["(via blind", "(arc", "(dimension", "(embedded_fonts no)", "(pad_to_mask_clearance 0.05)", "(net \"VCC\")"] {
            assert!(out.contains(needle), "{needle}");
        }
        assert!(!out.contains("(net 2"));
        let (again, _) = read_board(&out).unwrap();
        assert_eq!(write_board(&again), out);
    }

    #[test]
    fn curved_edges_are_kept_not_guessed() {
        let text = r#"(kicad_pcb (version 20260206) (generator "pcbnew")
  (gr_line (start 0 0) (end 10 0) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (gr_arc (start 10 0) (mid 12 2) (end 10 4) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts")))"#;
        let (d, issues) = read_board(text).unwrap();
        assert!(d.board.outline.is_empty());
        assert_eq!(d.board.graphics.len(), 2);
        assert!(issues.iter().any(|i| i.what.contains("board edge has arcs")));
        assert!(write_board(&d).contains("(gr_arc"));
    }
}
