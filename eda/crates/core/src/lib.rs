// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Peripheral Pretender EDA core: the design database (schematic and board
//! as one design), its units, and the geometry every other crate shares.
//! Headless, no I/O, builds for wasm32. See docs/design/eda-core.md.

pub mod board_geom;
pub mod edit;
pub mod scene;
pub mod geom;
pub mod ids;
pub mod model;
pub mod text;
pub mod units;

pub use geom::{Pt, Shape, V};
pub use model::*;
pub use units::{fmt_mm, mm, parse_mm, Mdeg, Nm};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
