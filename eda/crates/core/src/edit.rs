// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Pure, atomic board edits. UI and automation submit the same commands.
//! Connectivity is never rewritten by a physical placement or copper deletion.
use crate::{Design, Placement, Pt, Track};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Edit {
    PlaceFootprint { reference: String, at: Pt, rotation: i32 },
    DeleteTracks { uuids: Vec<String> },
    /// Internal inverse of DeleteTracks. Session frontends keep this undo-only.
    RestoreTracks { tracks: Vec<SavedTrack> },
    Batch { edits: Vec<Edit> },
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SavedTrack { pub index: usize, pub track: Track }

#[derive(Debug, Serialize)]
pub struct Applied {
    pub design: Design,
    pub inverse: Edit,
    pub changed: bool,
}

fn locked(unknown: &[String]) -> bool {
    unknown.iter().any(|s| s == "(locked)" || s == "(locked yes)")
}
fn bounded(p: Pt) -> bool { p.x.abs_diff(0) <= 1_000_000_000 && p.y.abs_diff(0) <= 1_000_000_000 }

fn apply_inner(design: &mut Design, edit: &Edit, depth: usize, budget: &mut usize) -> Result<Edit, String> {
    if depth > 8 || *budget == 0 { return Err("edit batch is too large or deeply nested".into()); }
    *budget -= 1;
    match edit {
        Edit::PlaceFootprint { reference, at, rotation } => {
            if !bounded(*at) || !(-360_000..=360_000).contains(rotation) { return Err("placement is outside the supported coordinate/angle range".into()); }
            let c = design.components.iter_mut().find(|c| c.reference == *reference).ok_or_else(|| format!("unknown footprint {reference}"))?;
            let fp = c.footprint.as_ref().ok_or_else(|| format!("{reference} has no footprint"))?;
            if locked(&fp.unknown) { return Err(format!("{reference} is locked")); }
            let old = c.placement.clone().ok_or_else(|| format!("{reference} is not placed"))?;
            c.placement = Some(Placement { at: *at, rotation: rotation.rem_euclid(360_000), side: old.side });
            Ok(Edit::PlaceFootprint { reference: reference.clone(), at: old.at, rotation: old.rotation })
        }
        Edit::DeleteTracks { uuids } => {
            if uuids.is_empty() || uuids.len() > 4096 { return Err("choose between 1 and 4096 track segments".into()); }
            let wanted: BTreeSet<_> = uuids.iter().collect();
            if wanted.len() != uuids.len() || uuids.iter().any(|s| s.is_empty()) { return Err("track identities must be nonempty and unique".into()); }
            let tracks: Vec<_> = design.board.tracks.iter().enumerate().filter(|(_, t)| wanted.contains(&t.uuid)).map(|(index, t)| SavedTrack { index, track: t.clone() }).collect();
            if tracks.len() != uuids.len() { return Err("a selected track no longer exists or its identity is ambiguous".into()); }
            if tracks.iter().any(|t| locked(&t.track.unknown)) { return Err("a selected track is locked".into()); }
            design.board.tracks.retain(|t| !wanted.contains(&t.uuid));
            Ok(Edit::RestoreTracks { tracks })
        }
        Edit::RestoreTracks { tracks } => {
            if tracks.is_empty() || tracks.len() > 4096 { return Err("invalid track restore".into()); }
            let mut tracks = tracks.clone();
            tracks.sort_by_key(|t| t.index);
            let mut ids: BTreeSet<String> = design.board.tracks.iter().map(|t| t.uuid.clone()).collect();
            let mut indices = BTreeSet::new();
            for (offset, saved) in tracks.iter().enumerate() {
                let t = &saved.track;
                if !ids.insert(t.uuid.clone()) || t.uuid.is_empty() || !indices.insert(saved.index)
                    || saved.index > design.board.tracks.len() + offset || !bounded(t.start) || !bounded(t.end)
                    || t.width <= 0 || t.width > 10_000_000 || !matches!(t.layer.as_str(), "F.Cu" | "B.Cu")
                    || !design.nets.iter().any(|n| n.name == t.net) { return Err("invalid track restore geometry or identity".into()); }
            }
            let uuids = tracks.iter().map(|t| t.track.uuid.clone()).collect();
            for saved in tracks { design.board.tracks.insert(saved.index, saved.track); }
            Ok(Edit::DeleteTracks { uuids })
        }
        Edit::Batch { edits } => {
            let mut inverse = Vec::with_capacity(edits.len());
            for edit in edits { inverse.push(apply_inner(design, edit, depth + 1, budget)?); }
            inverse.reverse();
            Ok(Edit::Batch { edits: inverse })
        }
    }
}

pub fn apply(design: &Design, edit: &Edit) -> Result<Applied, String> {
    let mut result = design.clone();
    let inverse = apply_inner(&mut result, edit, 0, &mut 512)?;
    crate::board_geom::validate_footprint_cutouts(&result)?;
    let changed = result != *design;
    Ok(Applied { design: result, inverse, changed })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Component, Footprint, Net, Side};
    fn board() -> Design {
        let mut d = Design::new("editing");
        d.components.push(Component { reference: "U1".into(), footprint: Some(Footprint::default()), placement: Some(Placement { at: Pt::new(10, 20), rotation: 0, side: Side::Front }), ..Default::default() });
        d.nets.push(Net { name: "N".into(), ..Default::default() });
        for i in 0..4 { d.board.tracks.push(Track { start: Pt::new(i, 0), end: Pt::new(i + 1, 0), width: 1000, layer: "F.Cu".into(), net: "N".into(), uuid: i.to_string(), unknown: vec!["(custom preserved)".into()] }); }
        d
    }
    #[test]
    fn compound_edit_round_trips_without_changing_nets_or_other_copper() {
        let original = board();
        let edit = Edit::Batch { edits: vec![Edit::PlaceFootprint { reference: "U1".into(), at: Pt::new(300, 400), rotation: 90_000 }, Edit::DeleteTracks { uuids: vec!["1".into(), "3".into()] }] };
        let changed = apply(&original, &edit).unwrap();
        assert!(changed.changed);
        assert_eq!(changed.design.nets, original.nets);
        assert_eq!(changed.design.board.tracks, vec![original.board.tracks[0].clone(), original.board.tracks[2].clone()]);
        assert_eq!(apply(&changed.design, &changed.inverse).unwrap().design, original);
    }
    #[test]
    fn failed_batch_leaves_the_original_untouched_and_locked_items_are_refused() {
        let original = board();
        let bad = Edit::Batch { edits: vec![Edit::DeleteTracks { uuids: vec!["1".into()] }, Edit::PlaceFootprint { reference: "missing".into(), at: Pt::new(0, 0), rotation: 0 }] };
        assert!(apply(&original, &bad).is_err());
        assert_eq!(original, board());
        let mut locked_board = original.clone();
        locked_board.board.tracks[0].unknown.push("(locked yes)".into());
        assert!(apply(&locked_board, &Edit::DeleteTracks { uuids: vec!["0".into()] }).is_err());
        assert!(apply(&original, &Edit::DeleteTracks { uuids: vec!["1".into(), "1".into()] }).is_err());
        let same = Edit::PlaceFootprint { reference: "U1".into(), at: Pt::new(10, 20), rotation: 0 };
        assert!(!apply(&original, &same).unwrap().changed);
    }
}
