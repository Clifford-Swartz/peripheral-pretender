// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The board as shapes: what the checks measure, what the router avoids and
//! what the fabrication read-back compares the Gerbers with. Everything is
//! derived from the design on demand and nothing is stored.

use crate::geom::{convex_hull, flatten_arc, flatten_circle, place, rotate, Shape, V};
use crate::model::*;
use crate::text::{text_strokes, upright};
use crate::units::Nm;
use serde::Serialize;
use std::collections::BTreeMap;

/// What a finding points at.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ItemRef {
    Pad { reference: String, number: String, index: usize },
    Track { index: usize, uuid: String },
    Via { index: usize, uuid: String },
    Component { reference: String },
    Silk { reference: String },
    Outline,
    Net { name: String },
    Pin { reference: String, number: String },
}

impl std::fmt::Display for ItemRef {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ItemRef::Pad { reference, number, .. } => write!(f, "pad {reference}.{number}"),
            ItemRef::Track { index, .. } => write!(f, "track #{index}"),
            ItemRef::Via { index, .. } => write!(f, "via #{index}"),
            ItemRef::Component { reference } => write!(f, "{reference}"),
            ItemRef::Silk { reference } => write!(f, "legend of {reference}"),
            ItemRef::Outline => write!(f, "board edge"),
            ItemRef::Net { name } => write!(f, "net {name}"),
            ItemRef::Pin { reference, number } => write!(f, "pin {reference}.{number}"),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CopperKind {
    SmdPad,
    ThroughPad,
    Track,
    Via,
}

#[derive(Clone, Debug)]
pub struct CopperItem {
    pub item: ItemRef,
    pub kind: CopperKind,
    /// The net name; an unconnected pad gets a name of its own (`~U1.7`) so
    /// that it is a different net from everything else.
    pub net: String,
    pub front: bool,
    pub back: bool,
    pub shape: Shape,
}

impl CopperItem {
    pub fn shares_layer(&self, other: &CopperItem) -> bool {
        (self.front && other.front) || (self.back && other.back)
    }
}

#[derive(Clone, Debug)]
pub struct Hole {
    pub item: ItemRef,
    /// A circle, or a capsule for a slot; `r` is half the drill width.
    pub shape: Shape,
    pub plated: bool,
    pub via: bool,
    /// The smaller dimension of the hole.
    pub diameter: Nm,
    /// The longer dimension (equal to `diameter` for a round hole).
    pub length: Nm,
    pub net: String,
    /// Copper around the hole: the smallest ring width, if there is copper.
    pub ring: Option<f64>,
}

#[derive(Clone, Debug)]
pub struct SilkStroke {
    pub reference: String,
    pub front: bool,
    pub a: V,
    pub b: V,
    pub width: f64,
    pub text: bool,
}

#[derive(Clone, Debug)]
pub struct SilkRegion {
    pub reference: String,
    pub front: bool,
    pub pts: Vec<V>,
}

#[derive(Clone, Debug)]
pub struct Opening {
    pub item: ItemRef,
    pub front: bool,
    pub shape: Shape,
}

#[derive(Clone, Debug)]
pub struct Courtyard {
    pub reference: String,
    pub front: bool,
    pub hull: Vec<V>,
}

pub fn unconnected_net(reference: &str, number: &str) -> String {
    format!("~{reference}.{number}")
}

/// A pad's copper (or, with `margin`, its mask opening) on the board.
pub fn pad_shape(pad: &Pad, placement: &Placement, margin: f64) -> Shape {
    let offset = pad.drill.map(|d| d.offset).unwrap_or_default();
    let local = pad.at.v().add(rotate(offset.v(), pad.rotation));
    let center = place(local, placement.at, placement.rotation);
    let angle = placement.rotation + pad.rotation;
    let (w, h) = (pad.size.0 as f64 + 2.0 * margin, pad.size.1 as f64 + 2.0 * margin);
    match pad.shape {
        PadShape::Circle => Shape::circle(center, w / 2.0),
        PadShape::Oval => {
            let r = w.min(h) / 2.0;
            let half = (w.max(h)) / 2.0 - r;
            let axis = if w >= h { V::new(half, 0.0) } else { V::new(0.0, half) };
            let d = rotate(axis, angle);
            Shape::capsule(center.sub(d), center.add(d), r)
        }
        PadShape::Roundrect => Shape::rect(center, w, h, angle, pad.corner_radius() as f64 + margin),
        PadShape::Rect | PadShape::Trapezoid | PadShape::Custom => Shape::rect(center, w, h, angle, 0.0),
    }
}

/// The pad's position on the board (its hole centre if it has one).
pub fn pad_position(pad: &Pad, placement: &Placement) -> V {
    place(pad.at.v(), placement.at, placement.rotation)
}

fn hole_shape(pad: &Pad, placement: &Placement, drill: &Drill) -> Shape {
    let center = pad_position(pad, placement);
    let r = drill.w.min(drill.h) as f64 / 2.0;
    if drill.oval && drill.w != drill.h {
        let half = drill.w.max(drill.h) as f64 / 2.0 - r;
        let axis = if drill.w >= drill.h { V::new(half, 0.0) } else { V::new(0.0, half) };
        let d = rotate(axis, placement.rotation + pad.rotation);
        Shape::capsule(center.sub(d), center.add(d), r)
    } else {
        Shape::circle(center, r)
    }
}

/// Smallest copper ring around a hole: how far the hole can grow before it
/// leaves the pad. Measured in eight directions from the hole's edge.
fn ring_width(copper: &Shape, hole: &Shape) -> f64 {
    let mut best = f64::INFINITY;
    for p in &hole.pts {
        for k in 0..16 {
            let a = std::f64::consts::TAU * k as f64 / 16.0;
            let dir = V::new(a.cos(), a.sin());
            // Walk out from the hole edge to the copper edge by bisection.
            let (mut lo, mut hi) = (0.0f64, 1.0e8f64);
            if !copper.contains(p.add(dir.scale(hole.r))) {
                return 0.0;
            }
            for _ in 0..48 {
                let mid = (lo + hi) / 2.0;
                if copper.contains(p.add(dir.scale(hole.r + mid))) {
                    lo = mid;
                } else {
                    hi = mid;
                }
            }
            best = best.min(lo);
        }
    }
    best
}

pub fn copper_items(design: &Design) -> Vec<CopperItem> {
    let nets = design.pin_nets();
    let mut out = Vec::new();
    for c in &design.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        for (index, pad) in fp.pads.iter().enumerate() {
            if !pad.has_copper() {
                continue;
            }
            let net = nets
                .get(&(c.reference.clone(), pad.number.clone()))
                .cloned()
                .unwrap_or_else(|| unconnected_net(&c.reference, &pad.number));
            out.push(CopperItem {
                item: ItemRef::Pad { reference: c.reference.clone(), number: pad.number.clone(), index },
                kind: if pad.kind == PadKind::ThruHole { CopperKind::ThroughPad } else { CopperKind::SmdPad },
                net,
                front: pad.on_layer(F_CU),
                back: pad.on_layer(B_CU),
                shape: pad_shape(pad, placement, 0.0),
            });
        }
    }
    for (index, t) in design.board.tracks.iter().enumerate() {
        out.push(CopperItem {
            item: ItemRef::Track { index, uuid: t.uuid.clone() },
            kind: CopperKind::Track,
            net: t.net.clone(),
            front: t.layer == F_CU,
            back: t.layer == B_CU,
            shape: Shape::capsule(t.start.v(), t.end.v(), t.width as f64 / 2.0),
        });
    }
    for (index, v) in design.board.vias.iter().enumerate() {
        out.push(CopperItem {
            item: ItemRef::Via { index, uuid: v.uuid.clone() },
            kind: CopperKind::Via,
            net: v.net.clone(),
            front: v.layers.iter().any(|l| l == F_CU),
            back: v.layers.iter().any(|l| l == B_CU),
            shape: Shape::circle(v.at.v(), v.diameter as f64 / 2.0),
        });
    }
    out
}

pub fn holes(design: &Design) -> Vec<Hole> {
    let nets = design.pin_nets();
    let mut out = Vec::new();
    for c in &design.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        for (index, pad) in fp.pads.iter().enumerate() {
            let Some(drill) = &pad.drill else { continue };
            if drill.w <= 0 {
                continue;
            }
            let shape = hole_shape(pad, placement, drill);
            let plated = pad.kind == PadKind::ThruHole;
            let ring = if pad.has_copper() { Some(ring_width(&pad_shape(pad, placement, 0.0), &shape)) } else { None };
            out.push(Hole {
                item: ItemRef::Pad { reference: c.reference.clone(), number: pad.number.clone(), index },
                shape,
                plated,
                via: false,
                diameter: drill.w.min(drill.h),
                length: drill.w.max(drill.h),
                net: nets.get(&(c.reference.clone(), pad.number.clone())).cloned().unwrap_or_else(|| unconnected_net(&c.reference, &pad.number)),
                ring,
            });
        }
    }
    for (index, v) in design.board.vias.iter().enumerate() {
        out.push(Hole {
            item: ItemRef::Via { index, uuid: v.uuid.clone() },
            shape: Shape::circle(v.at.v(), v.drill as f64 / 2.0),
            plated: true,
            via: true,
            diameter: v.drill,
            length: v.drill,
            net: v.net.clone(),
            ring: Some((v.diameter - v.drill) as f64 / 2.0),
        });
    }
    out
}

/// Solder-mask openings (`paste == false`) or paste apertures. Vias are
/// tented: they get no opening.
pub fn openings(design: &Design, paste: bool, expansion: Nm) -> Vec<Opening> {
    let (front_layer, back_layer) = if paste { (F_PASTE, B_PASTE) } else { (F_MASK, B_MASK) };
    let mut out = Vec::new();
    for c in &design.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        for (index, pad) in fp.pads.iter().enumerate() {
            for (front, layer) in [(true, front_layer), (false, back_layer)] {
                if !pad.on_layer(layer) {
                    continue;
                }
                let margin = if paste { 0 } else { pad.solder_mask_margin.unwrap_or(expansion) };
                out.push(Opening {
                    item: ItemRef::Pad { reference: c.reference.clone(), number: pad.number.clone(), index },
                    front,
                    shape: pad_shape(pad, placement, margin as f64),
                });
            }
        }
    }
    out
}

const CURVE_TOLERANCE: f64 = 2_000.0;

fn graphic_outline(g: &Graphic, placement: &Placement) -> Option<(Vec<V>, bool)> {
    // Points in board coordinates and whether the path is closed.
    let to_board = |p: crate::geom::Pt| place(p.v(), placement.at, placement.rotation);
    Some(match &g.kind {
        GraphicKind::Line { start, end } => (vec![to_board(*start), to_board(*end)], false),
        GraphicKind::Rect { start, end } => {
            let corners = [*start, crate::geom::Pt::new(end.x, start.y), *end, crate::geom::Pt::new(start.x, end.y)];
            (corners.iter().map(|p| to_board(*p)).collect(), true)
        }
        GraphicKind::Circle { center, end } => {
            let r = center.v().dist(end.v());
            let mut pts = flatten_circle(to_board(*center), r, CURVE_TOLERANCE);
            pts.pop();
            (pts, true)
        }
        GraphicKind::Arc { start, mid, end } => (flatten_arc(to_board(*start), to_board(*mid), to_board(*end), CURVE_TOLERANCE), false),
        GraphicKind::Poly { pts } => (pts.iter().map(|p| to_board(*p)).collect(), true),
        GraphicKind::Text { .. } => return None,
    })
}

fn push_graphic(g: &Graphic, placement: &Placement, reference: &str, front: bool, strokes: &mut Vec<SilkStroke>, regions: &mut Vec<SilkRegion>) {
    if let GraphicKind::Text { text, at, rotation, style, hide, .. } = &g.kind {
        if *hide {
            return;
        }
        let size = style.as_ref().map(|s| s.size).unwrap_or((1_000_000, 1_000_000));
        let thickness = style.as_ref().map(|s| s.thickness).unwrap_or(150_000);
        let shown = text.replace("${REFERENCE}", reference);
        let angle = upright(placement.rotation as i64 + *rotation as i64);
        let center = place(at.v(), placement.at, placement.rotation);
        for (a, b) in text_strokes(&shown, center, angle, (size.1 as f64, size.0 as f64)) {
            strokes.push(SilkStroke { reference: reference.to_string(), front, a, b, width: thickness as f64, text: true });
        }
        return;
    }
    let Some((pts, closed)) = graphic_outline(g, placement) else { return };
    if closed && g.filled() && pts.len() >= 3 {
        regions.push(SilkRegion { reference: reference.to_string(), front, pts: pts.clone() });
    }
    if g.width > 0 {
        let n = pts.len();
        let count = if closed { n } else { n - 1 };
        for i in 0..count {
            let (a, b) = (pts[i], pts[(i + 1) % n]);
            strokes.push(SilkStroke { reference: reference.to_string(), front, a, b, width: g.width as f64, text: false });
        }
    }
}

/// Everything printed on the legend layers: footprint drawings, the visible
/// reference text, board-level drawings.
pub fn silk(design: &Design) -> (Vec<SilkStroke>, Vec<SilkRegion>) {
    let mut strokes = Vec::new();
    let mut regions = Vec::new();
    for c in &design.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        for g in &fp.graphics {
            let front = match g.layer.as_str() {
                F_SILK => true,
                B_SILK => false,
                _ => continue,
            };
            push_graphic(g, placement, &c.reference, front, &mut strokes, &mut regions);
        }
        for p in &fp.properties {
            let front = match p.layer.as_str() {
                F_SILK => true,
                B_SILK => false,
                _ => continue,
            };
            if p.hide {
                continue;
            }
            let text = match p.key.as_str() {
                "Reference" => c.reference.clone(),
                "Value" => c.value.clone(),
                _ => p.value.clone(),
            };
            let size = p.style.as_ref().map(|s| s.size).unwrap_or((1_000_000, 1_000_000));
            let thickness = p.style.as_ref().map(|s| s.thickness).unwrap_or(150_000);
            let angle = upright(placement.rotation as i64 + p.rotation as i64);
            let center = place(p.at.v(), placement.at, placement.rotation);
            for (a, b) in text_strokes(&text, center, angle, (size.1 as f64, size.0 as f64)) {
                strokes.push(SilkStroke { reference: c.reference.clone(), front, a, b, width: thickness as f64, text: true });
            }
        }
    }
    let origin = Placement::default();
    for g in &design.board.graphics {
        let front = match g.layer.as_str() {
            F_SILK => true,
            B_SILK => false,
            _ => continue,
        };
        push_graphic(g, &origin, "", front, &mut strokes, &mut regions);
    }
    (strokes, regions)
}

/// Each placed component's courtyard as the convex hull of its courtyard
/// drawings. A hull is at least as large as the drawn courtyard, so an
/// overlap KiCad reports is always reported here; a concave courtyard can
/// be flagged here where KiCad would pass it.
pub fn courtyards(design: &Design) -> Vec<Courtyard> {
    let mut out = Vec::new();
    for c in &design.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        for (front, layer) in [(true, F_CRTYD), (false, B_CRTYD)] {
            let mut pts: Vec<V> = Vec::new();
            for g in fp.graphics.iter().filter(|g| g.layer == layer) {
                if let Some((p, _)) = graphic_outline(g, placement) {
                    pts.extend(p);
                }
            }
            if pts.len() >= 3 {
                let hull = convex_hull(&pts);
                if hull.len() >= 3 {
                    out.push(Courtyard { reference: c.reference.clone(), front, hull });
                }
            }
        }
    }
    out
}

/// Closed footprint Edge.Cuts, in footprint-local coordinates.
/// Invalid or unsupported contours must never silently disappear from CAM.
pub fn footprint_cutouts(fp: &Footprint) -> Result<Vec<Vec<crate::geom::Pt>>, String> {
    use crate::geom::{chain_loops, simple_polygon, Pt};
    let mut out = Vec::new();
    let mut lines = Vec::new();
    for g in fp.graphics.iter().filter(|g| g.layer == EDGE_CUTS) {
        let mut pts = match &g.kind {
            GraphicKind::Line { start, end } => { lines.push((*start, *end)); continue; },
            GraphicKind::Rect { start, end } => vec![*start, Pt::new(end.x, start.y), *end, Pt::new(start.x, end.y)],
            GraphicKind::Poly { pts } => pts.clone(),
            _ => return Err("curved or unsupported footprint Edge.Cuts".into()),
        };
        if pts.len() > 1 && pts.first() == pts.last() { pts.pop(); }
        if !simple_polygon(&pts) { return Err("degenerate or self-intersecting footprint Edge.Cuts".into()); }
        out.push(pts);
    }
    out.extend(chain_loops(&lines).ok_or("open, branched or self-intersecting footprint Edge.Cuts")?);
    Ok(out)
}

pub fn validate_footprint_cutouts(design: &Design) -> Result<(), String> {
    for c in &design.components {
        if let (Some(fp), Some(_)) = (&c.footprint, &c.placement) {
            footprint_cutouts(fp).map_err(|why| format!("{}: {why}", c.reference))?;
        }
    }
    Ok(())
}

/// One component's footprint contours in world coordinates.
pub fn component_cutouts(c: &Component) -> Vec<Vec<crate::geom::Pt>> {
    let (Some(fp), Some(at)) = (&c.footprint, &c.placement) else { return Vec::new() };
    footprint_cutouts(fp).unwrap_or_default().iter().map(|pts| pts.iter().map(|p| {
        let mut local = p.v();
        if at.side == Side::Back { local.x = -local.x; }
        place(local, at.at, at.rotation).pt()
    }).collect()).collect()
}

/// Board cut-outs plus closed footprint contours, following placement.
pub fn cutout_polygons(design: &Design) -> Vec<Vec<crate::geom::Pt>> {
    let mut out = design.board.cutouts.clone();
    for c in &design.components { out.extend(component_cutouts(c)); }
    out
}

/// The board edge and the cut-outs as segments.
pub fn edge_segments(design: &Design) -> Vec<(V, V)> {
    let mut out = Vec::new();
    let mut ring = |pts: &Vec<crate::geom::Pt>| {
        let n = pts.len();
        if n < 2 {
            return;
        }
        for i in 0..n {
            out.push((pts[i].v(), pts[(i + 1) % n].v()));
        }
    };
    ring(&design.board.outline);
    for c in &cutout_polygons(design) {
        ring(c);
    }
    out
}

/// Electrical connectivity of the copper: which pads the tracks and vias
/// join. Returns, per net, the groups of pad items that are connected
/// (`ItemRef::Pad` only), and the copper that touches no pad of its net.
#[derive(Serialize)]
pub struct Connectivity {
    /// net -> groups of connected pads (each group sorted; groups sorted).
    pub groups: BTreeMap<String, Vec<Vec<ItemRef>>>,
    /// Tracks and vias that reach no pad.
    pub dangling: Vec<ItemRef>,
}

pub fn connectivity(design: &Design, items: &[CopperItem]) -> Connectivity {
    fn find(parent: &mut Vec<usize>, i: usize) -> usize {
        let mut root = i;
        while parent[root] != root {
            root = parent[root];
        }
        let mut cur = i;
        while parent[cur] != root {
            let next = parent[cur];
            parent[cur] = root;
            cur = next;
        }
        root
    }
    let mut parent: Vec<usize> = (0..items.len()).collect();
    let boxes: Vec<_> = items.iter().map(|i| i.shape.bbox()).collect();
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|a, b| boxes[*a].min.x.total_cmp(&boxes[*b].min.x));
    for (oi, &i) in order.iter().enumerate() {
        for &j in &order[oi + 1..] {
            if boxes[j].min.x > boxes[i].max.x {
                break;
            }
            if items[i].net != items[j].net || !items[i].shares_layer(&items[j]) {
                continue;
            }
            if boxes[i].gap(boxes[j]) > 0.0 {
                continue;
            }
            // Touching counts: a track ending on a pad's edge is connected.
            if items[i].shape.gap(&items[j].shape) <= 0.5 {
                let (a, b) = (find(&mut parent, i), find(&mut parent, j));
                parent[a] = b;
            }
        }
    }
    // Pads of one component that share a number are separate lands: each
    // needs copper, as KiCad's DRC requires, unless the footprint says
    // such pads are jumpers (joined inside the part).
    let jumpers: std::collections::BTreeSet<&str> = design
        .components
        .iter()
        .filter(|c| c.footprint.as_ref().map(|f| f.unknown.iter().any(|u| u == "(duplicate_pad_numbers_are_jumpers yes)")).unwrap_or(false))
        .map(|c| c.reference.as_str())
        .collect();
    let mut by_pin: BTreeMap<(String, String), usize> = BTreeMap::new();
    for (i, item) in items.iter().enumerate() {
        if let ItemRef::Pad { reference, number, .. } = &item.item {
            if !jumpers.contains(reference.as_str()) {
                continue;
            }
            if let Some(&first) = by_pin.get(&(reference.clone(), number.clone())) {
                let (a, b) = (find(&mut parent, i), find(&mut parent, first));
                parent[a] = b;
            } else {
                by_pin.insert((reference.clone(), number.clone()), i);
            }
        }
    }
    let mut by_root: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
    for i in 0..items.len() {
        let root = find(&mut parent, i);
        by_root.entry(root).or_default().push(i);
    }
    let mut groups: BTreeMap<String, Vec<Vec<ItemRef>>> = BTreeMap::new();
    let mut dangling = Vec::new();
    for members in by_root.values() {
        let mut pads: Vec<ItemRef> = members.iter().filter(|&&i| matches!(items[i].item, ItemRef::Pad { .. })).map(|&i| items[i].item.clone()).collect();
        if pads.is_empty() {
            dangling.extend(members.iter().map(|&i| items[i].item.clone()));
            continue;
        }
        pads.sort();
        groups.entry(items[members[0]].net.clone()).or_default().push(pads);
    }
    for g in groups.values_mut() {
        g.sort();
    }
    // Only nets the design knows are reported; a lone unconnected pad is
    // its own net and trivially connected.
    let known: std::collections::BTreeSet<&str> = design.nets.iter().map(|n| n.name.as_str()).collect();
    groups.retain(|name, _| known.contains(name.as_str()));
    dangling.sort();
    Connectivity { groups, dangling }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::geom::Pt;

    #[test]
    fn footprint_cutouts_follow_placement_and_join_board_edges() {
        let mut d = Design::new("milling");
        d.board.outline = vec![Pt::new(0, 0), Pt::new(40_000_000, 0), Pt::new(40_000_000, 40_000_000), Pt::new(0, 40_000_000)];
        d.components.push(Component {
            reference: "SW1".into(),
            footprint: Some(Footprint { graphics: vec![Graphic {
                kind: GraphicKind::Rect { start: Pt::new(-1_000_000, -2_000_000), end: Pt::new(1_000_000, 2_000_000) },
                layer: EDGE_CUTS.into(), ..Default::default()
            }], ..Default::default() }),
            placement: Some(Placement { at: Pt::new(20_000_000, 20_000_000), rotation: 90_000, side: Side::Front }),
            ..Default::default()
        });
        assert_eq!(cutout_polygons(&d), vec![vec![Pt::new(18_000_000, 21_000_000), Pt::new(18_000_000, 19_000_000), Pt::new(22_000_000, 19_000_000), Pt::new(22_000_000, 21_000_000)]]);
        assert_eq!(edge_segments(&d).len(), 8);
        d.components[0].placement.as_mut().unwrap().at.x += 1_000_000;
        assert_eq!(cutout_polygons(&d)[0][0].x, 19_000_000);
    }

    fn pad(number: &str, x: Nm, y: Nm, w: Nm, h: Nm) -> Pad {
        Pad { number: number.into(), at: Pt::new(x, y), size: (w, h), layers: vec![F_CU.into(), F_MASK.into(), F_PASTE.into()], ..Default::default() }
    }

    fn two_resistors() -> Design {
        let mut d = Design::new("t");
        for (r, x) in [("R1", 0), ("R2", 10_000_000)] {
            d.components.push(Component {
                reference: r.into(),
                footprint: Some(Footprint { name: "R".into(), layer: F_CU.into(), pads: vec![pad("1", -1_000_000, 0, 1_000_000, 1_200_000), pad("2", 1_000_000, 0, 1_000_000, 1_200_000)], ..Default::default() }),
                placement: Some(Placement { at: Pt::new(x, 0), rotation: 0, side: Side::Front }),
                ..Default::default()
            });
        }
        d.nets.push(Net { name: "A".into(), class: String::new(), nodes: vec![Node { reference: "R1".into(), pin: "2".into() }, Node { reference: "R2".into(), pin: "1".into() }] });
        d
    }

    #[test]
    fn rotated_pad_lands_where_kicad_puts_it() {
        let mut d = two_resistors();
        d.components[0].placement = Some(Placement { at: Pt::new(5_000_000, 5_000_000), rotation: 90_000, side: Side::Front });
        let items = copper_items(&d);
        // Pad 2 at local (+1, 0) turns to (0, -1): above the origin.
        let p2 = items.iter().find(|i| matches!(&i.item, ItemRef::Pad { reference, number, .. } if reference == "R1" && number == "2")).unwrap();
        let b = p2.shape.bbox();
        assert_eq!((b.min.x, b.max.x), (4_400_000.0, 5_600_000.0));
        assert_eq!((b.min.y, b.max.y), (3_500_000.0, 4_500_000.0));
    }

    #[test]
    fn connectivity_follows_copper() {
        let mut d = two_resistors();
        let items = copper_items(&d);
        let c = connectivity(&d, &items);
        assert_eq!(c.groups["A"].len(), 2, "no copper: two islands");
        d.board.tracks.push(Track { start: Pt::new(1_000_000, 0), end: Pt::new(9_000_000, 0), width: 200_000, layer: F_CU.into(), net: "A".into(), ..Default::default() });
        d.board.tracks.push(Track { start: Pt::new(20_000_000, 0), end: Pt::new(21_000_000, 0), width: 200_000, layer: F_CU.into(), net: "A".into(), ..Default::default() });
        let items = copper_items(&d);
        let c = connectivity(&d, &items);
        assert_eq!(c.groups["A"].len(), 1);
        assert_eq!(c.dangling.len(), 1);
        // The same track on the other layer joins nothing.
        d.board.tracks[0].layer = B_CU.into();
        let items = copper_items(&d);
        assert_eq!(connectivity(&d, &items).groups["A"].len(), 2);
    }

    #[test]
    fn holes_rings_and_openings() {
        let mut d = two_resistors();
        let fp = d.components[0].footprint.as_mut().unwrap();
        fp.pads[0] = Pad { number: "1".into(), kind: PadKind::ThruHole, shape: PadShape::Circle, at: Pt::new(-1_000_000, 0), size: (1_700_000, 1_700_000), drill: Some(Drill { w: 1_000_000, h: 1_000_000, ..Default::default() }), layers: vec!["*.Cu".into(), "*.Mask".into()], ..Default::default() };
        let hs = holes(&d);
        assert_eq!(hs.len(), 1);
        assert!((hs[0].ring.unwrap() - 350_000.0).abs() < 1.0);
        let items = copper_items(&d);
        assert!(items[0].front && items[0].back);
        assert_eq!(openings(&d, false, 50_000).len(), 5);
        assert_eq!(openings(&d, true, 0).len(), 3);
        let o = &openings(&d, false, 50_000)[2];
        assert_eq!(o.shape.bbox().max.x - o.shape.bbox().min.x, 1_100_000.0);
    }
}
