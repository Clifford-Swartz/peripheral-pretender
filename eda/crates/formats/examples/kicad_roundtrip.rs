// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Read a .kicad_pcb, report what was kept as text, write it back.
//! `cargo run --example kicad_roundtrip -- in.kicad_pcb out.kicad_pcb [out.json]`
use pp_eda_formats::kicad;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read_to_string(&args[1]).expect("read input");
    let (design, issues) = kicad::read_board(&text).expect("parse board");
    for issue in &issues {
        println!("{}: {}", issue.severity, issue.what);
    }
    println!(
        "{} components, {} nets, {} tracks, {} vias, {} zones, outline {} points, {} board unknown",
        design.components.len(),
        design.nets.len(),
        design.board.tracks.len(),
        design.board.vias.len(),
        design.board.zones.len(),
        design.board.outline.len(),
        design.board.unknown.len()
    );
    let out = kicad::write_board(&design);
    std::fs::write(&args[2], &out).expect("write output");
    let (again, _) = kicad::read_board(&out).expect("parse our own output");
    let mut first = design.clone();
    kicad::prepare(&mut first);
    println!("re-read identical: {}", again == first);
    println!("second write identical: {}", kicad::write_board(&again) == out);
    if let Some(json) = args.get(3) {
        std::fs::write(json, design.to_json()).expect("write json");
    }
}
