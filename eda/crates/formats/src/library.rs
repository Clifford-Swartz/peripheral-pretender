// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! A footprint library: `.kicad_mod` files found under a folder at run
//! time. Footprints are data kept outside this crate (KiCad's library is
//! CC-BY-SA 4.0 with its design exception, shipped as its own attributed
//! folder or pack); nothing here embeds one.

use crate::kicad::{read_footprint_file, Issue};
use pp_eda_core::model::Footprint;
use std::collections::BTreeMap;
use std::path::Path;

#[derive(Clone, Debug, Default)]
pub struct Library {
    /// By file stem (`TQFP-48_7x7mm_P0.5mm`).
    footprints: BTreeMap<String, Footprint>,
    /// `Package_QFP:TQFP-48_7x7mm_P0.5mm` -> file stem.
    qualified: BTreeMap<String, String>,
    pub issues: Vec<Issue>,
}

impl Library {
    /// Add one footprint from its text. `library` is the `.pretty` folder
    /// name without the extension, or empty.
    pub fn add(&mut self, library: &str, stem: &str, text: &str) -> Result<(), String> {
        let (mut footprint, issues) = read_footprint_file(text).map_err(|e| format!("{stem}: {e}"))?;
        if !library.is_empty() {
            footprint.name = format!("{library}:{stem}");
            self.qualified.insert(footprint.name.clone(), stem.to_string());
        } else {
            footprint.name = stem.to_string();
        }
        self.issues.extend(issues.into_iter().filter(|i| i.severity == "warning").map(|i| Issue { severity: i.severity, what: format!("{stem}: {}", i.what) }));
        self.footprints.insert(stem.to_string(), footprint);
        Ok(())
    }

    /// Load every `.kicad_mod` under `root`, one level of folders deep
    /// (`root/*.kicad_mod` and `root/*.pretty/*.kicad_mod`).
    pub fn load_dir(root: &Path) -> Result<Library, String> {
        let mut library = Library::default();
        let mut files: Vec<(String, std::path::PathBuf)> = Vec::new();
        let list = |dir: &Path| -> Result<Vec<std::path::PathBuf>, String> {
            let mut v: Vec<_> = std::fs::read_dir(dir).map_err(|e| format!("{}: {e}", dir.display()))?.filter_map(|e| e.ok()).map(|e| e.path()).collect();
            v.sort();
            Ok(v)
        };
        for path in list(root)? {
            if path.is_dir() {
                let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
                let lib = name.strip_suffix(".pretty").unwrap_or(name).to_string();
                for inner in list(&path)? {
                    if inner.extension().and_then(|e| e.to_str()) == Some("kicad_mod") {
                        files.push((lib.clone(), inner));
                    }
                }
            } else if path.extension().and_then(|e| e.to_str()) == Some("kicad_mod") {
                files.push((String::new(), path));
            }
        }
        for (lib, path) in files {
            let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
            let text = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
            library.add(&lib, &stem, &text)?;
        }
        Ok(library)
    }

    /// Look a footprint up by `Library:Name` or by `Name`.
    pub fn get(&self, name: &str) -> Option<&Footprint> {
        if let Some(stem) = self.qualified.get(name) {
            return self.footprints.get(stem);
        }
        let stem = name.rsplit_once(':').map(|(_, s)| s).unwrap_or(name);
        self.footprints.get(stem)
    }

    pub fn names(&self) -> Vec<&str> {
        self.footprints.keys().map(|k| k.as_str()).collect()
    }

    pub fn len(&self) -> usize {
        self.footprints.len()
    }

    pub fn is_empty(&self) -> bool {
        self.footprints.is_empty()
    }
}
