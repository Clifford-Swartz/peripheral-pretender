// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Serializable presentation geometry derived from the exact same kernel as DRC/CAM.
use crate::{board_geom as bg, Design, Placement, Pt};
use crate::geom::{Shape, V};
use serde::Serialize;
use std::collections::BTreeMap;

#[derive(Serialize)]
pub struct Primitive { pub points: Vec<[f64; 2]>, pub radius: f64 }
impl From<&Shape> for Primitive {
    fn from(s: &Shape) -> Self { Self { points: s.pts.iter().map(|p| [p.x, p.y]).collect(), radius: s.r } }
}
#[derive(Serialize)]
pub struct Copper { pub item: bg::ItemRef, pub net: String, pub front: bool, pub back: bool, pub shape: Primitive }
#[derive(Serialize)]
pub struct Hole { pub item: bg::ItemRef, pub plated: bool, pub shape: Primitive }
#[derive(Serialize)]
pub struct Stroke { pub reference: String, pub front: bool, pub start: [f64; 2], pub end: [f64; 2], pub width: f64 }
#[derive(Serialize)]
pub struct Region { pub reference: String, pub front: bool, pub points: Vec<[f64; 2]> }
#[derive(Serialize)]
pub struct Component { pub reference: String, pub value: String, pub placement: Placement, pub bounds: [f64; 4] }
#[derive(Serialize)]
pub struct Cutout { pub reference: Option<String>, pub points: Vec<Pt> }
#[derive(Serialize)]
pub struct Scene {
    pub units: &'static str, pub outline: Vec<Pt>, pub cutouts: Vec<Cutout>,
    pub copper: Vec<Copper>, pub holes: Vec<Hole>, pub strokes: Vec<Stroke>, pub regions: Vec<Region>, pub components: Vec<Component>,
}

pub fn build(design: &Design) -> Result<Scene, String> {
    bg::validate_footprint_cutouts(design)?;
    let mut bounds: BTreeMap<String, [f64; 4]> = BTreeMap::new();
    let mut include = |reference: &str, shape: &Shape| {
        let b = shape.bbox();
        let a = bounds.entry(reference.into()).or_insert([b.min.x, b.min.y, b.max.x, b.max.y]);
        a[0] = a[0].min(b.min.x); a[1] = a[1].min(b.min.y); a[2] = a[2].max(b.max.x); a[3] = a[3].max(b.max.y);
    };
    let copper = bg::copper_items(design).into_iter().map(|c| {
        if let bg::ItemRef::Pad { reference, .. } = &c.item { include(reference, &c.shape); }
        Copper { item: c.item, net: c.net, front: c.front, back: c.back, shape: Primitive::from(&c.shape) }
    }).collect();
    let holes = bg::holes(design).into_iter().map(|h| {
        if let bg::ItemRef::Pad { reference, .. } = &h.item { include(reference, &h.shape); }
        Hole { item: h.item, plated: h.plated, shape: Primitive::from(&h.shape) }
    }).collect();
    let (strokes, regions) = bg::silk(design);
    let mut cutouts: Vec<_> = design.board.cutouts.iter().map(|p| Cutout { reference: None, points: p.clone() }).collect();
    let components = design.components.iter().filter_map(|c| {
        let at = c.placement.as_ref()?;
        c.footprint.as_ref()?;
        cutouts.extend(bg::component_cutouts(c).into_iter().map(|p| Cutout { reference: Some(c.reference.clone()), points: p }));
        Some(Component { reference: c.reference.clone(), value: c.value.clone(), placement: at.clone(),
            bounds: bounds.get(&c.reference).copied().unwrap_or([at.at.x as f64 - 1e6, at.at.y as f64 - 1e6, at.at.x as f64 + 1e6, at.at.y as f64 + 1e6]) })
    }).collect();
    let xy = |v: V| [v.x, v.y];
    Ok(Scene { units: "nm", outline: design.board.outline.clone(), cutouts, copper, holes, components,
        strokes: strokes.into_iter().map(|s| Stroke { reference: s.reference, front: s.front, start: xy(s.a), end: xy(s.b), width: s.width }).collect(),
        regions: regions.into_iter().map(|s| Region { reference: s.reference, front: s.front, points: s.pts.into_iter().map(xy).collect() }).collect() })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Footprint, Pad, Side};
    #[test]
    fn scene_uses_world_geometry_and_stable_pad_identity() {
        let mut d = Design::new("view");
        d.components.push(crate::Component { reference: "R1".into(), footprint: Some(Footprint { pads: vec![Pad {
            number: "1".into(), at: Pt::new(1_000_000, 0), size: (1_000_000, 2_000_000), layers: vec!["F.Cu".into()], ..Default::default()
        }], ..Default::default() }), placement: Some(Placement { at: Pt::new(5_000_000, 6_000_000), rotation: 90_000, side: Side::Front }), ..Default::default() });
        let scene = build(&d).unwrap();
        let expected = bg::copper_items(&d);
        assert_eq!(scene.copper[0].shape.points, expected[0].shape.pts.iter().map(|p| [p.x, p.y]).collect::<Vec<_>>());
        assert_eq!(scene.components[0].bounds, [4_000_000.0, 4_500_000.0, 6_000_000.0, 5_500_000.0]);
        assert!(matches!(&scene.copper[0].item, bg::ItemRef::Pad { reference, number, .. } if reference == "R1" && number == "1"));
    }
}
