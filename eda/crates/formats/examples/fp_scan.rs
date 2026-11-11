// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Read every .kicad_mod under a folder of .pretty libraries; for each,
//! check that write -> read gives the same model. Prints totals and the
//! kinds of items kept as text. A robustness run against a whole KiCad
//! library install, which is not checked in:
//! `cargo run --release --example fp_scan -- <share/kicad/footprints>`
use pp_eda_formats::kicad;
use std::collections::BTreeMap;

fn main() {
    let root = std::env::args().nth(1).expect("folder");
    let mut total = 0usize;
    let mut failed = 0usize;
    let mut unstable = 0usize;
    let mut pads = 0usize;
    let mut kept: BTreeMap<String, usize> = BTreeMap::new();
    let mut warnings: BTreeMap<String, usize> = BTreeMap::new();
    let mut dirs: Vec<_> = std::fs::read_dir(&root).expect("read root").filter_map(|e| e.ok()).map(|e| e.path()).collect();
    dirs.sort();
    for dir in dirs.iter().filter(|d| d.is_dir()) {
        let mut files: Vec<_> = std::fs::read_dir(dir).expect("read dir").filter_map(|e| e.ok()).map(|e| e.path()).collect();
        files.sort();
        for file in files.iter().filter(|f| f.extension().and_then(|e| e.to_str()) == Some("kicad_mod")) {
            total += 1;
            let text = match std::fs::read_to_string(file) {
                Ok(t) => t,
                Err(e) => {
                    failed += 1;
                    println!("FAIL {}: {e}", file.display());
                    continue;
                }
            };
            match kicad::read_footprint_file(&text) {
                Err(e) => {
                    failed += 1;
                    println!("FAIL {}: {e}", file.display());
                }
                Ok((fp, issues)) => {
                    pads += fp.pads.len();
                    for u in &fp.unknown {
                        let head = u.split([' ', ')']).next().unwrap_or("").trim_start_matches('(').to_string();
                        *kept.entry(head).or_default() += 1;
                    }
                    for i in issues.iter().filter(|i| i.severity == "warning") {
                        let key = i.what.split(": ").skip(1).collect::<Vec<_>>().join(": ");
                        let key = if key.contains("pad ") { key.split(" is a ").nth(1).map(|s| format!("pad is a {s}")).unwrap_or(key) } else { key };
                        *warnings.entry(key).or_default() += 1;
                    }
                    let out = kicad::write_footprint_file(&fp);
                    match kicad::read_footprint_file(&out) {
                        Ok((again, _)) if again == fp && kicad::write_footprint_file(&again) == out => {}
                        _ => {
                            unstable += 1;
                            println!("UNSTABLE {}", file.display());
                        }
                    }
                }
            }
        }
    }
    println!("{total} footprints, {pads} pads, {failed} failed to read, {unstable} not identical after write and read");
    println!("kept as text, by item: {kept:?}");
    println!("warnings: {warnings:?}");
}
