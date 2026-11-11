// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! File formats of the EDA core: KiCad boards, footprints and projects in
//! one pinned dialect, and the workspace's project graph.

pub mod kicad;
pub mod kicad_pro;
pub mod library;
pub mod netlist;
pub mod project;
pub mod sexpr;

pub use kicad::Issue;
