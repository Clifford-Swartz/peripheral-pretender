// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Fabrication outputs of the EDA core: Gerber X2 for every layer, Excellon
//! drill files, the board outline, BOM and placement files per fabricator,
//! packed as each fabricator's upload expects; and the check that reads
//! the Gerbers and drill files back and compares them with the model.

pub mod assembly;
pub mod excellon;
pub mod frame;
pub mod gerber;
pub mod gerber_read;
pub mod zip;

use frame::Frame;
use gerber::{Item, Layer, LayerOptions, LAYERS};
use gerber_read::{Kind, Raster, PIXEL};
use pp_eda_core::board_geom as bg;
use pp_eda_core::geom::{BBox, Shape, V};
use pp_eda_core::model::Design;
use serde::Serialize;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fab {
    Jlcpcb,
    Pcbway,
}

impl Fab {
    pub fn parse(text: &str) -> Result<Fab, String> {
        match text {
            "jlcpcb" => Ok(Fab::Jlcpcb),
            "pcbway" => Ok(Fab::Pcbway),
            other => Err(format!("unknown fabricator '{other}' (jlcpcb, pcbway)")),
        }
    }
    pub fn id(self) -> &'static str {
        match self {
            Fab::Jlcpcb => "jlcpcb",
            Fab::Pcbway => "pcbway",
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct FabOptions {
    /// ISO 8601 creation date for the Gerber headers; `None` leaves it
    /// out, and the output is then the same bytes on every run.
    pub creation_date: Option<String>,
    pub layers: LayerOptions,
    /// Degrees added to a footprint's rotation in placement files, by
    /// footprint name.
    pub rotation_offsets: BTreeMap<String, i32>,
}

pub const SOFTWARE: (&str, &str) = ("Peripheral Pretender", "pp-eda");

/// A name safe as a file stem: letters, digits, `_` and `-`.
pub fn slug(name: &str) -> String {
    let mut out = String::new();
    for c in name.chars() {
        if c.is_ascii_alphanumeric() || c == '_' || c == '-' {
            out.push(c);
        } else if !out.ends_with('-') {
            out.push('-');
        }
    }
    let out = out.trim_matches('-').chars().take(60).collect::<String>();
    if out.is_empty() {
        "board".into()
    } else {
        out
    }
}

/// The Gerber text of every layer.
pub fn gerbers(design: &Design, options: &FabOptions) -> Result<Vec<(Layer, String)>, String> {
    bg::validate_footprint_cutouts(design)?;
    let frame = Frame::of(design)?;
    let info = gerber::FileInfo { software: (SOFTWARE.0, SOFTWARE.1, pp_eda_core::VERSION), creation_date: options.creation_date.as_deref(), project: (&design.name, &design.id) };
    LAYERS.iter().map(|layer| Ok((*layer, gerber::write_layer(&gerber::layer_items(design, *layer, &options.layers), *layer, &frame, &info)?))).collect()
}

/// The plated and the non-plated drill file.
pub fn drills(design: &Design) -> Result<(String, String), String> {
    bg::validate_footprint_cutouts(design)?;
    let frame = Frame::of(design)?;
    let holes = bg::holes(design);
    Ok((excellon::write(&excellon::hits(&holes, true, &frame), true), excellon::write(&excellon::hits(&holes, false, &frame), false)))
}

#[derive(Clone, Debug, Serialize)]
pub struct LayerCheck {
    pub layer: String,
    pub flashes: usize,
    pub draws: usize,
    pub regions: usize,
    /// Flash points and stroke ends equal the model's, to the nanometre.
    pub positions_match: bool,
    /// Area that is dark in the model's image, in pixels of `pixel_nm`.
    pub model_pixels: usize,
    pub file_pixels: usize,
    /// Pixels where the two images disagree.
    pub differing_pixels: usize,
}

#[derive(Clone, Debug, Serialize)]
pub struct Verification {
    pub ok: bool,
    pub pixel_nm: f64,
    pub layers: Vec<LayerCheck>,
    pub plated_holes: usize,
    pub non_plated_holes: usize,
    pub drills_match: bool,
    pub problems: Vec<String>,
}

fn board_bounds(design: &Design, frame: &Frame) -> BBox {
    let b = BBox { min: V::new(0.0, 0.0), max: V::new(frame.width as f64, frame.height as f64) };
    let _ = design;
    b.grow(2_000_000.0)
}

fn to_fab_shape(shape: &Shape, frame: &Frame) -> Shape {
    Shape { pts: shape.pts.iter().map(|p| frame.to_fab_v(*p)).collect(), r: shape.r }
}

/// Read Gerber and drill text back and compare it with the model: the
/// same objects at the same places, and the same image, layer by layer.
/// The files may be ours or another tool's plot of the same board.
pub fn verify(design: &Design, layers: &[(Layer, String)], pth: &str, npth: &str, options: &FabOptions) -> Result<Verification, String> {
    bg::validate_footprint_cutouts(design)?;
    let frame = Frame::of(design)?;
    let bounds = board_bounds(design, &frame);
    let mut problems = Vec::new();
    let mut checks = Vec::new();
    for (layer, text) in layers {
        let items = gerber::layer_items(design, *layer, &options.layers);
        let image = gerber_read::parse(text).map_err(|e| format!("{}: {e}", layer.stem()))?;
        let function: Vec<&str> = layer.file_function().split(',').collect();
        match image.attributes.get(".FileFunction") {
            Some(f) if f.iter().map(|s| s.as_str()).collect::<Vec<_>>() == function => {}
            other => problems.push(format!("{}: file function is {:?}, expected {:?}", layer.stem(), other, function)),
        }
        let mut model = Raster::new(bounds, PIXEL);
        let mut want_flash: Vec<(i64, i64)> = Vec::new();
        let mut want_draw: Vec<((i64, i64), (i64, i64))> = Vec::new();
        let mut regions = 0;
        for item in &items {
            let (shape, dark) = item.shape();
            model.paint(&to_fab_shape(&shape, &frame), dark);
            match item {
                Item::Flash { shape, .. } | Item::Clear { shape } => {
                    let p = frame.to_fab(shape.center());
                    want_flash.push((p.x, p.y));
                }
                Item::Draw { a, b, .. } => {
                    let (p, q) = (frame.to_fab(*a), frame.to_fab(*b));
                    want_draw.push(((p.x, p.y), (q.x, q.y)));
                }
                Item::Region { .. } => regions += 1,
            }
        }
        let file = gerber_read::raster_of_image(&image, bounds, PIXEL);
        let mut got_flash: Vec<(i64, i64)> = Vec::new();
        let mut got_draw: Vec<((i64, i64), (i64, i64))> = Vec::new();
        let mut got_regions = 0;
        for o in &image.objects {
            let (p, q) = (o.at.pt(), o.to.pt());
            match o.kind {
                Kind::Flash => got_flash.push((p.x, p.y)),
                Kind::Draw => got_draw.push(((p.x, p.y), (q.x, q.y))),
                Kind::Region => got_regions += 1,
            }
        }
        want_flash.sort();
        got_flash.sort();
        want_draw.sort();
        got_draw.sort();
        let positions_match = want_flash == got_flash && want_draw == got_draw && regions == got_regions;
        if !positions_match {
            problems.push(format!("{}: objects differ (flashes {} vs {}, strokes {} vs {}, regions {} vs {})", layer.stem(), want_flash.len(), got_flash.len(), want_draw.len(), got_draw.len(), regions, got_regions));
        }
        let differing = model.differing(&file);
        if differing != 0 {
            problems.push(format!("{}: the image differs from the model in {differing} pixel(s)", layer.stem()));
        }
        checks.push(LayerCheck { layer: layer.stem().into(), flashes: got_flash.len(), draws: got_draw.len(), regions: got_regions, positions_match, model_pixels: model.dark(), file_pixels: file.dark(), differing_pixels: differing });
    }
    let holes = bg::holes(design);
    let mut drills_match = true;
    let mut counts = [0usize; 2];
    for (i, (text, plated)) in [(pth, true), (npth, false)].into_iter().enumerate() {
        let mut want = excellon::hits(&holes, plated, &frame);
        let (mut got, said) = excellon::parse(text).map_err(|e| format!("{} drill file: {e}", if plated { "plated" } else { "non-plated" }))?;
        counts[i] = got.len();
        want.sort();
        got.sort();
        if want != got {
            drills_match = false;
            problems.push(format!("{} holes differ: the model has {}, the file {}", if plated { "plated" } else { "non-plated" }, want.len(), got.len()));
        }
        if said.is_some() && said != Some(plated) {
            drills_match = false;
            problems.push(format!("the {} drill file declares the other plating", if plated { "plated" } else { "non-plated" }));
        }
    }
    Ok(Verification { ok: problems.is_empty(), pixel_nm: PIXEL, layers: checks, plated_holes: counts[0], non_plated_holes: counts[1], drills_match, problems })
}

/// Compare another tool's plot of a layer with ours as images only: the
/// two files may use different apertures and drawing order for the same
/// copper. Returns (our dark pixels, their dark pixels, differing pixels).
pub fn compare_images(design: &Design, ours: &str, theirs: &str, their_offset: V) -> Result<(usize, usize, usize), String> {
    bg::validate_footprint_cutouts(design)?;
    let frame = Frame::of(design)?;
    let bounds = board_bounds(design, &frame);
    let a = gerber_read::raster_of_image(&gerber_read::parse(ours)?, bounds, PIXEL);
    let mut image = gerber_read::parse(theirs)?;
    for o in &mut image.objects {
        for s in &mut o.shapes {
            for p in &mut s.pts {
                *p = p.add(their_offset);
            }
        }
    }
    let b = gerber_read::raster_of_image(&image, bounds, PIXEL);
    Ok((a.dark(), b.dark(), a.differing(&b)))
}

/// Everything one fabricator's order needs.
#[derive(Clone, Debug)]
pub struct Package {
    /// The archive to upload for the bare board: Gerbers and drill files.
    pub zip_name: String,
    pub zip: Vec<u8>,
    /// Every file by name: those inside the archive, then the assembly
    /// files that are uploaded beside it.
    pub files: Vec<(String, Vec<u8>)>,
    /// Names of the files that are inside the archive.
    pub zipped: Vec<String>,
    pub verification: Verification,
}

/// Write one fabricator's packet and verify it by reading it back. An
/// output that does not read back as the model is an error, not a packet.
pub fn package(design: &Design, fab: Fab, options: &FabOptions) -> Result<Package, String> {
    bg::validate_footprint_cutouts(design)?;
    let frame = Frame::of(design)?;
    let stem = slug(&design.name);
    let layers = gerbers(design, options)?;
    let (pth, npth) = drills(design)?;
    let verification = verify(design, &layers, &pth, &npth, options)?;
    if !verification.ok {
        return Err(format!("the fabrication files do not read back as the board: {}", verification.problems.join("; ")));
    }
    let mut files: Vec<(String, Vec<u8>)> = layers.iter().map(|(layer, text)| (format!("{stem}-{}.{}", layer.stem(), layer.extension()), text.clone().into_bytes())).collect();
    files.push((format!("{stem}-PTH.drl"), pth.into_bytes()));
    files.push((format!("{stem}-NPTH.drl"), npth.into_bytes()));
    let zipped: Vec<String> = files.iter().map(|f| f.0.clone()).collect();
    let zip = zip::archive(&files)?;
    match fab {
        Fab::Jlcpcb => {
            files.push((format!("{stem}-jlcpcb-bom.csv"), assembly::jlcpcb_bom(design).into_bytes()));
            files.push((format!("{stem}-jlcpcb-cpl.csv"), assembly::jlcpcb_cpl(design, &frame, &options.rotation_offsets).into_bytes()));
        }
        Fab::Pcbway => {
            files.push((format!("{stem}-pcbway-bom.csv"), assembly::pcbway_bom(design).into_bytes()));
            files.push((format!("{stem}-pcbway-centroid.csv"), assembly::pcbway_centroid(design, &frame, &options.rotation_offsets).into_bytes()));
        }
    }
    Ok(Package { zip_name: format!("{stem}-{}-gerbers.zip", fab.id()), zip, files, zipped, verification })
}

#[cfg(test)]
mod tests {
    use super::*;
    use pp_eda_core::geom::Pt;
    use pp_eda_core::model::*;

    fn board() -> Design {
        let mut d = Design::new("Fab test: board/1");
        let smd = |n: &str, x: i64, shape: PadShape, rot: i32| Pad { number: n.into(), shape, at: Pt::new(x, 0), rotation: rot, size: (1_000_000, 1_400_000), roundrect_ppm: 250_000, layers: vec![F_CU.into(), F_MASK.into(), F_PASTE.into()], ..Default::default() };
        let tht = |n: &str, x: i64, shape: PadShape, drill: Drill| Pad { number: n.into(), kind: PadKind::ThruHole, shape, at: Pt::new(x, 0), size: (1_700_000, 2_200_000), drill: Some(drill), layers: vec!["*.Cu".into(), "*.Mask".into()], ..Default::default() };
        let silk = Graphic { kind: GraphicKind::Line { start: Pt::new(-2_000_000, -1_200_000), end: Pt::new(2_000_000, -1_200_000) }, layer: F_SILK.into(), width: 120_000, ..Default::default() };
        let marker = Graphic { kind: GraphicKind::Poly { pts: vec![Pt::new(-2_500_000, -800_000), Pt::new(-2_200_000, -800_000), Pt::new(-2_350_000, -500_000)] }, layer: F_SILK.into(), width: 100_000, fill: "yes".into(), ..Default::default() };
        let reference = Property { key: "Reference".into(), value: "REF**".into(), at: Pt::new(0, -2_200_000), layer: F_SILK.into(), style: Some(TextStyle { size: (1_000_000, 1_000_000), thickness: 150_000, ..Default::default() }), ..Default::default() };
        let fp = |pads: Vec<Pad>| Footprint { name: "Lib:Part".into(), layer: F_CU.into(), attr: vec!["smd".into()], pads, graphics: vec![silk.clone(), marker.clone()], properties: vec![reference.clone()], ..Default::default() };
        let place = |x: i64, y: i64, rot: i32| Some(Placement { at: Pt::new(x, y), rotation: rot, side: Side::Front });
        d.components.push(Component { reference: "R1".into(), value: "1k".into(), footprint: Some(fp(vec![smd("1", -1_000_000, PadShape::Roundrect, 0), smd("2", 1_000_000, PadShape::Rect, 0)])), placement: place(6_000_000, 6_000_000, 0), ..Default::default() });
        d.components.push(Component { reference: "R2".into(), value: "1k".into(), footprint: Some(fp(vec![smd("1", -1_000_000, PadShape::Roundrect, 0), smd("2", 1_000_000, PadShape::Oval, 0)])), placement: place(14_000_000, 6_000_000, 90_000), ..Default::default() });
        d.components.push(Component { reference: "R3".into(), value: "2k".into(), footprint: Some(fp(vec![smd("1", -1_000_000, PadShape::Roundrect, 0), smd("2", 1_000_000, PadShape::Rect, 30_000), smd("3", 3_000_000, PadShape::Oval, 0), smd("4", 5_000_000, PadShape::Circle, 0)])), placement: place(8_000_000, 14_000_000, 30_000), ..Default::default() });
        d.components.push(Component {
            reference: "J1".into(),
            value: "Header".into(),
            footprint: Some(Footprint {
                attr: vec!["through_hole".into()],
                pads: vec![
                    tht("1", 0, PadShape::Rect, Drill { w: 1_000_000, h: 1_000_000, ..Default::default() }),
                    tht("2", 2_540_000, PadShape::Oval, Drill { w: 800_000, h: 1_400_000, oval: true, ..Default::default() }),
                    Pad { number: String::new(), kind: PadKind::NpThruHole, shape: PadShape::Circle, at: Pt::new(6_000_000, 0), size: (1_200_000, 1_200_000), drill: Some(Drill { w: 1_200_000, h: 1_200_000, ..Default::default() }), layers: vec!["*.Cu".into(), "*.Mask".into()], ..Default::default() },
                ],
                ..fp(vec![])
            }),
            placement: place(20_000_000, 14_000_000, 0),
            ..Default::default()
        });
        let node = |r: &str, p: &str| Node { reference: r.into(), pin: p.into() };
        d.nets.push(Net { name: "N$1, odd*name".into(), class: String::new(), nodes: vec![node("R1", "2"), node("R2", "1")] });
        d.board.outline = vec![Pt::new(0, 0), Pt::new(30_000_000, 0), Pt::new(30_000_000, 20_000_000), Pt::new(0, 20_000_000)];
        d.board.tracks.push(Track { start: Pt::new(7_000_000, 6_000_000), end: Pt::new(10_000_000, 9_000_000), width: 250_000, layer: F_CU.into(), net: "N$1, odd*name".into(), ..Default::default() });
        d.board.tracks.push(Track { start: Pt::new(10_000_000, 9_000_000), end: Pt::new(14_000_000, 9_000_000), width: 250_000, layer: B_CU.into(), net: "N$1, odd*name".into(), ..Default::default() });
        d.board.vias.push(Via { at: Pt::new(10_000_000, 9_000_000), diameter: 600_000, drill: 300_000, layers: vec![F_CU.into(), B_CU.into()], net: "N$1, odd*name".into(), ..Default::default() });
        d.normalize();
        d
    }

    #[test]
    fn every_layer_reads_back_as_the_model() {
        let d = board();
        let options = FabOptions::default();
        let layers = gerbers(&d, &options).unwrap();
        assert_eq!(layers.len(), 9);
        let (pth, npth) = drills(&d).unwrap();
        let v = verify(&d, &layers, &pth, &npth, &options).unwrap();
        assert!(v.ok, "{:#?}", v);
        let by: BTreeMap<&str, &LayerCheck> = v.layers.iter().map(|l| (l.layer.as_str(), l)).collect();
        // 8 SMD pads, 2 through-hole pads and a via on top; the hole-only pad has no copper.
        assert_eq!((by["F_Cu"].flashes, by["F_Cu"].draws), (11, 1));
        assert_eq!((by["B_Cu"].flashes, by["B_Cu"].draws), (3, 1));
        assert_eq!(by["F_Mask"].flashes, 11, "pads and the bare hole open the mask; the via is tented");
        assert_eq!(by["F_Paste"].flashes, 8);
        assert_eq!(by["Edge_Cuts"].draws, 4);
        assert_eq!(by["F_SilkS"].regions, 4);
        assert_eq!(by["F_SilkS"].flashes, 11, "the legend is cleared over every opening");
        assert!(by["F_Cu"].model_pixels > 10_000 && by["F_Cu"].differing_pixels == 0);
        assert_eq!((v.plated_holes, v.non_plated_holes), (3, 1));
        let top = &layers[0].1;
        assert!(top.contains("%TF.FileFunction,Copper,L1,Top,Signal*%") && top.contains("%FSLAX46Y46*%") && top.trim_end().ends_with("M02*"));
        assert!(top.contains("%TO.N,N$1\\u002C odd\\u002Aname*%"), "net names are escaped");
        assert!(top.contains("%TO.P,R1,1*%") && top.contains("%AMPPRoundRect*") && top.contains("%AMPPPoly4*") && top.contains("%AMPPOval*"));
        assert!(layers[2].1.contains("%TF.FilePolarity,Negative*%"));
        assert!(layers[6].1.contains("%LPC*%") && layers[6].1.contains("G36*"));
        assert!(pth.contains("G85"), "the oval hole is a routed slot");
    }

    #[test]
    fn a_wrong_file_is_caught() {
        let d = board();
        let options = FabOptions::default();
        let layers = gerbers(&d, &options).unwrap();
        let (pth, npth) = drills(&d).unwrap();
        // Move one flash by a micrometre.
        let mut moved = layers.clone();
        let line = moved[0].1.lines().find(|l| l.ends_with("D03*")).unwrap().to_string();
        let x: i64 = line[1..line.find('Y').unwrap()].parse().unwrap();
        moved[0].1 = moved[0].1.replacen(&line, &line.replacen(&format!("X{x}"), &format!("X{}", x + 1000), 1), 1);
        let v = verify(&d, &moved, &pth, &npth, &options).unwrap();
        assert!(!v.ok && v.problems[0].contains("F_Cu: objects differ"), "{:?}", v.problems);
        // Change an aperture size: positions agree, the image does not.
        let mut resized = layers.clone();
        resized[0].1 = resized[0].1.replacen("C,0.6*", "C,0.7*", 1);
        let v = verify(&d, &resized, &pth, &npth, &options).unwrap();
        assert!(!v.ok && v.layers[0].positions_match && v.layers[0].differing_pixels > 0, "{:?}", v.problems);
        // Drop a drill hit.
        let hit = pth.lines().find(|l| l.starts_with('X')).unwrap();
        let v = verify(&d, &layers, &pth.replacen(&format!("{hit}\n"), "", 1), &npth, &options).unwrap();
        assert!(!v.ok && !v.drills_match);
        // Swap the files of two layers.
        let mut swapped = layers.clone();
        let t = swapped[0].1.clone();
        swapped[0].1 = swapped[1].1.clone();
        swapped[1].1 = t;
        assert!(!verify(&d, &swapped, &pth, &npth, &options).unwrap().ok);
    }

    #[test]
    fn packets_are_named_packed_and_reproducible() {
        let d = board();
        let options = FabOptions::default();
        let jlc = package(&d, Fab::Jlcpcb, &options).unwrap();
        assert_eq!(jlc.zip_name, "Fab-test-board-1-jlcpcb-gerbers.zip");
        assert_eq!(jlc.zipped.len(), 11);
        assert!(jlc.zipped.contains(&"Fab-test-board-1-F_Cu.gtl".to_string()) && jlc.zipped.contains(&"Fab-test-board-1-NPTH.drl".to_string()));
        let names: Vec<&str> = jlc.files.iter().map(|f| f.0.as_str()).collect();
        assert!(names.contains(&"Fab-test-board-1-jlcpcb-bom.csv") && names.contains(&"Fab-test-board-1-jlcpcb-cpl.csv"));
        assert_eq!(package(&d, Fab::Jlcpcb, &options).unwrap().zip, jlc.zip, "same design, same bytes");
        let pcbway = package(&d, Fab::Pcbway, &options).unwrap();
        assert!(pcbway.files.iter().any(|f| f.0.ends_with("-pcbway-centroid.csv")));
        let dated = FabOptions { creation_date: Some("2026-11-11T00:00:00Z".into()), ..Default::default() };
        assert!(String::from_utf8(package(&d, Fab::Jlcpcb, &dated).unwrap().files[0].1.clone()).unwrap().contains("%TF.CreationDate,2026-11-11T00:00:00Z*%"));
        let mut none = d.clone();
        none.board.outline.clear();
        assert!(package(&none, Fab::Jlcpcb, &options).is_err());
        assert_eq!(slug("../../secret/board\nname"), "secret-board-name");
    }
}
