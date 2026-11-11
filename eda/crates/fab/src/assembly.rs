// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Assembly files: the bill of materials and the placement (CPL, centroid)
//! file in the columns each fabricator's own sample uses.
//!
//! JLCPCB: BOM columns from Sample-BOM_JLCSMT.xlsx, linked from
//! https://jlcpcb.com/help/article/bill-of-materials-for-pcb-assembly
//! (fetched 2026-11-11, SHA-256 f6fa6b2c...d775a7a): `Comment`,
//! `Designator`, `Footprint`, `JLCPCB Part #（optional）`. CPL fields from
//! https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly
//! (fetched 2026-11-11): `Designator`, `Mid X`, `Mid Y`, `Layer`
//! (Top/Bottom), `Rotation`; millimetres; "Positive values are counter
//! clockwise". That page links no sample CPL, so the header spelling is the
//! page's field names.
//!
//! PCBWay: BOM columns from Sample_BOM_PCBWay.xlsx and centroid columns
//! from a-sample-of-PCBWay-Centroid-File.txt, both linked from
//! https://www.pcbway.com/assembly-file-requirements.html (fetched
//! 2026-11-11). "Only surface mounting parts are listed in the Centroid."
//!
//! Positions are in the fabrication frame (the Gerbers' frame). `Mid` is
//! the centre of the part's pads' bounding box, which for KiCad's surface
//! mount footprints is the footprint origin. Rotation is the model's
//! (KiCad's) angle; fabricators' reels do not all agree with KiCad's zero
//! orientation, so `rotation_offsets` can correct a footprint, and the
//! fabricator's placement preview is the check before an order is paid.

use crate::frame::Frame;
use pp_eda_core::board_geom::{pad_position, pad_shape};
use pp_eda_core::geom::BBox;
use pp_eda_core::model::{natural_key, Component, Design, Side};
use pp_eda_core::units::{fmt_mm, norm_deg};
use std::collections::BTreeMap;

fn csv_field(text: &str) -> String {
    if text.contains([',', '"', '\n', '\r']) {
        format!("\"{}\"", text.replace('"', "\"\""))
    } else {
        text.to_string()
    }
}

fn csv_row(fields: &[String]) -> String {
    let mut line = fields.iter().map(|f| csv_field(f)).collect::<Vec<_>>().join(",");
    line.push_str("\r\n");
    line
}

fn short_footprint(c: &Component) -> String {
    c.footprint.as_ref().map(|f| f.name.rsplit_once(':').map(|(_, n)| n.to_string()).unwrap_or_else(|| f.name.clone())).unwrap_or_default()
}

fn has_attr(c: &Component, attr: &str) -> bool {
    c.footprint.as_ref().map(|f| f.attr.iter().any(|a| a == attr)).unwrap_or(false)
}

fn in_bom(c: &Component) -> bool {
    !c.dnp && c.footprint.is_some() && !has_attr(c, "exclude_from_bom")
}

fn is_smd(c: &Component) -> bool {
    has_attr(c, "smd")
}

/// One BOM line: parts that share value, footprint and part numbers.
struct Line<'a> {
    parts: Vec<&'a Component>,
}

fn bom_lines(design: &Design) -> Vec<Line<'_>> {
    let mut groups: BTreeMap<(String, String, String, String, String), Vec<&Component>> = BTreeMap::new();
    for c in design.components.iter().filter(|c| in_bom(c)) {
        let fab: String = c.fab_parts.iter().map(|(k, v)| format!("{k}={v};")).collect();
        groups.entry((c.value.clone(), short_footprint(c), c.mpn.clone(), c.manufacturer.clone(), fab)).or_default().push(c);
    }
    let mut lines: Vec<Line> = groups.into_values().map(|parts| Line { parts }).collect();
    for l in &mut lines {
        l.parts.sort_by_key(|c| natural_key(&c.reference));
    }
    lines.sort_by_key(|l| natural_key(&l.parts[0].reference));
    lines
}

fn designators(parts: &[&Component]) -> String {
    parts.iter().map(|c| c.reference.as_str()).collect::<Vec<_>>().join(",")
}

pub const JLCPCB_BOM_HEADER: [&str; 4] = ["Comment", "Designator", "Footprint", "JLCPCB Part #\u{ff08}optional\u{ff09}"];
pub const JLCPCB_CPL_HEADER: [&str; 5] = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"];
pub const PCBWAY_BOM_HEADER: [&str; 9] = ["Item #", "*Designator", "*Qty", "Manufacturer", "*Mfg Part #", "Description / Value", "*Package/Footprint", "Type", "Your Instructions / Notes"];
pub const PCBWAY_CENTROID_HEADER: [&str; 11] = ["Designator", "Footprint", "Mid X", "Mid Y", "Ref X", "Ref Y", "Pad X", "Pad Y", "TB", "Rotation", "Comment"];

fn header(columns: &[&str]) -> String {
    csv_row(&columns.iter().map(|c| c.to_string()).collect::<Vec<_>>())
}

/// JLCPCB BOM (CSV, UTF-8). A part without a JLCPCB part number is listed
/// with the column empty: JLCPCB then asks for a match on upload.
pub fn jlcpcb_bom(design: &Design) -> String {
    let mut out = header(&JLCPCB_BOM_HEADER);
    for line in bom_lines(design) {
        let c = line.parts[0];
        // JLCPCB takes at most 200 designators on one line.
        for chunk in line.parts.chunks(200) {
            out.push_str(&csv_row(&[c.value.clone(), designators(chunk), short_footprint(c), c.fab_parts.get("jlcpcb").cloned().unwrap_or_default()]));
        }
    }
    out
}

pub struct Placed<'a> {
    pub component: &'a Component,
    pub mid: (i64, i64),
    pub origin: (i64, i64),
    pub pad1: (i64, i64),
    pub rotation: i32,
    pub top: bool,
}

/// Parts a placement file lists, with positions in the fab frame.
pub fn placed<'a>(design: &'a Design, frame: &Frame, rotation_offsets: &BTreeMap<String, i32>, smd_only: bool) -> Vec<Placed<'a>> {
    let mut out = Vec::new();
    for c in &design.components {
        let (Some(fp), Some(placement)) = (&c.footprint, &c.placement) else { continue };
        if c.dnp || has_attr(c, "exclude_from_pos_files") || (smd_only && !is_smd(c)) || fp.pads.is_empty() {
            continue;
        }
        let mut b: Option<BBox> = None;
        for pad in &fp.pads {
            let pb = pad_shape(pad, placement, 0.0).bbox();
            b = Some(match b {
                Some(o) => o.union(pb),
                None => pb,
            });
        }
        let mid = frame.to_fab(b.unwrap().center());
        let origin = frame.to_fab(placement.at.v());
        let first = fp.pads.iter().find(|p| p.number == "1").unwrap_or(&fp.pads[0]);
        let pad1 = frame.to_fab(pad_position(first, placement));
        let offset = rotation_offsets.get(&short_footprint(c)).copied().unwrap_or(0);
        out.push(Placed {
            component: c,
            mid: (mid.x, mid.y),
            origin: (origin.x, origin.y),
            pad1: (pad1.x, pad1.y),
            rotation: norm_deg(placement.rotation as i64 + offset as i64 * 1000),
            top: placement.side == Side::Front,
        });
    }
    out.sort_by_key(|p| natural_key(&p.component.reference));
    out
}

fn degrees(mdeg: i32) -> String {
    pp_eda_core::units::fmt_deg(mdeg)
}

/// JLCPCB CPL (CSV): every placed part that is not excluded from position
/// files, surface mount and through hole.
pub fn jlcpcb_cpl(design: &Design, frame: &Frame, rotation_offsets: &BTreeMap<String, i32>) -> String {
    let mut out = header(&JLCPCB_CPL_HEADER);
    for p in placed(design, frame, rotation_offsets, false) {
        out.push_str(&csv_row(&[p.component.reference.clone(), fmt_mm(p.mid.0), fmt_mm(p.mid.1), if p.top { "Top".into() } else { "Bottom".into() }, degrees(p.rotation)]));
    }
    out
}

/// PCBWay BOM (CSV in the columns of their sample workbook).
pub fn pcbway_bom(design: &Design) -> String {
    let mut out = header(&PCBWAY_BOM_HEADER);
    for (i, line) in bom_lines(design).iter().enumerate() {
        let c = line.parts[0];
        let kind = if is_smd(c) { "SMD" } else if has_attr(c, "through_hole") { "THT" } else { "" };
        let value = if c.description.is_empty() { c.value.clone() } else { format!("{} {}", c.value, c.description) };
        out.push_str(&csv_row(&[
            (i + 1).to_string(),
            designators(&line.parts),
            line.parts.len().to_string(),
            c.manufacturer.clone(),
            c.mpn.clone(),
            value,
            short_footprint(c),
            kind.to_string(),
            c.fab_parts.get("pcbway").cloned().unwrap_or_default(),
        ]));
    }
    out
}

/// PCBWay centroid file (CSV, millimetres with the unit written, as their
/// sample writes `mil`): surface-mount parts only.
pub fn pcbway_centroid(design: &Design, frame: &Frame, rotation_offsets: &BTreeMap<String, i32>) -> String {
    let mut out = header(&PCBWAY_CENTROID_HEADER);
    let mm = |v: i64| format!("{}mm", fmt_mm(v));
    for p in placed(design, frame, rotation_offsets, true) {
        out.push_str(&csv_row(&[
            p.component.reference.clone(),
            short_footprint(p.component),
            mm(p.mid.0),
            mm(p.mid.1),
            mm(p.origin.0),
            mm(p.origin.1),
            mm(p.pad1.0),
            mm(p.pad1.1),
            if p.top { "T".into() } else { "B".into() },
            degrees(p.rotation),
            p.component.value.clone(),
        ]));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use pp_eda_core::geom::Pt;
    use pp_eda_core::model::*;

    fn part(reference: &str, value: &str, lcsc: &str, at: (i64, i64), rotation: i32, attr: &str) -> Component {
        let pad = |n: &str, x: i64| Pad { number: n.into(), at: Pt::new(x, 0), size: (1_000_000, 1_200_000), layers: vec![F_CU.into()], ..Default::default() };
        Component {
            reference: reference.into(),
            value: value.into(),
            mpn: format!("MPN-{value}"),
            manufacturer: "Acme, Inc.".into(),
            fab_parts: if lcsc.is_empty() { Default::default() } else { [("jlcpcb".to_string(), lcsc.to_string())].into() },
            footprint: Some(Footprint { name: "Resistor_SMD:R_0805_2012Metric".into(), layer: F_CU.into(), attr: vec![attr.into()], pads: vec![pad("1", -1_000_000), pad("2", 1_000_000)], ..Default::default() }),
            placement: Some(Placement { at: Pt::new(at.0, at.1), rotation, side: Side::Front }),
            ..Default::default()
        }
    }

    fn design() -> Design {
        let mut d = Design::new("bom");
        d.components.push(part("R10", "10k", "C17414", (10_000_000, 5_000_000), 90_000, "smd"));
        d.components.push(part("R2", "10k", "C17414", (5_000_000, 5_000_000), 0, "smd"));
        d.components.push(part("R1", "1k", "", (2_000_000, 8_000_000), 0, "smd"));
        d.components.push(part("J1", "Header", "", (15_000_000, 2_000_000), 0, "through_hole"));
        d.components.push(part("R9", "0R", "", (1_000_000, 1_000_000), 0, "smd"));
        d.components[4].dnp = true;
        d.board.outline = vec![Pt::new(0, 0), Pt::new(20_000_000, 0), Pt::new(20_000_000, 10_000_000), Pt::new(0, 10_000_000)];
        d.normalize();
        d
    }

    #[test]
    fn jlcpcb_files_have_the_sample_columns() {
        let d = design();
        let frame = Frame::of(&d).unwrap();
        let bom = jlcpcb_bom(&d);
        let lines: Vec<&str> = bom.split("\r\n").collect();
        assert_eq!(lines[0], "Comment,Designator,Footprint,JLCPCB Part #\u{ff08}optional\u{ff09}");
        assert_eq!(lines[1], "Header,J1,R_0805_2012Metric,");
        assert_eq!(lines[2], "1k,R1,R_0805_2012Metric,");
        assert_eq!(lines[3], "10k,\"R2,R10\",R_0805_2012Metric,C17414");
        assert_eq!(lines.len(), 5, "the DNP part is not listed");
        let cpl = jlcpcb_cpl(&d, &frame, &BTreeMap::new());
        let lines: Vec<&str> = cpl.split("\r\n").collect();
        assert_eq!(lines[0], "Designator,Mid X,Mid Y,Layer,Rotation");
        // Board y 8 mm on a 10 mm board is 2 mm up from the bottom edge.
        assert_eq!(lines[2], "R1,2,2,Top,0");
        assert_eq!(lines[4], "R10,10,5,Top,90");
        let offsets: BTreeMap<String, i32> = [("R_0805_2012Metric".to_string(), 180)].into();
        assert!(jlcpcb_cpl(&d, &frame, &offsets).contains("R10,10,5,Top,270"));
    }

    #[test]
    fn pcbway_files_have_the_sample_columns() {
        let d = design();
        let frame = Frame::of(&d).unwrap();
        let bom = pcbway_bom(&d);
        let lines: Vec<&str> = bom.split("\r\n").collect();
        assert_eq!(lines[0], "Item #,*Designator,*Qty,Manufacturer,*Mfg Part #,Description / Value,*Package/Footprint,Type,Your Instructions / Notes");
        assert_eq!(lines[3], "3,\"R2,R10\",2,\"Acme, Inc.\",MPN-10k,10k,R_0805_2012Metric,SMD,");
        assert!(lines[1].starts_with("1,J1,1,") && lines[1].ends_with(",THT,"), "{}", lines[1]);
        let centroid = pcbway_centroid(&d, &frame, &BTreeMap::new());
        assert!(!centroid.contains("J1"), "through-hole parts are not in the centroid file");
        assert!(centroid.contains("R10,R_0805_2012Metric,10mm,5mm,10mm,5mm,10mm,4mm,T,90,10k"), "{centroid}");
    }
}
