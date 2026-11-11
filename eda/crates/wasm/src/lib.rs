// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The EDA core for the browser: the same checks as the Python binding and
//! the geometry queries a board view needs, as a WebAssembly module. All
//! values cross as JSON text. No file system: a footprint library is
//! passed in as `{name: .kicad_mod text}`.
//!
//! `api` is plain Rust and is tested natively; the `wasm_bindgen` exports
//! at the bottom only wrap it.

pub mod api {
    use pp_eda_checks::{DrcOptions, Profile};
    use pp_eda_core::board_geom::{self as bg, ItemRef};
    use pp_eda_core::geom::{Shape, V};
    use pp_eda_core::model::Design;
    use pp_eda_formats::library::Library;
    use pp_eda_formats::project;
    use serde_json::{json, Value};
    use std::collections::BTreeMap;

    fn out(v: Value) -> Result<String, String> {
        serde_json::to_string(&v).map_err(|e| e.to_string())
    }

    pub fn version() -> String {
        pp_eda_core::VERSION.to_string()
    }

    /// DRC report of a design under a profile.
    pub fn check(design: &str, profile: &str, copper_only: bool) -> Result<String, String> {
        let report = pp_eda_checks::drc_with(&Design::from_json(design)?, &Profile::from_json(profile)?, &DrcOptions { copper_only });
        serde_json::to_string(&report).map_err(|e| e.to_string())
    }

    pub fn erc(design: &str) -> Result<String, String> {
        serde_json::to_string(&pp_eda_checks::erc(&Design::from_json(design)?)).map_err(|e| e.to_string())
    }

    fn library(footprints: &str) -> Result<Library, String> {
        let texts: BTreeMap<String, String> = serde_json::from_str(footprints).map_err(|e| format!("footprints: {e}"))?;
        let mut lib = Library::default();
        for (name, text) in &texts {
            let (group, stem) = name.rsplit_once(':').unwrap_or(("", name));
            lib.add(group, stem, text)?;
        }
        Ok(lib)
    }

    /// The workspace's project graph as a design, with the map from the
    /// design's items back to the graph's ids: {"design", "map", "issues"}.
    pub fn from_project(project_json: &str, footprints: &str) -> Result<String, String> {
        let read = project::read_project(project_json, &library(footprints)?)?;
        out(json!({"design": read.design, "map": read.map, "issues": read.issues}))
    }

    /// One call for a board view: the graph and the footprints in, the
    /// copper check out, with the same map: {"report", "map", "issues"}.
    pub fn check_project(project_json: &str, footprints: &str, profile: &str, copper_only: bool) -> Result<String, String> {
        let read = project::read_project(project_json, &library(footprints)?)?;
        let report = pp_eda_checks::drc_with(&read.design, &Profile::from_json(profile)?, &DrcOptions { copper_only });
        out(json!({"report": report, "map": read.map, "issues": read.issues}))
    }

    fn shape_json(s: &Shape) -> Value {
        json!({"points": s.pts.iter().map(|p| [p.x.round() as i64, p.y.round() as i64]).collect::<Vec<_>>(), "radius": s.r.round() as i64})
    }

    /// Every piece of copper as the shape the checks use: a polygon in
    /// nanometres grown by a radius. [{"item", "net", "front", "back",
    /// "points", "radius"}]. Enough to draw pads exactly and to highlight.
    pub fn copper_shapes(design: &str) -> Result<String, String> {
        let design = Design::from_json(design)?;
        let items: Vec<Value> = bg::copper_items(&design)
            .iter()
            .map(|i| {
                let mut v = shape_json(&i.shape);
                v["item"] = json!(i.item);
                v["net"] = json!(i.net);
                v["front"] = json!(i.front);
                v["back"] = json!(i.back);
                v
            })
            .collect();
        out(json!(items))
    }

    /// The connections still to make: for each net in pieces, the
    /// shortest links that would join its islands. [{"net", "from", "to",
    /// "from_item", "to_item"}], points in nanometres.
    pub fn ratsnest(design: &str) -> Result<String, String> {
        let design = Design::from_json(design)?;
        let items = bg::copper_items(&design);
        let centre: BTreeMap<&ItemRef, V> = items.iter().map(|i| (&i.item, i.shape.center())).collect();
        let c = bg::connectivity(&design, &items);
        let mut lines = Vec::new();
        for (net, groups) in &c.groups {
            if groups.len() < 2 {
                continue;
            }
            // Prim over the islands, by the closest pair of pad centres.
            let mut joined = vec![0usize];
            while joined.len() < groups.len() {
                let mut best: Option<(f64, usize, &ItemRef, &ItemRef)> = None;
                for &a in &joined {
                    for (b, group) in groups.iter().enumerate() {
                        if joined.contains(&b) {
                            continue;
                        }
                        for pa in &groups[a] {
                            for pb in group {
                                let d = centre[pa].dist(centre[pb]);
                                if best.map(|x| d < x.0).unwrap_or(true) {
                                    best = Some((d, b, pa, pb));
                                }
                            }
                        }
                    }
                }
                let (_, b, pa, pb) = best.expect("an unjoined island exists");
                joined.push(b);
                let (p, q) = (centre[pa].pt(), centre[pb].pt());
                lines.push(json!({"net": net, "from": [p.x, p.y], "to": [q.x, q.y], "from_item": pa, "to_item": pb}));
            }
        }
        out(json!(lines))
    }

    /// What copper is at a point (nanometres) on a layer (`F.Cu`, `B.Cu`),
    /// within `slop`: the items, nearest first.
    pub fn hit_test(design: &str, x: f64, y: f64, layer: &str, slop: f64) -> Result<String, String> {
        let design = Design::from_json(design)?;
        let probe = Shape::circle(V::new(x, y), slop.max(0.0));
        let mut hits: Vec<(f64, Value)> = bg::copper_items(&design)
            .iter()
            .filter(|i| if layer == pp_eda_core::B_CU { i.back } else { i.front })
            .filter_map(|i| {
                let gap = probe.gap(&i.shape);
                (gap <= 0.0).then(|| (gap, json!({"item": i.item, "net": i.net})))
            })
            .collect();
        hits.sort_by(|a, b| a.0.total_cmp(&b.0));
        out(json!(hits.into_iter().map(|h| h.1).collect::<Vec<_>>()))
    }

    /// The free space between two pieces of copper, by their index in
    /// `copper_shapes`: {"gap"} in nanometres (negative when they overlap).
    pub fn gap(design: &str, a: usize, b: usize) -> Result<String, String> {
        let design = Design::from_json(design)?;
        let items = bg::copper_items(&design);
        let (ia, ib) = (items.get(a).ok_or("no such item")?, items.get(b).ok_or("no such item")?);
        out(json!({"gap": ia.shape.gap(&ib.shape).round() as i64, "same_net": ia.net == ib.net, "share_layer": ia.shares_layer(ib)}))
    }
}

#[cfg(target_arch = "wasm32")]
mod exports {
    use super::api;
    use wasm_bindgen::prelude::*;

    fn js(r: Result<String, String>) -> Result<String, JsError> {
        r.map_err(|e| JsError::new(&e))
    }

    #[wasm_bindgen]
    pub fn version() -> String {
        api::version()
    }
    #[wasm_bindgen]
    pub fn check(design: &str, profile: &str, copper_only: bool) -> Result<String, JsError> {
        js(api::check(design, profile, copper_only))
    }
    #[wasm_bindgen]
    pub fn erc(design: &str) -> Result<String, JsError> {
        js(api::erc(design))
    }
    #[wasm_bindgen]
    pub fn from_project(project_json: &str, footprints: &str) -> Result<String, JsError> {
        js(api::from_project(project_json, footprints))
    }
    #[wasm_bindgen]
    pub fn check_project(project_json: &str, footprints: &str, profile: &str, copper_only: bool) -> Result<String, JsError> {
        js(api::check_project(project_json, footprints, profile, copper_only))
    }
    #[wasm_bindgen]
    pub fn copper_shapes(design: &str) -> Result<String, JsError> {
        js(api::copper_shapes(design))
    }
    #[wasm_bindgen]
    pub fn ratsnest(design: &str) -> Result<String, JsError> {
        js(api::ratsnest(design))
    }
    #[wasm_bindgen]
    pub fn hit_test(design: &str, x: f64, y: f64, layer: &str, slop: f64) -> Result<String, JsError> {
        js(api::hit_test(design, x, y, layer, slop))
    }
    #[wasm_bindgen]
    pub fn gap(design: &str, a: usize, b: usize) -> Result<String, JsError> {
        js(api::gap(design, a, b))
    }
}

#[cfg(test)]
mod tests {
    use super::api;
    use serde_json::Value;

    fn golden() -> String {
        std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../examples/mc00_minimum/golden/design.json")).unwrap()
    }

    fn profile() -> String {
        std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../profiles/jlcpcb-2layer-1oz.json")).unwrap()
    }

    #[test]
    fn checks_and_queries_on_the_golden_board() {
        let design = golden();
        let report: Value = serde_json::from_str(&api::check(&design, &profile(), false).unwrap()).unwrap();
        assert_eq!((report["errors"].as_u64(), report["unrouted"].as_u64()), (Some(0), Some(0)));
        let shapes: Value = serde_json::from_str(&api::copper_shapes(&design).unwrap()).unwrap();
        assert_eq!(shapes.as_array().unwrap().len(), 102 + 234 + 18);
        assert_eq!(api::ratsnest(&design).unwrap(), "[]");
        // U1 sits at (22, 17) mm; pad 1 is at (-4.1625, -2.75) from it.
        let hits: Value = serde_json::from_str(&api::hit_test(&design, 17_837_500.0, 14_250_000.0, "F.Cu", 0.0).unwrap()).unwrap();
        assert_eq!(hits[0]["item"]["reference"], "U1");
        assert_eq!(hits[0]["item"]["number"], "1");
        assert_eq!(api::hit_test(&design, 17_837_500.0, 14_250_000.0, "B.Cu", 0.0).unwrap(), "[]");
        // Pads 1 and 2 of the TQFP: 0.5 mm pitch, 0.3 mm wide.
        let gap: Value = serde_json::from_str(&api::gap(&design, 0, 1).unwrap()).unwrap();
        assert!(gap["gap"].is_i64());
        // Take the copper away: every connection is in the ratsnest again.
        let mut d: Value = serde_json::from_str(&design).unwrap();
        d["board"]["tracks"] = serde_json::json!([]);
        d["board"]["vias"] = serde_json::json!([]);
        let lines: Value = serde_json::from_str(&api::ratsnest(&d.to_string()).unwrap()).unwrap();
        assert_eq!(lines.as_array().unwrap().len(), 53);
        assert!(api::check("{", &profile(), false).is_err());
    }
}
