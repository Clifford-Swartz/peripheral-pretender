// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Python binding of the EDA core (`pp_eda_native`, an abi3 module: one
//! build serves every CPython from 3.9). Designs, profiles and reports
//! cross the boundary as JSON text, files as bytes: the Python side
//! (`tools/pp_eda`) turns them into dicts. Nothing here holds state.

use pp_eda_checks::{DrcOptions, Profile};
use pp_eda_core::model::Design;
use pp_eda_fab::{Fab, FabOptions};
use pp_eda_formats::library::Library;
use pp_eda_formats::{kicad, kicad_pro, netlist, project};
use pp_eda_router::Router;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use serde_json::json;
use std::path::Path;

fn err(e: String) -> PyErr {
    PyValueError::new_err(e)
}

fn design_of(text: &str) -> PyResult<Design> {
    Design::from_json(text).map_err(err)
}

fn profile_of(text: &str) -> PyResult<Profile> {
    Profile::from_json(text).map_err(err)
}

fn text(value: serde_json::Value) -> PyResult<String> {
    serde_json::to_string(&value).map_err(|e| err(e.to_string()))
}

fn issues(list: &[kicad::Issue]) -> serde_json::Value {
    json!(list)
}

fn files_dict<'py>(py: Python<'py>, files: impl IntoIterator<Item = (String, Vec<u8>)>) -> PyResult<Bound<'py, PyDict>> {
    let dict = PyDict::new(py);
    for (name, data) in files {
        dict.set_item(name, PyBytes::new(py, &data))?;
    }
    Ok(dict)
}

fn fab_options(text: Option<&str>) -> PyResult<FabOptions> {
    let mut options = FabOptions::default();
    let Some(text) = text else { return Ok(options) };
    let v: serde_json::Value = serde_json::from_str(text).map_err(|e| err(format!("options: {e}")))?;
    let nm = |key: &str| v.get(key).and_then(|x| x.as_f64()).map(|mm| (mm * 1e6).round() as i64);
    if let Some(x) = nm("mask_expansion") {
        options.layers.mask_expansion = x;
    }
    if let Some(x) = nm("silk_clearance") {
        options.layers.silk_clearance = x;
    }
    if let Some(x) = nm("edge_width") {
        options.layers.edge_width = x;
    }
    options.creation_date = v.get("creation_date").and_then(|x| x.as_str()).map(str::to_string);
    if let Some(map) = v.get("rotation_offsets").and_then(|x| x.as_object()) {
        for (k, x) in map {
            options.rotation_offsets.insert(k.clone(), x.as_i64().unwrap_or(0) as i32);
        }
    }
    Ok(options)
}

/// Apply a validated atomic physical edit and return its inverse.
#[pyfunction]
fn edit_board(design: &str, command: &str) -> PyResult<String> {
    let design = design_of(design)?;
    let command: pp_eda_core::edit::Edit = serde_json::from_str(command).map_err(|e| err(e.to_string()))?;
    serde_json::to_string(&pp_eda_core::edit::apply(&design, &command).map_err(err)?).map_err(|e| err(e.to_string()))
}

/// World geometry for rendering, from the DRC/CAM kernel.
#[pyfunction]
fn board_scene(design: &str) -> PyResult<String> {
    serde_json::to_string(&pp_eda_core::scene::build(&design_of(design)?).map_err(err)?).map_err(|e| err(e.to_string()))
}

/// The core's version.
#[pyfunction]
fn version() -> &'static str {
    pp_eda_core::VERSION
}

/// The KiCad format version written, and the oldest read without a warning.
#[pyfunction]
fn kicad_dialect() -> (u32, u32) {
    (kicad::PINNED_VERSION, kicad::OLDEST_VERSION)
}

/// Read a .kicad_mod: JSON {"footprint", "issues"}.
#[pyfunction]
fn load_footprint(text_in: &str) -> PyResult<String> {
    let (footprint, found) = kicad::read_footprint_file(text_in).map_err(err)?;
    text(json!({"footprint": footprint, "issues": issues(&found)}))
}

/// Write a footprint (JSON) as a .kicad_mod.
#[pyfunction]
fn save_footprint(footprint: &str) -> PyResult<String> {
    let fp = serde_json::from_str(footprint).map_err(|e| err(format!("footprint JSON: {e}")))?;
    Ok(kicad::write_footprint_file(&fp))
}

/// Read a .kicad_pcb (and its .kicad_pro for net classes): JSON {"design", "issues"}.
#[pyfunction]
#[pyo3(signature = (board, project=None))]
fn load_board(board: &str, project: Option<&str>) -> PyResult<String> {
    let (mut design, mut found) = kicad::read_board(board).map_err(err)?;
    if let Some(p) = project {
        found.extend(kicad_pro::read_project_into(&mut design, p).map_err(err)?);
    }
    text(json!({"design": design, "issues": issues(&found)}))
}

/// Write a design as a .kicad_pcb in the pinned dialect.
#[pyfunction]
fn save_board(design: &str) -> PyResult<String> {
    Ok(kicad::write_board(&design_of(design)?))
}

/// Write the .kicad_pro that goes with a board: net classes, and a
/// profile's minimums as KiCad's constraints.
#[pyfunction]
fn save_project(design: &str, profile: &str, file_name: &str) -> PyResult<String> {
    Ok(kicad_pro::write_project(&design_of(design)?, &pp_eda::kicad_constraints(&profile_of(profile)?), file_name))
}

/// The workspace's project graph as a design: JSON {"design", "map", "issues"}.
#[pyfunction]
fn from_project(project_json: &str, library_dir: &str) -> PyResult<String> {
    let library = Library::load_dir(Path::new(library_dir)).map_err(err)?;
    let read = project::read_project(project_json, &library).map_err(err)?;
    text(json!({"design": read.design, "map": read.map, "issues": issues(&read.issues)}))
}

/// A board description as a placed design: JSON {"design", "issues"}.
#[pyfunction]
fn from_netlist(description: &str, library_dir: &str) -> PyResult<String> {
    let library = Library::load_dir(Path::new(library_dir)).map_err(err)?;
    let (design, found) = netlist::read_netlist(description, &library).map_err(err)?;
    text(json!({"design": design, "issues": issues(&found)}))
}

/// DRC of a design under a rule profile: the report as JSON.
#[pyfunction]
#[pyo3(signature = (design, profile, copper_only=false))]
fn check(py: Python<'_>, design: &str, profile: &str, copper_only: bool) -> PyResult<String> {
    let (design, profile) = (design_of(design)?, profile_of(profile)?);
    let report = py.allow_threads(|| pp_eda_checks::drc_with(&design, &profile, &DrcOptions { copper_only }));
    serde_json::to_string(&report).map_err(|e| err(e.to_string()))
}

/// ERC of a design's netlist: the findings as JSON.
#[pyfunction]
fn erc(design: &str) -> PyResult<String> {
    serde_json::to_string(&pp_eda_checks::erc(&design_of(design)?)).map_err(|e| err(e.to_string()))
}

/// Route what is unconnected with the grid router, inside a profile's
/// limits: JSON {"design", "outcome"}.
#[pyfunction]
fn route(py: Python<'_>, design: &str, profile: &str) -> PyResult<String> {
    let (design, profile) = (design_of(design)?, profile_of(profile)?);
    let outcome = py.allow_threads(|| pp_eda_router::GridRouter.route(&design, &pp_eda::route_rules(&profile))).map_err(err)?;
    text(json!({"design": outcome.design, "outcome": outcome}))
}

/// Specctra DSN of a design, for an external router.
#[pyfunction]
fn save_dsn(design: &str) -> PyResult<String> {
    pp_eda_router::specctra::write_dsn(&design_of(design)?).map_err(err)
}

/// Add a Specctra session's wires and vias to a design: the design as JSON.
#[pyfunction]
fn apply_ses(design: &str, session: &str) -> PyResult<String> {
    Ok(pp_eda_router::specctra::apply_ses(&design_of(design)?, session).map_err(err)?.to_json())
}

/// Gerber and drill text of a design, read back and compared with it:
/// {layer stem or "PTH"/"NPTH": bytes, "verification.json": bytes}.
#[pyfunction]
#[pyo3(signature = (design, options=None))]
fn gerbers<'py>(py: Python<'py>, design: &str, options: Option<&str>) -> PyResult<Bound<'py, PyDict>> {
    let design = design_of(design)?;
    let options = fab_options(options)?;
    let made = py.allow_threads(|| -> Result<Vec<(String, Vec<u8>)>, String> {
        let layers = pp_eda_fab::gerbers(&design, &options)?;
        let (pth, npth) = pp_eda_fab::drills(&design)?;
        let verification = pp_eda_fab::verify(&design, &layers, &pth, &npth, &options)?;
        let mut files: Vec<(String, Vec<u8>)> = layers.into_iter().map(|(layer, text)| (layer.stem().to_string(), text.into_bytes())).collect();
        files.push(("PTH".into(), pth.into_bytes()));
        files.push(("NPTH".into(), npth.into_bytes()));
        files.push(("verification.json".into(), serde_json::to_vec(&verification).map_err(|e| e.to_string())?));
        Ok(files)
    });
    files_dict(py, made.map_err(err)?)
}

/// One fabricator's packet: every file by name (the archive, its members,
/// the BOM and placement files) and "verification.json".
#[pyfunction]
#[pyo3(signature = (design, fab, options=None))]
fn export<'py>(py: Python<'py>, design: &str, fab: &str, options: Option<&str>) -> PyResult<Bound<'py, PyDict>> {
    let design = design_of(design)?;
    let fab = Fab::parse(fab).map_err(err)?;
    let options = fab_options(options)?;
    let package = py.allow_threads(|| pp_eda_fab::package(&design, fab, &options)).map_err(err)?;
    let mut files = package.files;
    files.push((package.zip_name, package.zip));
    files.push(("verification.json".into(), serde_json::to_vec(&package.verification).map_err(|e| err(e.to_string()))?));
    files_dict(py, files)
}

/// The whole pipeline from a board description: every output by name
/// (see `report.json` among them). Raises with the step that failed.
#[pyfunction]
fn build_board<'py>(py: Python<'py>, description: &str, library_dir: &str, profile: &str) -> PyResult<Bound<'py, PyDict>> {
    let library = Library::load_dir(Path::new(library_dir)).map_err(err)?;
    let profile = profile_of(profile)?;
    let built = py.allow_threads(|| pp_eda::build(description, &library, &profile)).map_err(err)?;
    files_dict(py, built.files)
}

#[pymodule]
fn pp_eda_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(board_connectivity, m)?)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(edit_board, m)?)?;
    m.add_function(wrap_pyfunction!(board_scene, m)?)?;
    m.add_function(wrap_pyfunction!(kicad_dialect, m)?)?;
    m.add_function(wrap_pyfunction!(load_footprint, m)?)?;
    m.add_function(wrap_pyfunction!(save_footprint, m)?)?;
    m.add_function(wrap_pyfunction!(load_board, m)?)?;
    m.add_function(wrap_pyfunction!(save_board, m)?)?;
    m.add_function(wrap_pyfunction!(save_project, m)?)?;
    m.add_function(wrap_pyfunction!(from_project, m)?)?;
    m.add_function(wrap_pyfunction!(from_netlist, m)?)?;
    m.add_function(wrap_pyfunction!(check, m)?)?;
    m.add_function(wrap_pyfunction!(erc, m)?)?;
    m.add_function(wrap_pyfunction!(route, m)?)?;
    m.add_function(wrap_pyfunction!(save_dsn, m)?)?;
    m.add_function(wrap_pyfunction!(apply_ses, m)?)?;
    m.add_function(wrap_pyfunction!(gerbers, m)?)?;
    m.add_function(wrap_pyfunction!(export, m)?)?;
    m.add_function(wrap_pyfunction!(build_board, m)?)?;
    Ok(())
}

/// Physical pad islands using the DRC/CAM copper geometry and layer rules.
#[pyfunction]
fn board_connectivity(py: Python<'_>, design: &str) -> PyResult<String> {
    let design = design_of(design)?;
    let result = py.allow_threads(|| {
        let items = pp_eda_core::board_geom::copper_items(&design);
        pp_eda_core::board_geom::connectivity(&design, &items)
    });
    text(json!(result))
}
