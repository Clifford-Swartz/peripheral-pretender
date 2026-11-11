// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Checks of the EDA core: DRC against a fabricator's rule profile and the
//! design's net classes, and ERC on the netlist.

pub mod drc;
pub mod erc;
pub mod profile;

pub use drc::{drc, drc_with, DrcOptions, Report, Severity, Violation};
pub use erc::erc;
pub use profile::Profile;
