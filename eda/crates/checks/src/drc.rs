// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Design-rule check of a board against a fabricator profile and the
//! design's own net classes.
//!
//! Where each rule's number comes from is in the profile file. What each
//! check measures:
//!
//! | rule id | measured | number |
//! |---|---|---|
//! | `short` | copper of two nets touching on a layer | none |
//! | `clearance` | gap between copper of two nets on a layer | the larger of the fab's `min_clearance` and the two nets' class clearance |
//! | `hole-clearance` | drilled hole edge to other-net copper | `min_via_hole_to_track`, `min_pth_hole_to_track` |
//! | `edge-clearance` | copper or hole to the board edge or a cut-out | `min_copper_to_edge` |
//! | `outside-board` | copper or a hole not inside the outline | none |
//! | `track-width` | track width | `min_track_width` |
//! | `annular-ring` | copper ring around a hole; via diameter | `min_via_annular_ring`, `min_pth_annular_ring`, `min_via_diameter` |
//! | `drill-size` | hole diameter, slot width | `min_via_drill`, `min_pth_drill`, `min_npth_drill`, `max_drill`, `min_plated_slot_width` |
//! | `hole-to-hole` | gap between two hole edges | `min_via_hole_to_hole` (two vias), else `min_pad_hole_to_hole` |
//! | `silk-over-pad` | legend ink on a mask opening | none (error) |
//! | `silk-pad-clearance` | legend ink near a mask opening | `min_silk_to_pad` (warning: the export trims it) |
//! | `silk-outside-board` | legend beyond the board edge | none (warning) |
//! | `silk-width`, `silk-text-height` | legend stroke width, text height | `min_silk_width`, `min_silk_text_height` (warnings) |
//! | `courtyard-overlap` | two courtyards on a side overlapping | none |
//! | `unconnected` | a net whose pads the copper does not join | none |
//! | `dangling-copper` | a track or via that reaches no pad | none (warning) |
//! | `no-outline`, `board-size` | the board edge | `min_board_size`, `max_board_size` |

use crate::profile::{nm, Profile, Rules};
use pp_eda_core::board_geom::{self as bg, CopperItem, CopperKind, ItemRef};
use pp_eda_core::geom::{convex_separation, point_in_polygon, BBox, Pt, Shape, V};
use pp_eda_core::model::Design;
use serde::Serialize;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Severity {
    Error,
    Warning,
    Info,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Violation {
    pub rule: String,
    pub severity: Severity,
    pub message: String,
    pub items: Vec<ItemRef>,
    /// Where, in nanometres.
    pub at: Pt,
    /// Measured and required values in millimetres, where the rule has them.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub actual: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub required: Option<f64>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Report {
    pub profile: String,
    pub errors: usize,
    pub warnings: usize,
    /// Connections still missing: for each net, its copper islands minus one.
    pub unrouted: usize,
    pub violations: Vec<Violation>,
    /// Rules not checked because the profile has no number for them.
    pub skipped: Vec<String>,
    pub counted: BTreeMap<String, usize>,
}

impl Report {
    pub fn clean(&self) -> bool {
        self.errors == 0
    }
}

fn mm(v: f64) -> f64 {
    v.round() / 1e6
}

/// Half a nanometre: a gap that equals the rule exactly passes.
const TOL: f64 = 0.5;

struct Ctx<'a> {
    out: Vec<Violation>,
    skipped: Vec<String>,
    rules: &'a Rules,
    recommended: &'a Rules,
}

impl<'a> Ctx<'a> {
    fn push(&mut self, rule: &str, severity: Severity, message: String, items: Vec<ItemRef>, at: V, actual: Option<f64>, required: Option<f64>) {
        self.out.push(Violation { rule: rule.into(), severity, message, items, at: at.pt(), actual: actual.map(mm), required: required.map(mm) });
    }
    /// The rule's number in nanometres, or note that it is not published.
    fn rule(&mut self, name: &str, value: Option<f64>) -> Option<f64> {
        if value.is_none() && !self.skipped.iter().any(|s| s == name) {
            self.skipped.push(name.to_string());
        }
        value.map(nm)
    }
    /// A minimum check with the fab's recommendation as a softer second line.
    #[allow(clippy::too_many_arguments)]
    fn minimum(&mut self, rule: &str, what: &str, item: &ItemRef, at: V, actual: f64, min: Option<f64>, recommended: Option<f64>) {
        if let Some(min) = min {
            if actual < min - TOL {
                self.push(rule, Severity::Error, format!("{what} of {item} is {} mm; the minimum is {} mm", mm(actual), mm(min)), vec![item.clone()], at, Some(actual), Some(min));
                return;
            }
        }
        if let Some(rec) = recommended.map(nm) {
            if actual < rec - TOL {
                self.push(rule, Severity::Warning, format!("{what} of {item} is {} mm; the fabricator recommends {} mm or more", mm(actual), mm(rec)), vec![item.clone()], at, Some(actual), Some(rec));
            }
        }
    }
}

fn sweep_pairs(boxes: &[BBox], reach: f64, mut visit: impl FnMut(usize, usize)) {
    let mut order: Vec<usize> = (0..boxes.len()).collect();
    order.sort_by(|a, b| boxes[*a].min.x.total_cmp(&boxes[*b].min.x));
    for (oi, &i) in order.iter().enumerate() {
        for &j in &order[oi + 1..] {
            if boxes[j].min.x > boxes[i].max.x + reach {
                break;
            }
            if boxes[i].gap(boxes[j]) <= reach {
                visit(i.min(j), i.max(j));
            }
        }
    }
}

fn midpoint(a: &Shape, b: &Shape) -> V {
    let pa = a.nearest_core_point(b.center());
    let pb = b.nearest_core_point(pa);
    let pa = a.nearest_core_point(pb);
    pa.add(pb).scale(0.5)
}

fn copper_clearance(ctx: &mut Ctx, design: &Design, items: &[CopperItem]) {
    let fab = ctx.rule("min_clearance", ctx.rules.min_clearance).unwrap_or(0.0);
    let class: BTreeMap<&str, f64> = design.nets.iter().map(|n| (n.name.as_str(), design.net_class(&n.name).clearance as f64)).collect();
    let reach = class.values().cloned().fold(fab, f64::max);
    let boxes: Vec<BBox> = items.iter().map(|i| i.shape.bbox()).collect();
    let mut found: Vec<(usize, usize, f64, f64)> = Vec::new();
    sweep_pairs(&boxes, reach, |i, j| {
        let (a, b) = (&items[i], &items[j]);
        if a.net == b.net || !a.shares_layer(b) {
            return;
        }
        let required = fab.max(*class.get(a.net.as_str()).unwrap_or(&0.0)).max(*class.get(b.net.as_str()).unwrap_or(&0.0));
        let gap = a.shape.gap(&b.shape);
        if gap < required - TOL {
            found.push((i, j, gap, required));
        }
    });
    found.sort_by(|x, y| (x.0, x.1).cmp(&(y.0, y.1)));
    for (i, j, gap, required) in found {
        let (a, b) = (&items[i], &items[j]);
        let at = midpoint(&a.shape, &b.shape);
        if gap <= TOL {
            ctx.push("short", Severity::Error, format!("{} ({}) and {} ({}) touch", a.item, a.net, b.item, b.net), vec![a.item.clone(), b.item.clone()], at, Some(gap.max(0.0)), None);
        } else {
            ctx.push(
                "clearance",
                Severity::Error,
                format!("{} ({}) and {} ({}) are {} mm apart; the minimum is {} mm", a.item, a.net, b.item, b.net, mm(gap), mm(required)),
                vec![a.item.clone(), b.item.clone()],
                at,
                Some(gap),
                Some(required),
            );
        }
    }
}

fn hole_checks(ctx: &mut Ctx, items: &[CopperItem], holes: &[bg::Hole]) {
    let r = ctx.rules.clone();
    let rec = ctx.recommended.clone();
    let via_drill = ctx.rule("min_via_drill", r.min_via_drill);
    let pth_drill = ctx.rule("min_pth_drill", r.min_pth_drill);
    let npth_drill = ctx.rule("min_npth_drill", r.min_npth_drill);
    let max_drill = ctx.rule("max_drill", r.max_drill);
    let slot = ctx.rule("min_plated_slot_width", r.min_plated_slot_width);
    let via_ring = ctx.rule("min_via_annular_ring", r.min_via_annular_ring);
    let pth_ring = ctx.rule("min_pth_annular_ring", r.min_pth_annular_ring);
    let via_diameter = ctx.rule("min_via_diameter", r.min_via_diameter);
    for h in holes {
        let at = h.shape.center();
        let d = h.diameter as f64;
        let (what, min, recommended) = match (h.via, h.plated) {
            (true, _) => ("via drill", via_drill, rec.min_via_drill),
            (false, true) => ("plated hole", pth_drill, rec.min_pth_drill),
            (false, false) => ("non-plated hole", npth_drill, rec.min_npth_drill),
        };
        ctx.minimum("drill-size", what, &h.item, at, d, min, recommended);
        if h.length != h.diameter && h.plated {
            ctx.minimum("drill-size", "slot width", &h.item, at, d, slot, rec.min_plated_slot_width);
        }
        if let Some(max) = max_drill {
            if h.length as f64 > max + TOL {
                ctx.push("drill-size", Severity::Error, format!("hole of {} is {} mm; the largest drill is {} mm", h.item, mm(h.length as f64), mm(max)), vec![h.item.clone()], at, Some(h.length as f64), Some(max));
            }
        }
        if let Some(ring) = h.ring {
            if h.via {
                ctx.minimum("annular-ring", "annular ring", &h.item, at, ring, via_ring, rec.min_via_annular_ring);
                ctx.minimum("annular-ring", "via diameter", &h.item, at, ring * 2.0 + d, via_diameter, rec.min_via_diameter);
            } else if h.plated {
                ctx.minimum("annular-ring", "annular ring", &h.item, at, ring, pth_ring, rec.min_pth_annular_ring);
            }
        }
    }
    // Hole to hole.
    let via_gap = ctx.rule("min_via_hole_to_hole", r.min_via_hole_to_hole);
    let pad_gap = ctx.rule("min_pad_hole_to_hole", r.min_pad_hole_to_hole);
    let reach = via_gap.unwrap_or(0.0).max(pad_gap.unwrap_or(0.0));
    let boxes: Vec<BBox> = holes.iter().map(|h| h.shape.bbox()).collect();
    let mut found = Vec::new();
    sweep_pairs(&boxes, reach, |i, j| {
        let (a, b) = (&holes[i], &holes[j]);
        let Some(required) = (if a.via && b.via { via_gap } else { pad_gap }) else { return };
        let gap = a.shape.gap(&b.shape);
        if gap < required - TOL {
            found.push((i, j, gap, required));
        }
    });
    found.sort_by(|x, y| (x.0, x.1).cmp(&(y.0, y.1)));
    for (i, j, gap, required) in found {
        let (a, b) = (&holes[i], &holes[j]);
        ctx.push(
            "hole-to-hole",
            Severity::Error,
            format!("holes of {} and {} are {} mm apart; the minimum is {} mm", a.item, b.item, mm(gap.max(0.0)), mm(required)),
            vec![a.item.clone(), b.item.clone()],
            midpoint(&a.shape, &b.shape),
            Some(gap.max(0.0)),
            Some(required),
        );
    }
    // Hole to other-net copper, on every layer the hole passes through.
    let via_track = ctx.rule("min_via_hole_to_track", r.min_via_hole_to_track);
    let pth_track = ctx.rule("min_pth_hole_to_track", r.min_pth_hole_to_track);
    let reach = via_track.unwrap_or(0.0).max(pth_track.unwrap_or(0.0));
    let item_boxes: Vec<BBox> = items.iter().map(|i| i.shape.bbox()).collect();
    for h in holes {
        let Some(required) = (if h.via { via_track } else { pth_track }) else { continue };
        let hb = h.shape.bbox();
        for (i, item) in items.iter().enumerate() {
            if item.net == h.net || item.item == h.item || hb.gap(item_boxes[i]) > reach {
                continue;
            }
            let gap = h.shape.gap(&item.shape);
            if gap < required - TOL {
                ctx.push(
                    "hole-clearance",
                    Severity::Error,
                    format!("hole of {} is {} mm from {} ({}); the minimum is {} mm", h.item, mm(gap.max(0.0)), item.item, item.net, mm(required)),
                    vec![h.item.clone(), item.item.clone()],
                    midpoint(&h.shape, &item.shape),
                    Some(gap.max(0.0)),
                    Some(required),
                );
            }
        }
    }
}

fn edge_checks(ctx: &mut Ctx, design: &Design, items: &[CopperItem], holes: &[bg::Hole]) {
    let outline: Vec<V> = design.board.outline.iter().map(|p| p.v()).collect();
    if outline.len() < 3 {
        ctx.push("no-outline", Severity::Error, "the board has no closed outline".into(), vec![ItemRef::Outline], V::default(), None, None);
        return;
    }
    let b = BBox::of(&outline);
    let (w, h) = (b.max.x - b.min.x, b.max.y - b.min.y);
    let (long, short) = (w.max(h), w.min(h));
    if let Some((x, y)) = ctx.rule("min_board_size", ctx.rules.min_board_size.map(|v| v.0)).and(ctx.rules.min_board_size) {
        if long < nm(x.max(y)) - TOL || short < nm(x.min(y)) - TOL {
            ctx.push("board-size", Severity::Error, format!("the board is {} x {} mm; the smallest is {} x {} mm", mm(w), mm(h), x, y), vec![ItemRef::Outline], b.center(), None, None);
        }
    }
    if let Some((x, y)) = ctx.rule("max_board_size", ctx.rules.max_board_size.map(|v| v.0)).and(ctx.rules.max_board_size) {
        if long > nm(x.max(y)) + TOL || short > nm(x.min(y)) + TOL {
            ctx.push("board-size", Severity::Error, format!("the board is {} x {} mm; the largest is {} x {} mm", mm(w), mm(h), x, y), vec![ItemRef::Outline], b.center(), None, None);
        }
    }
    let cutouts: Vec<Vec<V>> = bg::cutout_polygons(design).iter().map(|c| c.iter().map(|p| p.v()).collect()).collect();
    let segments = bg::edge_segments(design);
    let required = ctx.rule("min_copper_to_edge", ctx.rules.min_copper_to_edge);
    let one = |ctx: &mut Ctx, item: &ItemRef, shape: &Shape, what: &str| {
        let c = shape.center();
        if !point_in_polygon(c, &outline) || cutouts.iter().any(|cut| point_in_polygon(c, cut) && !cut.iter().any(|p| *p == c)) {
            ctx.push("outside-board", Severity::Error, format!("{what} {item} is not on the board"), vec![item.clone()], c, None, None);
            return;
        }
        let mut best = f64::INFINITY;
        let mut near = c;
        for (a, e) in &segments {
            let edge = Shape::capsule(*a, *e, 0.0);
            let gap = shape.gap(&edge);
            if gap < best {
                best = gap;
                near = edge.nearest_core_point(c);
            }
        }
        match required {
            Some(required) if best < required - TOL => {
                ctx.push(
                    "edge-clearance",
                    Severity::Error,
                    format!("{what} {item} is {} mm from the board edge; the minimum is {} mm", mm(best.max(0.0)), mm(required)),
                    vec![item.clone(), ItemRef::Outline],
                    near,
                    Some(best.max(0.0)),
                    Some(required),
                );
            }
            None if best <= TOL => {
                ctx.push("outside-board", Severity::Error, format!("{what} {item} crosses the board edge"), vec![item.clone(), ItemRef::Outline], near, None, None);
            }
            _ => {}
        }
    };
    for item in items {
        one(ctx, &item.item, &item.shape, "copper of");
    }
    for h in holes {
        one(ctx, &h.item, &h.shape, "hole of");
    }
}

fn track_width(ctx: &mut Ctx, design: &Design) {
    let min = ctx.rule("min_track_width", ctx.rules.min_track_width);
    let rec = ctx.recommended.min_track_width;
    for (index, t) in design.board.tracks.iter().enumerate() {
        let item = ItemRef::Track { index, uuid: t.uuid.clone() };
        let at = t.start.v().add(t.end.v()).scale(0.5);
        ctx.minimum("track-width", "width", &item, at, t.width as f64, min, rec);
    }
}

fn silk_checks(ctx: &mut Ctx, design: &Design, mask_expansion: f64) {
    let (strokes, regions) = bg::silk(design);
    let openings = bg::openings(design, false, nm(mask_expansion) as i64);
    let clearance = ctx.rule("min_silk_to_pad", ctx.rules.min_silk_to_pad);
    let min_width = ctx.rule("min_silk_width", ctx.rules.min_silk_width);
    let min_height = ctx.rule("min_silk_text_height", ctx.rules.min_silk_text_height);
    let reach = clearance.unwrap_or(0.0);
    // (silk owner, pad) -> smallest gap
    let mut worst: BTreeMap<(String, ItemRef), (f64, V)> = BTreeMap::new();
    let boxes: Vec<BBox> = openings.iter().map(|o| o.shape.bbox()).collect();
    let mut test = |shape: Shape, reference: &str, front: bool| {
        let sb = shape.bbox();
        for (i, o) in openings.iter().enumerate() {
            if o.front != front || sb.gap(boxes[i]) > reach {
                continue;
            }
            let gap = shape.gap(&o.shape);
            if gap < reach - TOL || gap < -TOL {
                let e = worst.entry((reference.to_string(), o.item.clone())).or_insert((f64::INFINITY, shape.center()));
                if gap < e.0 {
                    *e = (gap, midpoint(&shape, &o.shape));
                }
            }
        }
    };
    for s in &strokes {
        test(Shape::capsule(s.a, s.b, s.width / 2.0), &s.reference, s.front);
    }
    for r in &regions {
        // A filled legend area: test its edges as zero-width strokes and
        // its first corner for a pad that lies wholly inside it.
        for i in 0..r.pts.len() {
            test(Shape::capsule(r.pts[i], r.pts[(i + 1) % r.pts.len()], 0.0), &r.reference, r.front);
        }
    }
    for ((reference, pad), (gap, at)) in worst {
        let silk = ItemRef::Silk { reference };
        if gap < -TOL {
            ctx.push("silk-over-pad", Severity::Error, format!("{silk} prints over {pad}"), vec![silk, pad], at, Some(0.0), clearance);
        } else if let Some(required) = clearance {
            ctx.push(
                "silk-pad-clearance",
                Severity::Warning,
                format!("{silk} is {} mm from {pad}; the fabricator asks for {} mm (the export trims the legend back)", mm(gap), mm(required)),
                vec![silk, pad],
                at,
                Some(gap),
                Some(required),
            );
        }
    }
    // Legend off the board is not printed, and text there is lost.
    let outline: Vec<V> = design.board.outline.iter().map(|p| p.v()).collect();
    if outline.len() >= 3 {
        let mut off: BTreeMap<String, V> = BTreeMap::new();
        for s in &strokes {
            for p in [s.a, s.b] {
                if !point_in_polygon(p, &outline) {
                    off.entry(s.reference.clone()).or_insert(p);
                }
            }
        }
        for (reference, at) in off {
            let silk = ItemRef::Silk { reference };
            ctx.push("silk-outside-board", Severity::Warning, format!("{silk} runs off the board"), vec![silk, ItemRef::Outline], at, None, None);
        }
    }
    let mut thin: BTreeMap<String, (f64, V)> = BTreeMap::new();
    if let Some(min) = min_width {
        for s in strokes.iter().filter(|s| s.width < min - TOL) {
            let e = thin.entry(s.reference.clone()).or_insert((f64::INFINITY, s.a));
            if s.width < e.0 {
                *e = (s.width, s.a);
            }
        }
        for (reference, (width, at)) in thin {
            let silk = ItemRef::Silk { reference };
            ctx.push("silk-width", Severity::Warning, format!("{silk} has lines {} mm wide; the minimum is {} mm", mm(width), mm(min)), vec![silk], at, Some(width), Some(min));
        }
    }
    if let Some(min) = min_height {
        for c in &design.components {
            let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
            for p in fp.properties.iter().filter(|p| !p.hide && (p.layer == pp_eda_core::F_SILK || p.layer == pp_eda_core::B_SILK)) {
                let height = p.style.as_ref().map(|s| s.size.0).unwrap_or(1_000_000) as f64;
                if height < min - TOL {
                    let silk = ItemRef::Silk { reference: c.reference.clone() };
                    let at = pp_eda_core::geom::place(p.at.v(), placement.at, placement.rotation);
                    ctx.push("silk-text-height", Severity::Warning, format!("{silk}: text is {} mm high; the minimum is {} mm", mm(height), mm(min)), vec![silk], at, Some(height), Some(min));
                }
            }
        }
    }
}

fn courtyard_checks(ctx: &mut Ctx, design: &Design) {
    let yards = bg::courtyards(design);
    let boxes: Vec<BBox> = yards.iter().map(|y| BBox::of(&y.hull)).collect();
    let mut found = Vec::new();
    sweep_pairs(&boxes, 0.0, |i, j| {
        if yards[i].front != yards[j].front || yards[i].reference == yards[j].reference {
            return;
        }
        let sep = convex_separation(&yards[i].hull, &yards[j].hull);
        // A micrometre of grace: courtyards drawn edge to edge may touch.
        if sep < -1_000.0 {
            found.push((i, j, -sep));
        }
    });
    found.sort_by(|x, y| (x.0, x.1).cmp(&(y.0, y.1)));
    for (i, j, depth) in found {
        let (a, b) = (&yards[i], &yards[j]);
        let at = boxes[i].center().add(boxes[j].center()).scale(0.5);
        ctx.push(
            "courtyard-overlap",
            Severity::Error,
            format!("courtyards of {} and {} overlap by {} mm", a.reference, b.reference, mm(depth)),
            vec![ItemRef::Component { reference: a.reference.clone() }, ItemRef::Component { reference: b.reference.clone() }],
            at,
            Some(depth),
            None,
        );
    }
}

fn connectivity_checks(ctx: &mut Ctx, design: &Design, items: &[CopperItem]) -> usize {
    let c = bg::connectivity(design, items);
    let mut unrouted = 0;
    let centre: BTreeMap<&ItemRef, V> = items.iter().map(|i| (&i.item, i.shape.center())).collect();
    for (net, groups) in &c.groups {
        if groups.len() < 2 {
            continue;
        }
        unrouted += groups.len() - 1;
        let reps: Vec<ItemRef> = groups.iter().map(|g| g[0].clone()).collect();
        let at = centre.get(&reps[0]).copied().unwrap_or_default();
        ctx.push(
            "unconnected",
            Severity::Error,
            format!("net {net} is in {} separate pieces ({} connection(s) missing): {}", groups.len(), groups.len() - 1, reps.iter().map(|r| r.to_string()).collect::<Vec<_>>().join(", ")),
            std::iter::once(ItemRef::Net { name: net.clone() }).chain(reps).collect(),
            at,
            None,
            None,
        );
    }
    for item in &c.dangling {
        let at = centre.get(item).copied().unwrap_or_default();
        ctx.push("dangling-copper", Severity::Warning, format!("{item} reaches no pad"), vec![item.clone()], at, None, None);
    }
    unrouted
}

/// Options that are not the fabricator's to set.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct DrcOptions {
    /// Skip the legend, courtyard and connectivity checks: copper and
    /// holes only. What the routing view asks for while a board is drawn.
    pub copper_only: bool,
}


pub fn drc(design: &Design, profile: &Profile) -> Report {
    drc_with(design, profile, &DrcOptions::default())
}

pub fn drc_with(design: &Design, profile: &Profile, options: &DrcOptions) -> Report {
    let mut ctx = Ctx { out: Vec::new(), skipped: Vec::new(), rules: &profile.rules, recommended: &profile.recommended };
    if let Err(why) = bg::validate_footprint_cutouts(design) {
        ctx.push("footprint-edge", Severity::Error, why, vec![ItemRef::Outline], V::default(), None, None);
    }
    let items = bg::copper_items(design);
    let holes = bg::holes(design);
    copper_clearance(&mut ctx, design, &items);
    hole_checks(&mut ctx, &items, &holes);
    edge_checks(&mut ctx, design, &items, &holes);
    track_width(&mut ctx, design);
    let mut unrouted = 0;
    if !options.copper_only {
        silk_checks(&mut ctx, design, profile.mask_expansion);
        courtyard_checks(&mut ctx, design);
        unrouted = connectivity_checks(&mut ctx, design, &items);
    }
    let mut counted = BTreeMap::new();
    for v in &ctx.out {
        *counted.entry(v.rule.clone()).or_default() += 1;
    }
    let kinds = |kind: CopperKind| items.iter().filter(|i| i.kind == kind).count();
    counted.insert("_pads".into(), kinds(CopperKind::SmdPad) + kinds(CopperKind::ThroughPad));
    counted.insert("_tracks".into(), kinds(CopperKind::Track));
    counted.insert("_vias".into(), kinds(CopperKind::Via));
    counted.insert("_holes".into(), holes.len());
    Report {
        profile: profile.id.clone(),
        errors: ctx.out.iter().filter(|v| v.severity == Severity::Error).count(),
        warnings: ctx.out.iter().filter(|v| v.severity == Severity::Warning).count(),
        unrouted,
        violations: ctx.out,
        skipped: ctx.skipped,
        counted,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use pp_eda_core::model::*;

    fn profile() -> Profile {
        Profile::from_json(include_str!("../../../profiles/jlcpcb-2layer-1oz.json")).unwrap()
    }

    fn smd(number: &str, x: i64, y: i64) -> Pad {
        Pad { number: number.into(), at: Pt::new(x, y), size: (1_000_000, 1_200_000), layers: vec![F_CU.into(), F_MASK.into(), F_PASTE.into()], ..Default::default() }
    }

    fn part(reference: &str, x: i64, y: i64) -> Component {
        let yard = |a: (i64, i64), b: (i64, i64)| Graphic { kind: GraphicKind::Line { start: Pt::new(a.0, a.1), end: Pt::new(b.0, b.1) }, layer: F_CRTYD.into(), width: 50_000, ..Default::default() };
        let (cx, cy) = (1_700_000, 1_000_000);
        Component {
            reference: reference.into(),
            pins: vec![Pin { number: "1".into(), ..Default::default() }, Pin { number: "2".into(), ..Default::default() }],
            footprint: Some(Footprint {
                name: "R".into(),
                layer: F_CU.into(),
                pads: vec![smd("1", -1_000_000, 0), smd("2", 1_000_000, 0)],
                graphics: vec![yard((-cx, -cy), (cx, -cy)), yard((cx, -cy), (cx, cy)), yard((cx, cy), (-cx, cy)), yard((-cx, cy), (-cx, -cy))],
                ..Default::default()
            }),
            placement: Some(Placement { at: Pt::new(x, y), rotation: 0, side: Side::Front }),
            ..Default::default()
        }
    }

    /// Two resistors in series, routed, on a 20 x 10 mm board: clean.
    fn board() -> Design {
        let mut d = Design::new("drc");
        d.components.push(part("R1", 5_000_000, 5_000_000));
        d.components.push(part("R2", 12_000_000, 5_000_000));
        let node = |r: &str, p: &str| Node { reference: r.into(), pin: p.into() };
        d.nets.push(Net { name: "MID".into(), class: String::new(), nodes: vec![node("R1", "2"), node("R2", "1")] });
        d.nets.push(Net { name: "IN".into(), class: String::new(), nodes: vec![node("R1", "1")] });
        d.nets.push(Net { name: "OUT".into(), class: String::new(), nodes: vec![node("R2", "2")] });
        d.board.outline = vec![Pt::new(0, 0), Pt::new(20_000_000, 0), Pt::new(20_000_000, 10_000_000), Pt::new(0, 10_000_000)];
        d.board.tracks.push(Track { start: Pt::new(6_000_000, 5_000_000), end: Pt::new(11_000_000, 5_000_000), width: 250_000, layer: F_CU.into(), net: "MID".into(), ..Default::default() });
        d.normalize();
        d
    }

    fn rules_hit(report: &Report) -> Vec<&str> {
        let mut v: Vec<&str> = report.violations.iter().filter(|v| v.severity == Severity::Error).map(|v| v.rule.as_str()).collect();
        v.dedup();
        v
    }

    #[test]
    fn a_clean_board_is_clean() {
        let report = drc(&board(), &profile());
        assert!(report.clean(), "{:#?}", report.violations);
        assert_eq!(report.unrouted, 0);
        assert_eq!(report.counted["_pads"], 4);
        assert!(report.skipped.is_empty(), "{:?}", report.skipped);
    }

    #[test]
    fn each_rule_fires_on_its_own_fault() {
        let p = profile();
        // Clearance: a foreign track 0.1 mm from R1's pad 2 (class clearance 0.2).
        let mut d = board();
        d.board.tracks.push(Track { start: Pt::new(5_000_000, 5_800_000), end: Pt::new(7_000_000, 5_800_000), width: 200_000, layer: F_CU.into(), net: "OUT".into(), ..Default::default() });
        let r = drc(&d, &p);
        let v = r.violations.iter().find(|v| v.rule == "clearance").expect("clearance");
        assert_eq!((v.actual, v.required), (Some(0.1), Some(0.2)));
        // Short: the same track through the pad.
        d.board.tracks[1].start.y = 5_300_000;
        d.board.tracks[1].end.y = 5_300_000;
        assert!(rules_hit(&drc(&d, &p)).contains(&"short"));
        // The same copper on the other layer bothers nobody.
        d.board.tracks[1].layer = B_CU.into();
        let r = drc(&d, &p);
        assert!(!rules_hit(&r).contains(&"short") && !rules_hit(&r).contains(&"clearance"));
        assert!(r.violations.iter().any(|v| v.rule == "dangling-copper"));

        // Track width.
        let mut d = board();
        d.board.tracks[0].width = 90_000;
        assert_eq!(rules_hit(&drc(&d, &p)), ["track-width"]);

        // Unconnected.
        let mut d = board();
        d.board.tracks.clear();
        let r = drc(&d, &p);
        assert_eq!(rules_hit(&r), ["unconnected"]);
        assert_eq!(r.unrouted, 1);

        // Edge clearance and outside the board.
        let mut d = board();
        d.components[0].placement.as_mut().unwrap().at = Pt::new(1_600_000, 5_000_000);
        d.board.tracks[0].start.x = 2_600_000;
        let r = drc(&d, &p);
        let v = r.violations.iter().find(|v| v.rule == "edge-clearance").expect("edge");
        assert_eq!((v.actual, v.required), (Some(0.1), Some(0.2)));
        d.components[0].placement.as_mut().unwrap().at = Pt::new(-3_000_000, 5_000_000);
        assert!(rules_hit(&drc(&d, &p)).contains(&"outside-board"));

        // Courtyards.
        let mut d = board();
        d.components[1].placement.as_mut().unwrap().at = Pt::new(8_000_000, 5_000_000);
        d.board.tracks.clear();
        let r = drc(&d, &p);
        let v = r.violations.iter().find(|v| v.rule == "courtyard-overlap").expect("courtyard");
        assert_eq!(v.actual, Some(0.4));

        // Vias: drill, ring, hole to hole, hole to track.
        let mut d = board();
        let via = |x: i64, y: i64, dia: i64, drill: i64, net: &str| Via { at: Pt::new(x, y), diameter: dia, drill, layers: vec![F_CU.into(), B_CU.into()], net: net.into(), ..Default::default() };
        d.board.vias.push(via(8_000_000, 5_000_000, 600_000, 300_000, "MID"));
        assert!(drc(&d, &p).clean());
        d.board.vias[0] = via(8_000_000, 5_000_000, 180_000, 100_000, "MID");
        let r = drc(&d, &p);
        assert_eq!(rules_hit(&r), ["drill-size", "annular-ring"]);
        assert_eq!(r.violations.iter().filter(|v| v.rule == "annular-ring" && v.severity == Severity::Error).count(), 2, "ring and diameter");
        d.board.vias[0] = via(8_000_000, 5_000_000, 600_000, 300_000, "MID");
        d.board.vias.push(via(8_450_000, 5_000_000, 600_000, 300_000, "MID"));
        let r = drc(&d, &p);
        let v = r.violations.iter().find(|v| v.rule == "hole-to-hole").expect("hole to hole");
        assert_eq!((v.actual, v.required), (Some(0.15), Some(0.2)));
        d.board.vias.pop();
        d.board.tracks.push(Track { start: Pt::new(7_000_000, 5_500_000), end: Pt::new(9_000_000, 5_500_000), width: 200_000, layer: B_CU.into(), net: "OUT".into(), ..Default::default() });
        let r = drc(&d, &p);
        assert!(r.violations.iter().any(|v| v.rule == "clearance"), "via pad to a bottom track, 0.1 mm apart");
        assert!(!r.violations.iter().any(|v| v.rule == "hole-clearance"), "the hole is 0.25 mm away");
        d.board.vias[0].diameter = 400_000;
        d.board.tracks[1].start.y = 5_440_000;
        d.board.tracks[1].end.y = 5_440_000;
        let r = drc(&d, &p);
        let v = r.violations.iter().find(|v| v.rule == "hole-clearance").expect("hole clearance");
        assert_eq!((v.actual, v.required), (Some(0.19), Some(0.2)));
    }

    #[test]
    fn through_hole_rings_and_recommendations() {
        let p = profile();
        let mut d = board();
        let fp = d.components[0].footprint.as_mut().unwrap();
        let tht = |size: i64, drill: i64| Pad { number: "1".into(), kind: PadKind::ThruHole, shape: PadShape::Circle, at: Pt::new(-1_000_000, 0), size: (size, size), drill: Some(Drill { w: drill, h: drill, ..Default::default() }), layers: vec!["*.Cu".into(), "*.Mask".into()], ..Default::default() };
        fp.pads[0] = tht(1_500_000, 1_000_000);
        assert!(drc(&d, &p).clean(), "0.25 mm ring is the recommendation");
        d.components[0].footprint.as_mut().unwrap().pads[0] = tht(1_400_000, 1_000_000);
        let r = drc(&d, &p);
        assert!(r.clean());
        let v = r.violations.iter().find(|v| v.rule == "annular-ring").expect("warning");
        assert_eq!((v.severity, v.actual, v.required), (Severity::Warning, Some(0.2), Some(0.25)));
        d.components[0].footprint.as_mut().unwrap().pads[0] = tht(1_300_000, 1_000_000);
        let r = drc(&d, &p);
        assert_eq!(rules_hit(&r), ["annular-ring"]);
    }

    #[test]
    fn legend_over_a_pad_is_an_error_and_near_a_pad_a_warning() {
        let p = profile();
        let mut d = board();
        let line = |y: i64| Graphic { kind: GraphicKind::Line { start: Pt::new(-2_000_000, y), end: Pt::new(2_000_000, y), }, layer: F_SILK.into(), width: 150_000, ..Default::default() };
        d.components[0].footprint.as_mut().unwrap().graphics.push(line(-750_000));
        let r = drc(&d, &p);
        assert!(r.clean());
        let v = r.violations.iter().find(|v| v.rule == "silk-pad-clearance").expect("near");
        assert_eq!((v.actual, v.required), (Some(0.075), Some(0.15)));
        d.components[0].footprint.as_mut().unwrap().graphics.push(line(0));
        let r = drc(&d, &p);
        assert_eq!(rules_hit(&r), ["silk-over-pad"]);
        // A thin line is a warning; one finding per component.
        d.components[0].footprint.as_mut().unwrap().graphics.pop();
        d.components[0].footprint.as_mut().unwrap().graphics[4].width = 100_000;
        let r = drc(&d, &p);
        assert_eq!(r.violations.iter().filter(|v| v.rule == "silk-width").count(), 1);
    }

    #[test]
    fn a_rule_without_a_number_is_skipped_and_said_so() {
        let pcbway = Profile::from_json(include_str!("../../../profiles/pcbway-2layer-standard.json")).unwrap();
        let mut d = board();
        d.components[0].placement.as_mut().unwrap().at = Pt::new(1_600_000, 5_000_000);
        d.board.tracks[0].start.x = 2_600_000;
        let r = drc(&d, &pcbway);
        assert!(r.clean(), "PCBWay publishes no edge clearance: {:#?}", r.violations);
        for rule in ["min_copper_to_edge", "min_via_hole_to_hole", "min_silk_to_pad"] {
            assert!(r.skipped.iter().any(|s| s == rule), "{rule} in {:?}", r.skipped);
        }
        // Copper over the edge is wrong whatever the fabricator publishes.
        d.components[0].placement.as_mut().unwrap().at = Pt::new(1_400_000, 5_000_000);
        d.board.tracks[0].start.x = 2_400_000;
        assert!(rules_hit(&drc(&d, &pcbway)).contains(&"outside-board"));
        let copper = drc_with(&board(), &pcbway, &DrcOptions { copper_only: true });
        assert!(copper.clean());
    }
}
