// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Routing behind one interface. A router takes a placed design and rules
//! and returns the design with tracks and vias added; which engine did it
//! is the caller's choice. Two are here: a small grid router of our own,
//! and any external autorouter that speaks Specctra (it is run as a
//! separate process on a DSN file and its session file is read back, so
//! its licence stays its own).

pub mod grid;
pub mod specctra;

use pp_eda_core::model::Design;
use pp_eda_core::units::Nm;
use serde::Serialize;

pub use grid::GridRouter;

/// What a router must respect beyond the design's net classes (which give
/// each net its track width, clearance and via).
#[derive(Clone, Debug, PartialEq)]
pub struct RouteRules {
    /// Grid pitch of a grid router.
    pub grid: Nm,
    /// A floor under every net class clearance.
    pub min_clearance: Nm,
    pub edge_clearance: Nm,
    pub via_hole_to_copper: Nm,
    pub pth_hole_to_copper: Nm,
    pub via_hole_to_hole: Nm,
    pub pad_hole_to_hole: Nm,
    /// What a via costs, as a track length.
    pub via_cost: Nm,
    /// Extra cost of bottom-layer track, as a fraction of its length.
    pub back_penalty: f64,
    /// Whole-board attempts, failed nets first on each retry.
    pub max_passes: usize,
    /// Search effort allowed for one connection.
    pub max_expansions: usize,
}

impl Default for RouteRules {
    fn default() -> Self {
        RouteRules {
            grid: 250_000,
            min_clearance: 0,
            edge_clearance: 300_000,
            via_hole_to_copper: 250_000,
            pth_hole_to_copper: 350_000,
            via_hole_to_hole: 250_000,
            pad_hole_to_hole: 500_000,
            via_cost: 3_000_000,
            back_penalty: 0.1,
            max_passes: 8,
            max_expansions: 400_000,
        }
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct RouteOutcome {
    #[serde(skip)]
    pub design: Design,
    /// Pad-to-pad connections that were asked for.
    pub connections: usize,
    pub routed: usize,
    /// `net: pad` for each connection not made.
    pub failed: Vec<String>,
    pub passes: usize,
    pub tracks: usize,
    pub vias: usize,
}

pub trait Router {
    fn name(&self) -> &str;
    /// Route what is not yet connected. Copper already on the board stays.
    fn route(&self, design: &Design, rules: &RouteRules) -> Result<RouteOutcome, String>;
}

/// An external autorouter run as a separate process: the design goes out
/// as a DSN file, the program is run, its SES file is read back.
/// `command` is the program and its arguments; `{dsn}` and `{ses}` in an
/// argument are replaced by the two file paths. For Freerouting:
/// `["java", "-jar", "freerouting.jar", "-de", "{dsn}", "-do", "{ses}"]`.
#[cfg(not(target_arch = "wasm32"))]
pub struct ExternalRouter {
    pub name: String,
    pub command: Vec<String>,
    pub work_dir: std::path::PathBuf,
}

#[cfg(not(target_arch = "wasm32"))]
impl Router for ExternalRouter {
    fn name(&self) -> &str {
        &self.name
    }

    fn route(&self, design: &Design, _rules: &RouteRules) -> Result<RouteOutcome, String> {
        if self.command.is_empty() {
            return Err("no external router command is configured".into());
        }
        let dsn = self.work_dir.join("board.dsn");
        let ses = self.work_dir.join("board.ses");
        std::fs::create_dir_all(&self.work_dir).map_err(|e| format!("{}: {e}", self.work_dir.display()))?;
        let _ = std::fs::remove_file(&ses);
        std::fs::write(&dsn, specctra::write_dsn(design)?).map_err(|e| format!("{}: {e}", dsn.display()))?;
        let fill = |a: &String| a.replace("{dsn}", &dsn.to_string_lossy()).replace("{ses}", &ses.to_string_lossy());
        let status = std::process::Command::new(&self.command[0]).args(self.command[1..].iter().map(fill)).status().map_err(|e| format!("could not run {}: {e}", self.command[0]))?;
        if !status.success() {
            return Err(format!("{} exited with {status}", self.command[0]));
        }
        let text = std::fs::read_to_string(&ses).map_err(|e| format!("the router wrote no session file ({}): {e}", ses.display()))?;
        let routed = specctra::apply_ses(design, &text)?;
        let before = unconnected(design);
        let after = unconnected(&routed);
        Ok(RouteOutcome {
            connections: before,
            routed: before.saturating_sub(after),
            failed: if after == 0 { Vec::new() } else { vec![format!("{after} connection(s) left open by {}", self.name)] },
            passes: 1,
            tracks: routed.board.tracks.len() - design.board.tracks.len(),
            vias: routed.board.vias.len() - design.board.vias.len(),
            design: routed,
        })
    }
}

/// Connections the copper does not yet make.
pub fn unconnected(design: &Design) -> usize {
    let items = pp_eda_core::board_geom::copper_items(design);
    pp_eda_core::board_geom::connectivity(design, &items).groups.values().map(|g| g.len().saturating_sub(1)).sum()
}

#[cfg(test)]
mod tests {
    use super::*;
    use pp_eda_checks::{drc, Profile};
    use pp_eda_core::geom::Pt;
    use pp_eda_core::model::*;

    fn pad(n: &str, x: i64, y: i64) -> Pad {
        Pad { number: n.into(), at: Pt::new(x, y), size: (1_000_000, 1_200_000), layers: vec![F_CU.into(), F_MASK.into(), F_PASTE.into()], ..Default::default() }
    }

    fn two_pin(reference: &str, x: i64, y: i64, rotation: i32) -> Component {
        Component {
            reference: reference.into(),
            pins: vec![Pin { number: "1".into(), ..Default::default() }, Pin { number: "2".into(), ..Default::default() }],
            footprint: Some(Footprint { name: "Lib:R".into(), layer: F_CU.into(), pads: vec![pad("1", -1_000_000, 0), pad("2", 1_000_000, 0)], ..Default::default() }),
            placement: Some(Placement { at: Pt::new(x, y), rotation, side: Side::Front }),
            ..Default::default()
        }
    }

    /// Four parts whose nets must cross: A joins R1.2-R4.1, B joins
    /// R2.2-R3.1 through the same middle, C is a three-pin net.
    fn board() -> Design {
        let mut d = Design::new("route");
        d.components.push(two_pin("R1", 4_000_000, 4_000_000, 0));
        d.components.push(two_pin("R2", 4_000_000, 12_000_000, 0));
        d.components.push(two_pin("R3", 16_000_000, 4_000_000, 0));
        d.components.push(two_pin("R4", 16_000_000, 12_000_000, 90_000));
        let n = |r: &str, p: &str| Node { reference: r.into(), pin: p.into() };
        d.nets.push(Net { name: "A".into(), class: String::new(), nodes: vec![n("R1", "2"), n("R4", "1")] });
        d.nets.push(Net { name: "B".into(), class: String::new(), nodes: vec![n("R2", "2"), n("R3", "1")] });
        d.nets.push(Net { name: "C".into(), class: "Wide".into(), nodes: vec![n("R1", "1"), n("R2", "1"), n("R4", "2")] });
        d.board.net_classes.push(NetClass { name: "Wide".into(), clearance: 200_000, track_width: 400_000, via_diameter: 800_000, via_drill: 400_000 });
        d.board.outline = vec![Pt::new(0, 0), Pt::new(20_000_000, 0), Pt::new(20_000_000, 16_000_000), Pt::new(0, 16_000_000)];
        d.normalize();
        d
    }

    fn jlcpcb() -> Profile {
        Profile::from_json(include_str!("../../../profiles/jlcpcb-2layer-1oz.json")).unwrap()
    }

    #[test]
    fn a_connected_island_can_be_reached_at_another_pad() {
        let mut d = board();
        d.components = vec![two_pin("R1", 3_000_000, 8_000_000, 0),
                            two_pin("R2", 15_000_000, 8_000_000, 0),
                            two_pin("R3", 15_000_000, 12_000_000, 0)];
        for component in &mut d.components {
            component.pins.retain(|p| p.number == "2");
            component.footprint.as_mut().unwrap().pads.retain(|p| p.number == "2");
        }
        let node = |r: &str| Node { reference: r.into(), pin: "2".into() };
        d.nets = vec![Net { name: "A".into(), class: "Wide".into(),
                           nodes: vec![node("R1"), node("R2"), node("R3")] },
                      Net { name: "WALL".into(), ..Default::default() }];
        // Existing thin copper joins R1 and R2 through a gap too narrow
        // for a new Wide track. R3 must join the island at R2, not R1.
        d.board.tracks.push(Track { start: Pt::new(4_000_000, 8_000_000),
            end: Pt::new(16_000_000, 8_000_000), width: 100_000,
            layer: F_CU.into(), net: "A".into(), ..Default::default() });
        for layer in [F_CU, B_CU] {
            for (a, b) in [(600_000, 7_600_000), (8_400_000, 15_400_000)] {
                d.board.tracks.push(Track { start: Pt::new(10_000_000, a),
                    end: Pt::new(10_000_000, b), width: 300_000,
                    layer: layer.into(), net: "WALL".into(), ..Default::default() });
            }
        }
        d.normalize();
        assert_eq!(unconnected(&d), 1);
        let out = GridRouter.route(&d, &RouteRules::default()).unwrap();
        assert!(out.failed.is_empty(), "{:?}", out.failed);
        assert_eq!(unconnected(&out.design), 0);
        assert_eq!(&out.design.board.tracks[..d.board.tracks.len()], &d.board.tracks[..]);
        assert!(!drc(&out.design, &jlcpcb()).violations.iter().any(|v|
            matches!(v.rule.as_str(), "clearance" | "short")));
    }

    #[test]
    fn grid_router_connects_everything_and_the_result_is_clean() {
        let d = board();
        assert_eq!(unconnected(&d), 4);
        let out = GridRouter.route(&d, &RouteRules::default()).unwrap();
        assert_eq!((out.connections, out.routed), (4, 4), "{:?}", out.failed);
        assert_eq!(unconnected(&out.design), 0);
        let report = drc(&out.design, &jlcpcb());
        assert!(report.clean(), "{:#?}", report.violations);
        assert!(out.design.board.tracks.iter().filter(|t| t.net == "C").all(|t| t.width == 400_000));
        // Deterministic: the same board routes to the same copper.
        let again = GridRouter.route(&d, &RouteRules::default()).unwrap();
        assert_eq!(again.design, out.design);
        // Nothing left to do on a routed board.
        let more = GridRouter.route(&out.design, &RouteRules::default()).unwrap();
        assert_eq!((more.connections, more.tracks), (0, 0));
    }

    #[test]
    fn a_wall_forces_a_via_and_an_impossible_net_is_reported() {
        let mut d = board();
        d.nets.retain(|n| n.name == "A");
        // A foreign track across the whole board on top: A must go under it.
        d.nets.push(Net { name: "WALL".into(), class: String::new(), nodes: vec![] });
        d.board.tracks.push(Track { start: Pt::new(10_000_000, 600_000), end: Pt::new(10_000_000, 15_400_000), width: 300_000, layer: F_CU.into(), net: "WALL".into(), ..Default::default() });
        d.normalize();
        let out = GridRouter.route(&d, &RouteRules::default()).unwrap();
        assert_eq!(out.failed, Vec::<String>::new());
        assert_eq!(out.vias, 2);
        assert!(drc(&out.design, &jlcpcb()).violations.iter().all(|v| v.rule == "dangling-copper"));
        // The same wall on both layers: no way through, and it says so.
        d.board.tracks.push(Track { layer: B_CU.into(), ..d.board.tracks[0].clone() });
        d.board.tracks[1].uuid.clear();
        d.normalize();
        let out = GridRouter.route(&d, &RouteRules { max_passes: 2, ..Default::default() }).unwrap();
        assert_eq!(out.routed, 0);
        assert_eq!(out.failed.len(), 1);
        assert!(out.failed[0].starts_with("A: pad R"), "{:?}", out.failed);
    }

    #[test]
    fn specctra_out_and_back() {
        let d = board();
        let dsn = specctra::write_dsn(&d).unwrap();
        for needle in ["(pcb \"route\"", "(string_quote \")", "(boundary", "(path pcb 0 0 0 20000 0 20000 -16000 0 -16000 0 0)", "(place \"R4\" 16000 -12000 front 90", "(pin \"Rect[T]Pad_1000x1200_um\" \"1\" -1000 0)", "(net \"C\"", "(pins \"R1\"-\"1\" \"R2\"-\"1\" \"R4\"-\"2\")", "(class \"Wide\" \"\" \"C\"", "(use_via \"Via[0-1]_800:400_um\")", "(width 400)"] {
            assert!(dsn.replace(['\n', '\t'], " ").split_whitespace().collect::<Vec<_>>().join(" ").contains(needle), "{needle}\n{dsn}");
        }
        // Route with our own router, hand the result over as a session,
        // read the session back onto the unrouted board: the same copper.
        let routed = GridRouter.route(&d, &RouteRules::default()).unwrap().design;
        let ses = specctra::write_ses(&routed);
        let back = specctra::apply_ses(&d, &ses).unwrap();
        let key = |d: &Design| {
            let mut t: Vec<_> = d.board.tracks.iter().map(|t| (t.net.clone(), t.layer.clone(), t.start, t.end, t.width)).collect();
            t.sort();
            let mut v: Vec<_> = d.board.vias.iter().map(|v| (v.net.clone(), v.at, v.diameter, v.drill)).collect();
            v.sort();
            (t, v)
        };
        assert_eq!(key(&back), key(&routed));
        // A session in a router's own style: tenths of a micrometre, a
        // multi-point path, a via from the session's library.
        let foreign = r#"(session board.ses (base_design board.dsn)
          (routes (resolution um 10) (parser (string_quote ") (host_cad "Freerouting"))
            (library_out (padstack "Via[0-1]_800:400_um" (shape (circle F.Cu 8000 0 0)) (shape (circle B.Cu 8000 0 0)) (attach off)))
            (network_out (net C (wire (path F.Cu 4000 30000 -40000 30000 -80000 50000 -100000)) (via "Via[0-1]_800:400_um" 50000 -100000)))))"#;
        let got = specctra::apply_ses(&d, foreign).unwrap();
        assert_eq!(got.board.tracks.len(), 2);
        assert_eq!((got.board.tracks[1].start, got.board.tracks[1].end, got.board.tracks[1].width), (Pt::new(3_000_000, 8_000_000), Pt::new(5_000_000, 10_000_000), 400_000));
        assert_eq!((got.board.vias[0].at, got.board.vias[0].diameter, got.board.vias[0].drill), (Pt::new(5_000_000, 10_000_000), 800_000, 400_000));
        assert!(specctra::apply_ses(&d, &foreign.replace("(net C", "(net NOPE")).is_err());
    }
}
