// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Specctra DSN out and SES in: the exchange format external autorouters
//! take (Freerouting, Topola, TopoR). Coordinates are micrometres with Y
//! up; ours are nanometres with Y down, so Y is negated both ways.
//!
//! Written from the format as routers accept it (the Specctra design
//! language as documented with Freerouting, and DSN/SES files KiCad and
//! Freerouting exchange), not from any tool's source.
//!
//! What a DSN cannot say is left out and noted: zones are not sent, and a
//! rounded-rectangle pad is sent as its bounding rectangle (larger, so a
//! route that clears it clears the real pad).

use pp_eda_core::board_geom::pad_shape;
use pp_eda_core::geom::Pt;
use pp_eda_core::model::*;
use pp_eda_core::units::{format_decimal, parse_decimal, Nm};
use pp_eda_formats::sexpr::{list, q, sym, Sx};
use std::collections::BTreeMap;

fn um(v: Nm) -> Sx {
    sym(&format_decimal(v, 3))
}

fn via_name(diameter: Nm, drill: Nm) -> String {
    format!("Via[0-1]_{}:{}_um", format_decimal(diameter, 3), format_decimal(drill, 3))
}

fn padstack(pad: &Pad) -> (String, Sx) {
    let (w, h) = pad.size;
    let layers: Vec<&str> = [F_CU, B_CU].into_iter().filter(|l| pad.on_layer(l)).collect();
    let tag = match layers.as_slice() {
        [F_CU] => "T",
        [B_CU] => "B",
        _ => "A",
    };
    let (name, shape): (String, Box<dyn Fn(&str) -> Sx>) = match pad.shape {
        PadShape::Circle => (format!("Round[{tag}]Pad_{}_um", format_decimal(w, 3)), Box::new(move |l: &str| list("circle", vec![sym(l), um(w)]))),
        PadShape::Oval => {
            let r = w.min(h);
            let half = (w.max(h) - r) / 2;
            let (dx, dy) = if w >= h { (half, 0) } else { (0, half) };
            (format!("Oval[{tag}]Pad_{}x{}_um", format_decimal(w, 3), format_decimal(h, 3)), Box::new(move |l: &str| list("path", vec![sym(l), um(r), um(-dx), um(-dy), um(dx), um(dy)])))
        }
        _ => (format!("Rect[{tag}]Pad_{}x{}_um", format_decimal(w, 3), format_decimal(h, 3)), Box::new(move |l: &str| list("rect", vec![sym(l), um(-w / 2), um(-h / 2), um(w / 2), um(h / 2)]))),
    };
    let mut items = vec![q(&name)];
    for l in &layers {
        items.push(list("shape", vec![shape(l)]));
    }
    items.push(list("attach", vec![sym("off")]));
    (name, list("padstack", items))
}

/// Write the design as a Specctra DSN: outline, layers, parts and their
/// pads, nets, net classes with their widths and clearances.
pub fn write_dsn(design: &Design) -> Result<String, String> {
    pp_eda_core::board_geom::validate_footprint_cutouts(design)?;
    let default = design.net_class("");
    let mut structure = vec![
        list("layer", vec![sym(F_CU), list("type", vec![sym("signal")]), list("property", vec![list("index", vec![sym("0")])])]),
        list("layer", vec![sym(B_CU), list("type", vec![sym("signal")]), list("property", vec![list("index", vec![sym("1")])])]),
    ];
    let mut path = vec![sym("pcb"), sym("0")];
    for p in design.board.outline.iter().chain(design.board.outline.first()) {
        path.push(um(p.x));
        path.push(um(-p.y));
    }
    structure.push(list("boundary", vec![list("path", path)]));
    // Milling is a routing obstacle on every signal layer. Use a conservative
    // bounding rectangle expanded by 0.5 mm; native DRC still verifies the
    // actual polygon and the selected fabricator's edge clearance afterwards.
    for cut in pp_eda_core::board_geom::cutout_polygons(design) {
        let x0 = cut.iter().map(|p| p.x).min().unwrap_or(0) - 500_000;
        let x1 = cut.iter().map(|p| p.x).max().unwrap_or(0) + 500_000;
        let y0 = cut.iter().map(|p| p.y).min().unwrap_or(0) - 500_000;
        let y1 = cut.iter().map(|p| p.y).max().unwrap_or(0) + 500_000;
        structure.push(list("keepout", vec![q(""), list("rect", vec![sym("signal"), um(x0), um(-y1), um(x1), um(-y0)])]));
    }
    // NPTH alignment and mounting drills have no numbered copper padstack,
    // so they need explicit obstacles as well (including rotated slots).
    for hole in pp_eda_core::board_geom::holes(design).iter().filter(|h| !h.plated) {
        let b = hole.shape.bbox();
        let x0 = (b.min.x - 500_000.0).floor() as Nm;
        let x1 = (b.max.x + 500_000.0).ceil() as Nm;
        let y0 = (b.min.y - 500_000.0).floor() as Nm;
        let y1 = (b.max.y + 500_000.0).ceil() as Nm;
        structure.push(list("keepout", vec![q(""), list("rect", vec![sym("signal"), um(x0), um(-y1), um(x1), um(-y0)])]));
    }
    let mut vias: BTreeMap<String, (Nm, Nm)> = BTreeMap::new();
    for c in &design.board.net_classes {
        vias.insert(via_name(c.via_diameter, c.via_drill), (c.via_diameter, c.via_drill));
    }
    structure.push(list("via", vias.keys().map(|n| q(n)).collect()));
    structure.push(list("rule", vec![list("width", vec![um(default.track_width)]), list("clearance", vec![um(default.clearance)])]));

    let mut placement: BTreeMap<String, Vec<Sx>> = BTreeMap::new();
    let mut images: BTreeMap<String, Sx> = BTreeMap::new();
    let mut stacks: BTreeMap<String, Sx> = BTreeMap::new();
    for c in &design.components {
        let (Some(fp), Some(place)) = (&c.footprint, &c.placement) else { continue };
        // One image per footprint name and pad set.
        let image = fp.name.clone();
        placement.entry(image.clone()).or_default().push(list(
            "place",
            vec![q(&c.reference), um(place.at.x), um(-place.at.y), sym(if place.side == Side::Front { "front" } else { "back" }), sym(&format_decimal(place.rotation as i64, 3)), list("PN", vec![q(&c.value)])],
        ));
        images.entry(image.clone()).or_insert_with(|| {
            let mut items = vec![q(&image)];
            for pad in fp.pads.iter().filter(|p| p.has_copper() && !p.number.is_empty()) {
                let (name, stack) = padstack(pad);
                stacks.entry(name.clone()).or_insert(stack);
                let mut pin = vec![q(&name)];
                if pad.rotation != 0 {
                    pin.push(list("rotate", vec![sym(&format_decimal(pad.rotation as i64, 3))]));
                }
                let offset = pad.drill.map(|d| d.offset).unwrap_or_default();
                let _ = (pad_shape, offset);
                pin.extend([q(&pad.number), um(pad.at.x), um(-pad.at.y)]);
                items.push(list("pin", pin));
            }
            list("image", items)
        });
    }
    for (name, (diameter, _)) in &vias {
        stacks.insert(name.clone(), list("padstack", vec![q(name), list("shape", vec![list("circle", vec![sym(F_CU), um(*diameter)])]), list("shape", vec![list("circle", vec![sym(B_CU), um(*diameter)])]), list("attach", vec![sym("off")])]));
    }
    let mut library: Vec<Sx> = images.into_values().collect();
    library.extend(stacks.into_values());

    let mut network = Vec::new();
    for net in &design.nets {
        // The hyphen separates two identifiers in Specctra's pin grammar.
        // Quoting the entire "R1-1" makes it one component identifier,
        // so an external router silently sees a board with netless pads.
        let pins: Vec<Sx> = net.nodes.iter().filter(|n| design.component(&n.reference).map(|c| c.footprint.is_some()).unwrap_or(false)).map(|n| {
            sym(&format!("{}-{}", q(&n.reference).to_pretty().trim(), q(&n.pin).to_pretty().trim()))
        }).collect();
        network.push(list("net", vec![q(&net.name), list("pins", pins)]));
    }
    for class in &design.board.net_classes {
        let mut items = vec![q(&class.name), q("")];
        for net in design.nets.iter().filter(|n| (if n.class.is_empty() { "Default" } else { &n.class }) == class.name) {
            items.push(q(&net.name));
        }
        items.push(list("circuit", vec![list("use_via", vec![q(&via_name(class.via_diameter, class.via_drill))])]));
        items.push(list("rule", vec![list("width", vec![um(class.track_width)]), list("clearance", vec![um(class.clearance)])]));
        network.push(list("class", items));
    }
    let pcb = list(
        "pcb",
        vec![
            q(&design.name),
            list("parser", vec![list("string_quote", vec![sym("\"")]), list("space_in_quoted_tokens", vec![sym("on")]), list("host_cad", vec![q("pp_eda")]), list("host_version", vec![q(pp_eda_core::VERSION)])]),
            list("resolution", vec![sym("um"), sym("1000")]),
            list("unit", vec![sym("um")]),
            list("structure", structure),
            list("placement", placement.into_iter().map(|(image, places)| list("component", std::iter::once(q(&image)).chain(places).collect())).collect()),
            list("library", library),
            list("network", network),
            list("wiring", vec![]),
        ],
    );
    Ok(pcb.to_pretty())
}

/// Write the design's tracks and vias as a Specctra session: what a
/// router returns. Used to hand a route to another tool, and to test the
/// reader.
pub fn write_ses(design: &Design) -> String {
    // A session has no unit of its own: with (resolution um 1000) every
    // number is a whole count of thousandths of a micrometre, a nanometre.
    let n = |v: Nm| sym(&v.to_string());
    let mut nets: BTreeMap<&str, Vec<Sx>> = BTreeMap::new();
    for t in &design.board.tracks {
        nets.entry(t.net.as_str()).or_default().push(list("wire", vec![list("path", vec![sym(&t.layer), n(t.width), n(t.start.x), n(-t.start.y), n(t.end.x), n(-t.end.y)])]));
    }
    for v in &design.board.vias {
        nets.entry(v.net.as_str()).or_default().push(list("via", vec![q(&via_name(v.diameter, v.drill)), n(v.at.x), n(-v.at.y)]));
    }
    let network: Vec<Sx> = nets.into_iter().map(|(name, items)| list("net", std::iter::once(q(name)).chain(items).collect())).collect();
    list(
        "session",
        vec![q(&design.name), list("routes", vec![list("resolution", vec![sym("um"), sym("1000")]), list("parser", vec![list("host_cad", vec![q("pp_eda")])]), list("network_out", network)])],
    )
    .to_pretty()
}

/// Read a Specctra session and return the design with its wires and vias
/// added. Nets the design does not have are an error: a session belongs
/// to the DSN it was routed from.
pub fn apply_ses(design: &Design, text: &str) -> Result<Design, String> {
    pp_eda_core::board_geom::validate_footprint_cutouts(design)?;
    // `(string_quote ")` holds a bare quote character; take it out before
    // the general parser sees it.
    let cleaned = text.replace("(string_quote \")", "(string_quote dq)");
    let root = Sx::parse(&cleaned)?;
    if root.head() != Some("session") {
        return Err("not a Specctra session: the file does not start with (session".into());
    }
    let routes = root.child("routes").ok_or("the session has no (routes ...)")?;
    let resolution = routes.child("resolution").ok_or("the session's routes give no resolution")?;
    let unit_nm: f64 = match resolution.atom(0) {
        Some("um") => 1_000.0,
        Some("mm") => 1_000_000.0,
        Some("mil") => 25_400.0,
        Some("inch") => 25_400_000.0,
        other => return Err(format!("session unit {other:?}")),
    };
    let per: f64 = resolution.atom(1).and_then(|v| v.parse().ok()).ok_or("session resolution")?;
    // With (resolution um 10) a value of 1 is a tenth of a micrometre.
    let nm = |text: &str| -> Result<Nm, String> {
        let v = parse_decimal(text, 6).ok_or_else(|| format!("session number '{text}'"))?;
        Ok((v as f64 / 1e6 * unit_nm / per).round() as Nm)
    };
    // Via padstacks: diameter from the session's library, drill from the
    // design's class with that via diameter.
    let mut stack_diameter: BTreeMap<String, Nm> = BTreeMap::new();
    if let Some(lib) = routes.child("library_out") {
        for ps in lib.children("padstack") {
            if let (Some(name), Some(d)) = (ps.atom(0), ps.child("shape").and_then(|s| s.child("circle")).and_then(|c| c.atom(1))) {
                stack_diameter.insert(name.to_string(), nm(d)?);
            }
        }
    }
    let mut out = design.clone();
    let network = routes.child("network_out").ok_or("the session has no (network_out ...)")?;
    for net in network.children("net") {
        let name = net.atom(0).ok_or("a session net without a name")?;
        if !design.nets.iter().any(|n| n.name == name) {
            return Err(format!("the session routes net '{name}', which the design does not have"));
        }
        let class = design.net_class(name);
        for item in net.items().iter().skip(1) {
            match item.head() {
                Some("wire") => {
                    let path = item.child("path").ok_or("a wire without a path")?;
                    let layer = path.atom(0).ok_or("a path without a layer")?;
                    if layer != F_CU && layer != B_CU {
                        return Err(format!("the session uses layer '{layer}'"));
                    }
                    let width = nm(path.atom(1).ok_or("a path without a width")?)?;
                    let coords: Vec<Nm> = path.items().iter().skip(2).filter_map(|a| a.as_atom()).map(&nm).collect::<Result<_, _>>()?;
                    if coords.len() < 4 || coords.len() % 2 != 0 {
                        return Err(format!("a path of net '{name}' has {} coordinates", coords.len()));
                    }
                    let pts: Vec<Pt> = coords.chunks(2).map(|c| Pt::new(c[0], -c[1])).collect();
                    for w in pts.windows(2) {
                        if w[0] != w[1] {
                            out.board.tracks.push(Track { start: w[0], end: w[1], width, layer: layer.to_string(), net: name.to_string(), ..Default::default() });
                        }
                    }
                }
                Some("via") => {
                    let stack = item.atom(0).ok_or("a via without a padstack")?;
                    let at = Pt::new(nm(item.atom(1).ok_or("via x")?)?, -nm(item.atom(2).ok_or("via y")?)?);
                    let diameter = stack_diameter.get(stack).copied().unwrap_or(class.via_diameter);
                    let drill = design.board.net_classes.iter().find(|c| c.via_diameter == diameter).map(|c| c.via_drill).unwrap_or(class.via_drill);
                    out.board.vias.push(Via { at, diameter, drill, layers: vec![F_CU.into(), B_CU.into()], net: name.to_string(), ..Default::default() });
                }
                _ => {}
            }
        }
    }
    out.normalize();
    Ok(out)
}
