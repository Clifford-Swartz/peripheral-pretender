// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! The fabrication frame: every output file (Gerber, drill, placement)
//! uses it, so they register. The origin is the lower-left corner of the
//! board outline's bounding box, X to the right, Y up; board coordinates
//! have Y down, so Y flips. Bottom layers are not mirrored: all files are
//! seen from the top, as fabricators expect.

use pp_eda_core::geom::{BBox, Pt, V};
use pp_eda_core::model::Design;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub x0: i64,
    pub y1: i64,
    pub width: i64,
    pub height: i64,
}

impl Frame {
    pub fn of(design: &Design) -> Result<Frame, String> {
        if design.board.outline.len() < 3 {
            return Err("the board has no closed outline".into());
        }
        let b = BBox::of(&design.board.outline.iter().map(|p| p.v()).collect::<Vec<V>>());
        Ok(Frame { x0: b.min.x as i64, y1: b.max.y as i64, width: (b.max.x - b.min.x) as i64, height: (b.max.y - b.min.y) as i64 })
    }

    /// Board coordinates to fabrication coordinates, in nanometres.
    pub fn to_fab(&self, p: V) -> Pt {
        Pt::new(p.x.round() as i64 - self.x0, self.y1 - p.y.round() as i64)
    }

    pub fn to_fab_v(&self, p: V) -> V {
        V::new(p.x - self.x0 as f64, self.y1 as f64 - p.y)
    }
}
