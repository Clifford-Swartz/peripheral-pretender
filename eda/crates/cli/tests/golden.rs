// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The acceptance test of stage 1: the PIC32CM1216MC00048 minimum-system
//! board, from its description to fabrication files, against the outputs
//! checked in under eda/examples/mc00_minimum/golden.
//!
//! `PP_EDA_BLESS=1 cargo test -p pp-eda --test golden` rewrites the golden
//! files after a deliberate change. The KiCad cross-checks run when
//! `kicad-cli` is found (`PP_KICAD_CLI`, else KiCad 10's per-user install,
//! else the PATH) and say so when they are skipped.

use pp_eda_checks::{drc, Profile};
use pp_eda_core::geom::Pt;
use pp_eda_core::model::{Track, F_CU};
use pp_eda_formats::library::Library;
use pp_eda_formats::{kicad, kicad_pro};
use std::path::{Path, PathBuf};
use std::process::Command;

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap()
}

fn build() -> pp_eda::Built {
    let root = root();
    let description = std::fs::read_to_string(root.join("examples/mc00_minimum/board.json")).unwrap();
    let library = Library::load_dir(&root.join("library/kicad-footprints")).unwrap();
    assert!(library.issues.is_empty(), "{:?}", library.issues);
    let profile = Profile::from_json(&std::fs::read_to_string(root.join("profiles/jlcpcb-2layer-1oz.json")).unwrap()).unwrap();
    pp_eda::build(&description, &library, &profile).unwrap()
}

fn kicad_cli() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("PP_KICAD_CLI") {
        return Some(PathBuf::from(p));
    }
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        let p = Path::new(&local).join("Programs/KiCad/10.0/bin/kicad-cli.exe");
        if p.exists() {
            return Some(p);
        }
    }
    let found = Command::new("kicad-cli").arg("version").output().map(|o| o.status.success()).unwrap_or(false);
    found.then(|| PathBuf::from("kicad-cli"))
}

fn scratch(name: &str) -> PathBuf {
    let dir = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

#[test]
fn the_board_builds_and_matches_the_golden_outputs() {
    let built = build();
    let steps = built.report["steps"].as_array().unwrap();
    let step = |name: &str| steps.iter().find(|s| s["step"] == name).unwrap_or_else(|| panic!("step {name}"));
    // Each step, with its numbers.
    assert_eq!((step("netlist")["components"].as_u64(), step("netlist")["nets"].as_u64()), (Some(21), Some(13)));
    assert_eq!(step("erc")["errors"], 0);
    assert_eq!(step("placement")["errors"], 0);
    assert_eq!(step("route")["connections"], step("route")["routed"]);
    assert_eq!(step("route")["connections"], 53);
    assert_eq!((step("drc")["errors"].as_u64(), step("drc")["unrouted"].as_u64()), (Some(0), Some(0)));
    assert_eq!(step("drc")["skipped_rules"].as_array().unwrap().len(), 0, "every JLCPCB rule has its number");
    for packet in step("fabrication")["packets"].as_array().unwrap() {
        let back = &packet["read_back"];
        assert_eq!(back["ok"], true);
        assert_eq!(back["drills_match"], true);
        for layer in back["layers"].as_array().unwrap() {
            assert_eq!((layer["differing_pixels"].as_u64(), layer["positions_match"].as_bool()), (Some(0), Some(true)), "{layer}");
        }
        assert_eq!(packet["zipped_files"], 11);
    }
    assert_eq!((step("kicad")["re_read_identical"].as_bool(), step("kicad")["second_write_identical"].as_bool()), (Some(true), Some(true)));
    assert_eq!(built.design.components.iter().filter(|c| c.source.contains("DS60001638E")).count(), 17, "the MCU, the 15 checklist parts and the supply header (for its voltage range) cite the data sheet");

    let golden = root().join("examples/mc00_minimum/golden");
    let bless = std::env::var("PP_EDA_BLESS").is_ok();
    if bless {
        let _ = std::fs::remove_dir_all(&golden);
        std::fs::create_dir_all(&golden).unwrap();
    }
    let mut differing = Vec::new();
    for (name, data) in built.files.iter().filter(|(n, _)| !n.ends_with(".zip")) {
        let path = golden.join(name);
        if bless {
            std::fs::write(&path, data).unwrap();
        } else if std::fs::read(&path).ok().as_deref() != Some(data.as_slice()) {
            differing.push(name.clone());
        }
    }
    assert!(differing.is_empty(), "outputs differ from eda/examples/mc00_minimum/golden: {differing:?} (PP_EDA_BLESS=1 to accept a deliberate change)");
    // report.json is among them: it holds the SHA-256 of every output,
    // the two archives included.
    let report: serde_json::Value = serde_json::from_slice(&std::fs::read(golden.join("report.json")).unwrap()).unwrap();
    let hashes = report["sha256"].as_object().unwrap();
    assert_eq!(hashes.len(), built.files.len() - 1);
    for (name, data) in &built.files {
        if name != "report.json" {
            assert_eq!(hashes[name].as_str().unwrap(), pp_eda_core::ids::sha256_hex(data), "{name}");
        }
    }
}

#[test]
fn kicad_agrees_on_the_golden_board() {
    let Some(cli) = kicad_cli() else {
        eprintln!("SKIPPED: kicad-cli not found (set PP_KICAD_CLI); the KiCad cross-check did not run");
        return;
    };
    let built = build();
    let dir = scratch("kicad-golden");
    for name in ["MC00-minimum-system.kicad_pcb", "MC00-minimum-system.kicad_pro"] {
        std::fs::write(dir.join(name), &built.files[name]).unwrap();
    }
    let board = dir.join("MC00-minimum-system.kicad_pcb");
    let run = |args: &[&str]| {
        let out = Command::new(&cli).args(args).current_dir(&dir).output().expect("run kicad-cli");
        assert!(out.status.success(), "kicad-cli {args:?}: {}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));
    };
    // 1. KiCad's DRC, with the JLCPCB minimums as its constraints: nothing.
    run(&["pcb", "drc", "--format", "json", "--severity-all", "-o", "drc.json", board.to_str().unwrap()]);
    let report: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join("drc.json")).unwrap()).unwrap();
    for key in ["violations", "unconnected_items"] {
        let found = report[key].as_array().unwrap();
        assert!(found.is_empty(), "KiCad reports {key}: {}", serde_json::to_string_pretty(found).unwrap());
    }
    // 2. KiCad's own plots of the board are the same images as ours.
    std::fs::create_dir_all(dir.join("plots")).unwrap();
    run(&["pcb", "export", "gerbers", "-o", "plots/", "--layers", "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,Edge.Cuts", board.to_str().unwrap()]);
    let frame = pp_eda_fab::frame::Frame::of(&built.design).unwrap();
    // KiCad plots in board coordinates with Y negated; ours start at the
    // board's lower-left corner.
    let offset = pp_eda_core::V::new(-(frame.x0 as f64), frame.y1 as f64);
    for (stem, ext) in [("F_Cu", "gtl"), ("B_Cu", "gbl"), ("F_Mask", "gts"), ("B_Mask", "gbs"), ("F_Paste", "gtp"), ("Edge_Cuts", "gm1")] {
        let name = format!("MC00-minimum-system-{stem}.{ext}");
        let ours = String::from_utf8(built.files[&name].clone()).unwrap();
        let theirs = std::fs::read_to_string(dir.join("plots").join(&name)).unwrap();
        let (a, b, differing) = pp_eda_fab::compare_images(&built.design, &ours, &theirs, offset).unwrap();
        assert!(a > 10_000, "{stem} is not empty");
        assert_eq!((a, differing), (b, 0), "{stem}: ours {a} px, KiCad's {b} px, {differing} differ");
    }
    // 3. KiCad drills the same holes.
    run(&["pcb", "export", "drill", "-o", "plots/", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th", board.to_str().unwrap()]);
    for (file, plated) in [("PTH", true), ("NPTH", false)] {
        let name = format!("MC00-minimum-system-{file}.drl");
        let (mut ours, _) = pp_eda_fab::excellon::parse(std::str::from_utf8(&built.files[&name]).unwrap()).unwrap();
        let (theirs, said) = pp_eda_fab::excellon::parse(&std::fs::read_to_string(dir.join("plots").join(&name)).unwrap()).unwrap();
        assert!(said.is_none() || said == Some(plated));
        let mut theirs: Vec<_> = theirs.into_iter().map(|h| pp_eda_fab::excellon::Hit { diameter: h.diameter, at: Pt::new(h.at.x - frame.x0, h.at.y + frame.y1), to: h.to.map(|t| Pt::new(t.x - frame.x0, t.y + frame.y1)) }).collect();
        ours.sort();
        theirs.sort();
        assert_eq!(ours, theirs, "{file} holes");
        if plated {
            assert_eq!(ours.len(), 32);
        }
    }
}

#[test]
fn a_fault_is_caught_by_both_checkers() {
    let built = build();
    let root = root();
    let profile = Profile::from_json(&std::fs::read_to_string(root.join("profiles/jlcpcb-2layer-1oz.json")).unwrap()).unwrap();
    // A stray GND track 0.05 mm from the UART header's TX pad, and a
    // track thinner than the fabricator makes.
    let mut bad = built.design.clone();
    bad.board.tracks.push(Track { start: Pt::new(1_500_000, 13_540_000), end: Pt::new(5_500_000, 13_540_000), width: 200_000, layer: F_CU.into(), net: "GND".into(), ..Default::default() });
    bad.board.tracks.push(Track { start: Pt::new(20_000_000, 31_000_000), end: Pt::new(24_000_000, 31_000_000), width: 80_000, layer: F_CU.into(), net: "GND".into(), ..Default::default() });
    bad.normalize();
    let ours = drc(&bad, &profile);
    let rules: Vec<&str> = ours.violations.iter().filter(|v| v.severity == pp_eda_checks::Severity::Error).map(|v| v.rule.as_str()).collect();
    assert!(rules.contains(&"clearance") && rules.contains(&"track-width"), "{rules:?}");
    assert!(pp_eda::outputs(bad.clone(), &profile, Vec::new(), built.route.clone(), Vec::new()).is_err(), "no packet for a board that fails DRC");

    let Some(cli) = kicad_cli() else {
        eprintln!("SKIPPED: kicad-cli not found (set PP_KICAD_CLI); KiCad was not asked about the faulty board");
        return;
    };
    let dir = scratch("kicad-fault");
    std::fs::write(dir.join("bad.kicad_pcb"), kicad::write_board(&bad)).unwrap();
    std::fs::write(dir.join("bad.kicad_pro"), kicad_pro::write_project(&bad, &pp_eda::kicad_constraints(&profile), "bad.kicad_pro")).unwrap();
    let out = Command::new(&cli).args(["pcb", "drc", "--format", "json", "--severity-all", "-o", "drc.json", "bad.kicad_pcb"]).current_dir(&dir).output().unwrap();
    assert!(out.status.success());
    let report: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join("drc.json")).unwrap()).unwrap();
    let types: Vec<&str> = report["violations"].as_array().unwrap().iter().filter_map(|v| v["type"].as_str()).collect();
    assert!(types.contains(&"clearance") && types.contains(&"track_width"), "KiCad reports {types:?}");
}
