// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The pipeline from a board description to fabrication files, as one
//! function: read, check the netlist, route, check the board against a
//! fabricator's profile, write each fabricator's packet (each read back
//! against the model), write the KiCad board and read it back. A step that
//! fails stops the pipeline: no packet is produced for a board that does
//! not pass.

use pp_eda_checks::{drc, erc, Profile, Report, Severity, Violation};
use pp_eda_core::ids::sha256_hex;
use pp_eda_core::model::Design;
use pp_eda_fab::{Fab, FabOptions};
use pp_eda_formats::kicad_pro::Constraints;
use pp_eda_formats::library::Library;
use pp_eda_formats::{kicad, kicad_pro, netlist};
use pp_eda_router::{GridRouter, RouteOutcome, RouteRules, Router};
use serde_json::json;
use std::collections::BTreeMap;

/// Routing rules for a fabricator: our default margins, never tighter
/// than the profile's minimums.
pub fn route_rules(profile: &Profile) -> RouteRules {
    let base = RouteRules::default();
    let at_least = |ours: i64, theirs: Option<f64>| ours.max(theirs.map(pp_eda_checks::profile::to_nm).unwrap_or(0));
    let r = &profile.rules;
    RouteRules {
        min_clearance: at_least(base.min_clearance, r.min_clearance),
        edge_clearance: at_least(base.edge_clearance, r.min_copper_to_edge),
        via_hole_to_copper: at_least(base.via_hole_to_copper, r.min_via_hole_to_track),
        pth_hole_to_copper: at_least(base.pth_hole_to_copper, r.min_pth_hole_to_track),
        via_hole_to_hole: at_least(base.via_hole_to_hole, r.min_via_hole_to_hole),
        pad_hole_to_hole: at_least(base.pad_hole_to_hole, r.min_pad_hole_to_hole),
        ..base
    }
}

/// The profile's minimums as KiCad's board constraints, so that
/// `kicad-cli pcb drc` checks the written board against the same numbers.
pub fn kicad_constraints(profile: &Profile) -> Constraints {
    let nm = |v: Option<f64>, default: i64| v.map(pp_eda_checks::profile::to_nm).unwrap_or(default);
    let r = &profile.rules;
    let base = Constraints::default();
    Constraints {
        min_clearance: nm(r.min_clearance, base.min_clearance),
        min_track_width: nm(r.min_track_width, base.min_track_width),
        min_via_annular_width: nm(r.min_via_annular_ring, base.min_via_annular_width),
        min_via_diameter: nm(r.min_via_diameter, base.min_via_diameter),
        min_through_hole_diameter: nm(r.min_via_drill.or(r.min_pth_drill), base.min_through_hole_diameter),
        min_hole_to_hole: nm(r.min_via_hole_to_hole, base.min_hole_to_hole),
        min_hole_clearance: nm(r.min_via_hole_to_track, base.min_hole_clearance),
        min_copper_edge_clearance: nm(r.min_copper_to_edge, base.min_copper_edge_clearance),
        min_silk_clearance: 0,
    }
}

pub struct Built {
    /// The routed design, prepared for KiCad output.
    pub design: Design,
    pub erc: Vec<Violation>,
    pub route: RouteOutcome,
    pub drc: Report,
    /// Every output by file name.
    pub files: BTreeMap<String, Vec<u8>>,
    /// What happened at each step, with its numbers and every file's hash.
    pub report: serde_json::Value,
}

fn count(v: &[Violation], severity: Severity) -> usize {
    v.iter().filter(|x| x.severity == severity).count()
}

/// Package, write the KiCad files and read them back, for a design that
/// is already routed. `steps` carries the report entries of earlier steps.
pub fn outputs(mut design: Design, profile: &Profile, erc_findings: Vec<Violation>, route: RouteOutcome, mut steps: Vec<serde_json::Value>) -> Result<Built, String> {
    let report = drc(&design, profile);
    steps.push(json!({"step": "drc", "profile": report.profile, "errors": report.errors, "warnings": report.warnings, "unrouted": report.unrouted,
        "counted": report.counted, "skipped_rules": report.skipped,
        "warning_rules": report.violations.iter().filter(|v| v.severity == Severity::Warning).fold(BTreeMap::<String, usize>::new(), |mut m, v| { *m.entry(v.rule.clone()).or_default() += 1; m })}));
    if !report.clean() {
        let first: Vec<String> = report.violations.iter().filter(|v| v.severity == Severity::Error).take(8).map(|v| format!("{}: {}", v.rule, v.message)).collect();
        return Err(format!("DRC under {}: {} error(s): {}", report.profile, report.errors, first.join(" | ")));
    }
    kicad::prepare(&mut design);
    let stem = pp_eda_fab::slug(&design.name);
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    let options = FabOptions { layers: pp_eda_fab::gerber::LayerOptions { mask_expansion: pp_eda_checks::profile::to_nm(profile.mask_expansion), ..Default::default() }, ..Default::default() };
    let mut fab_steps = Vec::new();
    for fab in [Fab::Jlcpcb, Fab::Pcbway] {
        let package = pp_eda_fab::package(&design, fab, &options)?;
        let v = &package.verification;
        fab_steps.push(json!({"fab": fab.id(), "zip": package.zip_name, "zip_sha256": sha256_hex(&package.zip), "zipped_files": package.zipped.len(),
            "read_back": {"ok": v.ok, "pixel_nm": v.pixel_nm, "plated_holes": v.plated_holes, "non_plated_holes": v.non_plated_holes, "drills_match": v.drills_match,
                "layers": v.layers}}));
        files.insert(package.zip_name.clone(), package.zip);
        for (name, data) in package.files {
            files.insert(name, data);
        }
    }
    steps.push(json!({"step": "fabrication", "packets": fab_steps}));

    let board_text = kicad::write_board(&design);
    let project_text = kicad_pro::write_project(&design, &kicad_constraints(profile), &format!("{stem}.kicad_pro"));
    let (mut back, issues) = kicad::read_board(&board_text)?;
    kicad_pro::read_project_into(&mut back, &project_text)?;
    kicad::prepare(&mut back);
    let identical = back == design;
    let rewrite_identical = kicad::write_board(&back) == board_text;
    steps.push(json!({"step": "kicad", "dialect": kicad::PINNED_VERSION, "bytes": board_text.len(), "re_read_identical": identical, "second_write_identical": rewrite_identical,
        "read_issues": issues.iter().map(|i| format!("{}: {}", i.severity, i.what)).collect::<Vec<_>>()}));
    if !identical || !rewrite_identical {
        return Err("the KiCad board does not read back as the design".into());
    }
    files.insert(format!("{stem}.kicad_pcb"), board_text.into_bytes());
    files.insert(format!("{stem}.kicad_pro"), project_text.into_bytes());
    files.insert("design.json".into(), design.to_json().into_bytes());
    let hashes: BTreeMap<&String, String> = files.iter().map(|(k, v)| (k, sha256_hex(v))).collect();
    let summary = json!({
        "schema": 1,
        "design": {"name": design.name, "id": design.id, "components": design.components.len(), "nets": design.nets.len(),
            "tracks": design.board.tracks.len(), "vias": design.board.vias.len()},
        "steps": steps,
        "sha256": hashes,
    });
    let mut text = serde_json::to_string_pretty(&summary).map_err(|e| e.to_string())?;
    text.push('\n');
    files.insert("report.json".into(), text.into_bytes());
    Ok(Built { design, erc: erc_findings, route, drc: report, files, report: summary })
}

/// The whole pipeline from a board description.
pub fn build(description: &str, library: &Library, profile: &Profile) -> Result<Built, String> {
    let (design, issues) = netlist::read_netlist(description, library)?;
    let mut steps = vec![json!({"step": "netlist", "components": design.components.len(), "nets": design.nets.len(),
        "pins_on_nets": design.nets.iter().map(|n| n.nodes.len()).sum::<usize>(),
        "issues": issues.iter().map(|i| format!("{}: {}", i.severity, i.what)).collect::<Vec<_>>()})];
    let findings = erc(&design);
    steps.push(json!({"step": "erc", "errors": count(&findings, Severity::Error), "warnings": count(&findings, Severity::Warning), "info": count(&findings, Severity::Info)}));
    if count(&findings, Severity::Error) != 0 {
        let first: Vec<String> = findings.iter().filter(|v| v.severity == Severity::Error).take(8).map(|v| format!("{}: {}", v.rule, v.message)).collect();
        return Err(format!("ERC: {}", first.join(" | ")));
    }
    // Placement is the description's; check it before spending time on routes.
    let placed = pp_eda_checks::drc_with(&design, profile, &pp_eda_checks::DrcOptions::default());
    let placement_errors: Vec<String> = placed.violations.iter().filter(|v| v.severity == Severity::Error && v.rule != "unconnected").map(|v| format!("{}: {}", v.rule, v.message)).collect();
    steps.push(json!({"step": "placement", "errors": placement_errors.len(), "connections_to_route": placed.unrouted}));
    if !placement_errors.is_empty() {
        return Err(format!("placement: {}", placement_errors.iter().take(12).cloned().collect::<Vec<_>>().join(" | ")));
    }
    let rules = route_rules(profile);
    let route = GridRouter.route(&design, &rules)?;
    steps.push(json!({"step": "route", "router": GridRouter.name(), "grid_nm": rules.grid, "connections": route.connections, "routed": route.routed,
        "failed": route.failed, "passes": route.passes, "tracks": route.tracks, "vias": route.vias}));
    if !route.failed.is_empty() {
        return Err(format!("routing: {} of {} connections not made: {}", route.failed.len(), route.connections, route.failed.join(" | ")));
    }
    let routed = route.design.clone();
    outputs(routed, profile, findings, route, steps)
}
