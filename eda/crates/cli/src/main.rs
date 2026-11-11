// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! `pp-eda`: the EDA core from a shell.
//!
//! ```text
//! pp-eda board <description.json> --library <dir> --profile <file> --out <dir>
//!     netlist -> ERC -> route -> DRC -> fabrication packets -> KiCad board
//! pp-eda check <board.kicad_pcb> --profile <file> [--project <file.kicad_pro>]
//!     DRC of a KiCad board; exit 1 on errors
//! pp-eda compare <board.kicad_pcb> <ours.gbr> <theirs.gbr>
//!     image difference between two plots of one layer
//! ```
use pp_eda_checks::{drc, Profile, Severity};
use pp_eda_formats::library::Library;
use pp_eda_formats::{kicad, kicad_pro};
use std::path::Path;
use std::process::ExitCode;

fn option(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn read(path: &str) -> Result<String, String> {
    std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))
}

fn run(args: &[String]) -> Result<bool, String> {
    let need = |name: &str| option(args, name).ok_or_else(|| format!("{name} is required"));
    match args.first().map(|s| s.as_str()) {
        Some("board") => {
            let description = read(args.get(1).ok_or("a board description is required")?)?;
            let library = Library::load_dir(Path::new(&need("--library")?))?;
            let profile = Profile::from_json(&read(&need("--profile")?)?)?;
            let out = need("--out")?;
            let built = pp_eda::build(&description, &library, &profile)?;
            std::fs::create_dir_all(&out).map_err(|e| format!("{out}: {e}"))?;
            for (name, data) in &built.files {
                std::fs::write(Path::new(&out).join(name), data).map_err(|e| format!("{name}: {e}"))?;
            }
            println!("{}", serde_json::to_string_pretty(&built.report["steps"]).unwrap_or_default());
            println!("{} files written to {out}", built.files.len());
            Ok(true)
        }
        Some("check") => {
            let (mut design, issues) = kicad::read_board(&read(args.get(1).ok_or("a board file is required")?)?)?;
            if let Some(project) = option(args, "--project") {
                kicad_pro::read_project_into(&mut design, &read(&project)?)?;
            }
            for i in &issues {
                eprintln!("{}: {}", i.severity, i.what);
            }
            let profile = Profile::from_json(&read(&need("--profile")?)?)?;
            let report = drc(&design, &profile);
            for v in &report.violations {
                println!("{:?} {}: {}", v.severity, v.rule, v.message);
            }
            println!("{} error(s), {} warning(s), {} unrouted, under {}", report.errors, report.warnings, report.unrouted, report.profile);
            Ok(report.violations.iter().all(|v| v.severity != Severity::Error))
        }
        Some("compare") => {
            let (design, _) = kicad::read_board(&read(args.get(1).ok_or("a board file is required")?)?)?;
            let ours = read(args.get(2).ok_or("our plot is required")?)?;
            let theirs = read(args.get(3).ok_or("their plot is required")?)?;
            let frame = pp_eda_fab::frame::Frame::of(&design)?;
            // KiCad plots in board coordinates with Y negated.
            let offset = pp_eda_core::V::new(-(frame.x0 as f64), frame.y1 as f64);
            let (a, b, d) = pp_eda_fab::compare_images(&design, &ours, &theirs, offset)?;
            println!("ours {a} px, theirs {b} px, differing {d} px ({} nm pixels)", pp_eda_fab::gerber_read::PIXEL);
            Ok(d == 0)
        }
        _ => Err("usage: pp-eda board|check|compare ... (see the source header)".into()),
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::from(1),
        Err(e) => {
            eprintln!("pp-eda: {e}");
            ExitCode::from(2)
        }
    }
}
