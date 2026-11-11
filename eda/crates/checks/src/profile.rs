// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Fabricator rule profiles: data files (eda/profiles/*.json), each number
//! with the page it came from and the day it was read. A rule a fabricator
//! does not publish is absent, and a check without its number is skipped
//! and listed in the report, never guessed.

use pp_eda_core::units::Nm;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Source {
    pub url: String,
    pub fetched: String,
    pub what: String,
}

/// Limits in millimetres, as the data files give them.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Rules {
    pub min_track_width: Option<f64>,
    pub min_clearance: Option<f64>,
    pub min_via_drill: Option<f64>,
    pub min_via_diameter: Option<f64>,
    pub min_via_annular_ring: Option<f64>,
    pub min_pth_drill: Option<f64>,
    pub max_drill: Option<f64>,
    pub min_pth_annular_ring: Option<f64>,
    pub min_npth_drill: Option<f64>,
    pub min_plated_slot_width: Option<f64>,
    pub min_via_hole_to_hole: Option<f64>,
    pub min_pad_hole_to_hole: Option<f64>,
    pub min_via_hole_to_track: Option<f64>,
    pub min_pth_hole_to_track: Option<f64>,
    pub min_copper_to_edge: Option<f64>,
    pub min_silk_width: Option<f64>,
    pub min_silk_text_height: Option<f64>,
    pub min_silk_to_pad: Option<f64>,
    pub min_mask_bridge: Option<f64>,
    pub min_board_size: Option<(f64, f64)>,
    pub max_board_size: Option<(f64, f64)>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Profile {
    pub schema: u32,
    pub id: String,
    pub name: String,
    pub fab: String,
    pub units: String,
    pub sources: Vec<Source>,
    pub notes: Vec<String>,
    pub rules: Rules,
    /// Values the fabricator recommends above its minimum: a finding
    /// between the two is a warning.
    pub recommended: Rules,
    pub quotes: BTreeMap<String, String>,
    pub not_published: BTreeMap<String, String>,
    /// Solder-mask opening beyond the pad, each side.
    pub mask_expansion: f64,
}

pub fn nm(mm: f64) -> f64 {
    (mm * 1e6).round()
}

pub fn to_nm(mm: f64) -> Nm {
    (mm * 1e6).round() as Nm
}

impl Profile {
    pub fn from_json(text: &str) -> Result<Profile, String> {
        let profile: Profile = serde_json::from_str(text).map_err(|e| format!("rule profile: {e}"))?;
        if profile.schema != 1 {
            return Err(format!("rule profile schema {} is not supported", profile.schema));
        }
        if profile.units != "mm" {
            return Err("a rule profile must state \"units\": \"mm\"".into());
        }
        if profile.id.is_empty() {
            return Err("a rule profile needs an id".into());
        }
        Ok(profile)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shipped_profiles_load_and_cite_their_sources() {
        for (name, text) in [
            ("jlcpcb", include_str!("../../../profiles/jlcpcb-2layer-1oz.json")),
            ("pcbway", include_str!("../../../profiles/pcbway-2layer-standard.json")),
        ] {
            let p = Profile::from_json(text).unwrap_or_else(|e| panic!("{name}: {e}"));
            assert!(!p.sources.is_empty() && p.sources.iter().all(|s| s.url.starts_with("https://") && s.fetched.len() == 10), "{name}");
            // Every rule that has a number has the text it was read from.
            let rules = serde_json::to_value(&p.rules).unwrap();
            for (key, value) in rules.as_object().unwrap() {
                if !value.is_null() {
                    assert!(p.quotes.contains_key(key), "{name}: {key} has no quote");
                } else {
                    assert!(!p.quotes.contains_key(key), "{name}: {key} is quoted but has no number");
                }
            }
        }
        let jlc = Profile::from_json(include_str!("../../../profiles/jlcpcb-2layer-1oz.json")).unwrap();
        assert_eq!(jlc.rules.min_track_width, Some(0.10));
        assert_eq!(jlc.rules.min_pth_annular_ring, Some(0.18));
        let pcbway = Profile::from_json(include_str!("../../../profiles/pcbway-2layer-standard.json")).unwrap();
        assert_eq!(pcbway.rules.min_copper_to_edge, None);
        assert!(pcbway.not_published.contains_key("min_copper_to_edge"));
        assert!(Profile::from_json("{\"schema\":1,\"id\":\"x\",\"units\":\"mm\",\"rules\":{\"min_trak\":1}}").is_err());
    }
}
