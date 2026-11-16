// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! A small grid router: A* over a square grid on two layers, with vias,
//! one connection at a time, whole-board retry with the failed nets first.
//!
//! It is good enough for a small two-layer board and no better. What it
//! does get right is legality: every step it takes is tested with the same
//! shapes and the same distance function the DRC uses, against the
//! clearance the DRC will ask for, so a route it returns is clean by
//! construction rather than by a margin.

use crate::{RouteOutcome, RouteRules, Router};
use pp_eda_core::board_geom::{self as bg, CopperKind, ItemRef};
use pp_eda_core::geom::{point_in_polygon, BBox, Pt, Shape, V};
use pp_eda_core::model::{Design, Track, Via, B_CU, F_CU};
use std::collections::{BTreeMap, BinaryHeap, HashMap};

pub struct GridRouter;

#[derive(Clone)]
struct Obstacle {
    shape: Shape,
    bbox: BBox,
    net: usize,
    front: bool,
    back: bool,
    /// A drilled hole: keeps other nets away on every layer, and other
    /// holes away whatever their net.
    hole: Option<bool>,
    smd_pad: bool,
}

struct World {
    obstacles: Vec<Obstacle>,
    cells: HashMap<(i32, i32), Vec<usize>>,
    edges: Vec<(V, V)>,
    outline: Vec<V>,
    cutouts: Vec<Vec<V>>,
    cell: f64,
}

const NO_NET: usize = usize::MAX;

impl World {
    fn add(&mut self, o: Obstacle) {
        let id = self.obstacles.len();
        let (x0, y0) = ((o.bbox.min.x / self.cell).floor() as i32, (o.bbox.min.y / self.cell).floor() as i32);
        let (x1, y1) = ((o.bbox.max.x / self.cell).floor() as i32, (o.bbox.max.y / self.cell).floor() as i32);
        for x in x0..=x1 {
            for y in y0..=y1 {
                self.cells.entry((x, y)).or_default().push(id);
            }
        }
        self.obstacles.push(o);
    }

    fn near(&self, b: BBox, reach: f64, mut visit: impl FnMut(&Obstacle) -> bool) -> bool {
        let g = b.grow(reach);
        let (x0, y0) = ((g.min.x / self.cell).floor() as i32, (g.min.y / self.cell).floor() as i32);
        let (x1, y1) = ((g.max.x / self.cell).floor() as i32, (g.max.y / self.cell).floor() as i32);
        for x in x0..=x1 {
            for y in y0..=y1 {
                if let Some(ids) = self.cells.get(&(x, y)) {
                    for id in ids {
                        let o = &self.obstacles[*id];
                        if o.bbox.gap(g) <= 0.0 && !visit(o) {
                            return false;
                        }
                    }
                }
            }
        }
        true
    }

    fn inside_board(&self, p: V) -> bool {
        point_in_polygon(p, &self.outline) && !self.cutouts.iter().any(|c| point_in_polygon(p, c))
    }

    fn edge_ok(&self, shape: &Shape, clearance: f64) -> bool {
        self.edges.iter().all(|(a, b)| shape.gap(&Shape::capsule(*a, *b, 0.0)) >= clearance)
    }

    /// May copper of `net` with this shape sit on `layer` (0 front, 1 back)?
    fn copper_ok(&self, shape: &Shape, net: usize, layer: usize, rules: &RouteRules, clearance: f64) -> bool {
        if !self.edge_ok(shape, rules.edge_clearance as f64) {
            return false;
        }
        let reach = clearance.max(rules.pth_hole_to_copper as f64).max(rules.via_hole_to_copper as f64);
        self.near(shape.bbox(), reach, |o| {
            if o.net == net {
                return true;
            }
            match o.hole {
                Some(via) => shape.gap(&o.shape) >= if via { rules.via_hole_to_copper } else { rules.pth_hole_to_copper } as f64,
                None => !(if layer == 0 { o.front } else { o.back }) || shape.gap(&o.shape) >= clearance,
            }
        })
    }

    fn via_ok(&self, at: V, net: usize, rules: &RouteRules, clearance: f64, diameter: f64, drill: f64) -> bool {
        let pad = Shape::circle(at, diameter / 2.0);
        let hole = Shape::circle(at, drill / 2.0);
        if !self.copper_ok(&pad, net, 0, rules, clearance) || !self.copper_ok(&pad, net, 1, rules, clearance) {
            return false;
        }
        let reach = (rules.via_hole_to_copper.max(rules.pad_hole_to_hole).max(rules.via_hole_to_hole)) as f64 + diameter;
        self.near(pad.bbox(), reach, |o| match o.hole {
            // Hole to hole, whatever the nets.
            Some(via) => hole.gap(&o.shape) >= if via { rules.via_hole_to_hole } else { rules.pad_hole_to_hole } as f64,
            // The new hole to other-net copper on either layer; and never
            // a via in a surface-mount pad, even of its own net.
            None => (o.net == net || hole.gap(&o.shape) >= rules.via_hole_to_copper as f64) && !(o.smd_pad && pad.gap(&o.shape) < 0.0),
        })
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Debug)]
struct State {
    i: i32,
    j: i32,
    layer: u8,
}

struct Pin {
    item: ItemRef,
    center: V,
    shape: Shape,
    front: bool,
    back: bool,
    // Other pads already joined to this one. Any of them is a valid
    // landing, even when the first pad has been surrounded by copper.
    alternatives: Vec<Pin>,
}

struct NetPlan {
    name: String,
    id: usize,
    pins: Vec<Pin>,
    width: f64,
    clearance: f64,
    via_diameter: f64,
    via_drill: f64,
    span: f64,
}

const DIRS: [(i32, i32); 8] = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)];

fn node(s: State, grid: f64) -> V {
    V::new(s.i as f64 * grid, s.j as f64 * grid)
}

struct Pass {
    tracks: Vec<Track>,
    vias: Vec<Via>,
    failed: Vec<String>,
}

fn route_pass(design: &Design, rules: &RouteRules, order: &[usize], plans: &[NetPlan], base: &World) -> Pass {
    let grid = rules.grid as f64;
    let mut world = World { obstacles: base.obstacles.clone(), cells: base.cells.clone(), edges: base.edges.clone(), outline: base.outline.clone(), cutouts: base.cutouts.clone(), cell: base.cell };
    let mut pass = Pass { tracks: Vec::new(), vias: Vec::new(), failed: Vec::new() };
    let b = BBox::of(&world.outline);
    let (imin, imax) = ((b.min.x / grid).ceil() as i32, (b.max.x / grid).floor() as i32);
    let (jmin, jmax) = ((b.min.y / grid).ceil() as i32, (b.max.y / grid).floor() as i32);
    let via_cost = rules.via_cost as f64;

    for &pi in order {
        let plan = &plans[pi];
        // Access states of each pin: grid nodes inside the pad from which
        // a stub to the pad centre is legal.
        let access = |world: &World, island: &Pin| -> BTreeMap<State, V> {
            let mut out = BTreeMap::new();
            for pin in std::iter::once(island).chain(island.alternatives.iter()) {
                let pb = pin.shape.bbox();
                for (layer, on) in [(0u8, pin.front), (1u8, pin.back)] {
                    if !on {
                        continue;
                    }
                    let before = out.len();
                    for grow in [0.0, grid] {
                        let g = pb.grow(grow);
                        for i in (g.min.x / grid).ceil() as i32..=(g.max.x / grid).floor() as i32 {
                            for j in (g.min.y / grid).ceil() as i32..=(g.max.y / grid).floor() as i32 {
                                let s = State { i, j, layer };
                                let p = node(s, grid);
                                if (grow == 0.0 && !pin.shape.contains(p)) || !world.inside_board(p) {
                                    continue;
                                }
                                if world.copper_ok(&Shape::capsule(pin.center, p, plan.width / 2.0), plan.id, layer as usize, rules, plan.clearance) {
                                    out.entry(s).or_insert(pin.center);
                                }
                            }
                        }
                        if out.len() > before {
                            break;
                        }
                    }
                }
            }
            out
        };
        let pin_access: Vec<BTreeMap<State, V>> = plan.pins.iter().map(|p| access(&world, p)).collect();
        // Tree: states already on this net's copper, each with the pin
        // centre it stubs to (or none for a point on a track).
        let mut tree: BTreeMap<State, Option<V>> = BTreeMap::new();
        let mut joined = vec![false; plan.pins.len()];
        joined[0] = true;
        for (s, center) in &pin_access[0] {
            tree.insert(*s, Some(*center));
        }
        let mut edge_cache: HashMap<(State, u8), bool> = HashMap::new();
        let mut via_cache: HashMap<(i32, i32), bool> = HashMap::new();
        loop {
            let remaining: Vec<usize> = (0..plan.pins.len()).filter(|k| !joined[*k]).collect();
            if remaining.is_empty() {
                break;
            }
            let mut goal: HashMap<State, usize> = HashMap::new();
            for &k in &remaining {
                for s in pin_access[k].keys() {
                    goal.entry(*s).or_insert(k);
                }
            }
            let h = |s: State| -> f64 {
                let p = node(s, grid);
                remaining
                    .iter()
                    .map(|&k| {
                        let c = plan.pins[k].center;
                        let (dx, dy) = ((p.x - c.x).abs(), (p.y - c.y).abs());
                        let reach = plan.pins[k].shape.bbox();
                        let slack = (reach.max.x - reach.min.x).max(reach.max.y - reach.min.y) + grid;
                        (dx.max(dy) + (std::f64::consts::SQRT_2 - 1.0) * dx.min(dy) - slack).max(0.0)
                    })
                    .fold(f64::INFINITY, f64::min)
            };
            // (negated f, tie-break counter, state)
            let mut open: BinaryHeap<(std::cmp::Reverse<(u64, u64)>, State)> = BinaryHeap::new();
            let mut best: HashMap<State, (f64, Option<State>)> = HashMap::new();
            let mut counter = 0u64;
            let mut seeds: Vec<State> = tree.keys().copied().collect();
            seeds.sort();
            for s in seeds {
                best.insert(s, (0.0, None));
                open.push((std::cmp::Reverse((h(s) as u64, counter)), s));
                counter += 1;
            }
            let mut found: Option<State> = None;
            let mut expanded = 0usize;
            while let Some((_, s)) = open.pop() {
                let g = best[&s].0;
                if let Some(_k) = goal.get(&s) {
                    found = Some(s);
                    break;
                }
                expanded += 1;
                if expanded > rules.max_expansions {
                    break;
                }
                let here = node(s, grid);
                let mut relax = |t: State, cost: f64, best: &mut HashMap<State, (f64, Option<State>)>, open: &mut BinaryHeap<(std::cmp::Reverse<(u64, u64)>, State)>| {
                    let ng = g + cost;
                    if best.get(&t).map(|b| ng < b.0 - 1e-6).unwrap_or(true) {
                        best.insert(t, (ng, Some(s)));
                        open.push((std::cmp::Reverse(((ng + h(t)) as u64, counter)), t));
                        counter += 1;
                    }
                };
                for (d, (di, dj)) in DIRS.iter().enumerate() {
                    let t = State { i: s.i + di, j: s.j + dj, layer: s.layer };
                    if t.i < imin || t.i > imax || t.j < jmin || t.j > jmax {
                        continue;
                    }
                    let ok = *edge_cache.entry((s, d as u8)).or_insert_with(|| {
                        let there = node(t, grid);
                        world.inside_board(there) && world.copper_ok(&Shape::capsule(here, there, plan.width / 2.0), plan.id, s.layer as usize, rules, plan.clearance)
                    });
                    if ok {
                        let step = if *di != 0 && *dj != 0 { grid * std::f64::consts::SQRT_2 } else { grid };
                        // A small price on the bottom layer keeps short
                        // nets on top, where the parts are.
                        relax(t, step * if s.layer == 1 { 1.0 + rules.back_penalty } else { 1.0 }, &mut best, &mut open);
                    }
                }
                let ok = *via_cache.entry((s.i, s.j)).or_insert_with(|| world.via_ok(here, plan.id, rules, plan.clearance, plan.via_diameter, plan.via_drill));
                if ok {
                    relax(State { i: s.i, j: s.j, layer: 1 - s.layer }, via_cost, &mut best, &mut open);
                }
            }
            let Some(end) = found else {
                for &k in &remaining {
                    pass.failed.push(format!("{}: {}", plan.name, plan.pins[k].item));
                }
                break;
            };
            // Walk back to the tree.
            let mut chain = vec![end];
            let mut cur = end;
            while let Some(prev) = best[&cur].1 {
                chain.push(prev);
                cur = prev;
            }
            chain.reverse();
            let target = goal[&end];
            let mut points: Vec<(V, u8)> = Vec::new();
            if let Some(Some(center)) = tree.get(&chain[0]) {
                points.push((*center, chain[0].layer));
            }
            for s in &chain {
                points.push((node(*s, grid), s.layer));
            }
            points.push((pin_access[target][&end], end.layer));
            // Emit: a via where the layer changes, a segment elsewhere,
            // straight runs merged.
            let mut new_tracks: Vec<(V, V, u8)> = Vec::new();
            for w in points.windows(2) {
                let ((a, la), (b, lb)) = (w[0], w[1]);
                if la != lb {
                    let v = Via { at: a.pt(), diameter: plan.via_diameter as i64, drill: plan.via_drill as i64, layers: vec![F_CU.into(), B_CU.into()], net: plan.name.clone(), ..Default::default() };
                    world.add(Obstacle { shape: Shape::circle(a, plan.via_diameter / 2.0), bbox: Shape::circle(a, plan.via_diameter / 2.0).bbox(), net: plan.id, front: true, back: true, hole: None, smd_pad: false });
                    world.add(Obstacle { shape: Shape::circle(a, plan.via_drill / 2.0), bbox: Shape::circle(a, plan.via_drill / 2.0).bbox(), net: plan.id, front: true, back: true, hole: Some(true), smd_pad: false });
                    pass.vias.push(v);
                    continue;
                }
                if a == b {
                    continue;
                }
                match new_tracks.last_mut() {
                    Some((p, q, l)) if *l == la && *q == a && (q.sub(*p).cross(b.sub(a))).abs() < 1.0 && q.sub(*p).dot(b.sub(a)) > 0.0 => *q = b,
                    _ => new_tracks.push((a, b, la)),
                }
            }
            for (a, b, l) in new_tracks {
                let shape = Shape::capsule(a, b, plan.width / 2.0);
                world.add(Obstacle { bbox: shape.bbox(), shape, net: plan.id, front: l == 0, back: l == 1, hole: None, smd_pad: false });
                pass.tracks.push(Track { start: a.pt(), end: b.pt(), width: plan.width as i64, layer: if l == 0 { F_CU.into() } else { B_CU.into() }, net: plan.name.clone(), ..Default::default() });
            }
            for s in &chain {
                tree.entry(*s).or_insert(None);
            }
            joined[target] = true;
            for (s, center) in &pin_access[target] {
                tree.insert(*s, Some(*center));
            }
            // New copper of this net does not change what is legal for it.
        }
    }
    let _ = design;
    pass
}

impl Router for GridRouter {
    fn name(&self) -> &str {
        "grid"
    }

    fn route(&self, design: &Design, rules: &RouteRules) -> Result<RouteOutcome, String> {
        bg::validate_footprint_cutouts(design)?;
        if design.board.outline.len() < 3 {
            return Err("the board has no outline to route inside".into());
        }
        if rules.grid <= 0 {
            return Err("the routing grid must be positive".into());
        }
        let net_ids: BTreeMap<&str, usize> = design.nets.iter().enumerate().map(|(i, n)| (n.name.as_str(), i)).collect();
        let mut world = World {
            obstacles: Vec::new(),
            cells: HashMap::new(),
            edges: bg::edge_segments(design),
            outline: design.board.outline.iter().map(|p| p.v()).collect(),
            cutouts: bg::cutout_polygons(design).iter().map(|c| c.iter().map(|p| p.v()).collect()).collect(),
            cell: 1_000_000.0,
        };
        let items = bg::copper_items(design);
        for item in &items {
            let net = net_ids.get(item.net.as_str()).copied().unwrap_or(NO_NET - 1 - world.obstacles.len());
            world.add(Obstacle { bbox: item.shape.bbox(), shape: item.shape.clone(), net, front: item.front, back: item.back, hole: None, smd_pad: item.kind == CopperKind::SmdPad });
        }
        for h in bg::holes(design) {
            let net = net_ids.get(h.net.as_str()).copied().unwrap_or(NO_NET - 1 - world.obstacles.len());
            world.add(Obstacle { bbox: h.shape.bbox(), shape: h.shape.clone(), net, front: true, back: true, hole: Some(h.via), smd_pad: false });
        }
        // What is already connected stays; plan the rest.
        let connected = bg::connectivity(design, &items);
        let mut plans: Vec<NetPlan> = Vec::new();
        for net in &design.nets {
            let Some(groups) = connected.groups.get(&net.name) else { continue };
            if groups.len() < 2 {
                continue;
            }
            let class = design.net_class(&net.name);
            let mut pins = Vec::new();
            for group in groups {
                let mut landings = group.iter().map(|item| {
                    let copper = items.iter().find(|i| &i.item == item).expect("pad is copper");
                    Pin { item: item.clone(), center: copper.shape.center().pt().v(), shape: copper.shape.clone(), front: copper.front, back: copper.back, alternatives: Vec::new() }
                });
                let mut first = landings.next().expect("connected island has a pad");
                first.alternatives.extend(landings);
                pins.push(first);
            }
            let cs: Vec<V> = pins.iter().map(|p| p.center).collect();
            let bb = BBox::of(&cs);
            plans.push(NetPlan {
                name: net.name.clone(),
                id: net_ids[net.name.as_str()],
                span: (bb.max.x - bb.min.x) + (bb.max.y - bb.min.y) + pins.len() as f64 * 1e6,
                pins,
                width: class.track_width as f64,
                clearance: class.clearance.max(rules.min_clearance) as f64,
                via_diameter: class.via_diameter as f64,
                via_drill: class.via_drill as f64,
            });
        }
        // Each plan starts from the pin nearest the middle of its pins, so
        // a star net grows outwards.
        for plan in &mut plans {
            let c = BBox::of(&plan.pins.iter().map(|p| p.center).collect::<Vec<_>>()).center();
            let first = (0..plan.pins.len()).min_by(|a, b| plan.pins[*a].center.dist(c).total_cmp(&plan.pins[*b].center.dist(c))).unwrap_or(0);
            plan.pins.swap(0, first);
        }
        let mut order: Vec<usize> = (0..plans.len()).collect();
        order.sort_by(|a, b| plans[*a].span.total_cmp(&plans[*b].span).then(plans[*a].name.cmp(&plans[*b].name)));
        let total: usize = plans.iter().map(|p| p.pins.len() - 1).sum();
        let mut best: Option<Pass> = None;
        let mut passes = 0;
        for _ in 0..rules.max_passes.max(1) {
            passes += 1;
            let pass = route_pass(design, rules, &order, &plans, &world);
            let failed_nets: Vec<String> = pass.failed.iter().map(|f| f.split(": ").next().unwrap_or("").to_string()).collect();
            let better = best.as_ref().map(|b| pass.failed.len() < b.failed.len()).unwrap_or(true);
            let done = pass.failed.is_empty();
            if better {
                best = Some(pass);
            }
            if done {
                break;
            }
            // Failed nets go first next time, in their old relative order.
            let (mut first, mut rest): (Vec<usize>, Vec<usize>) = order.iter().partition(|i| failed_nets.contains(&plans[**i].name));
            first.append(&mut rest);
            if first == order {
                break;
            }
            order = first;
        }
        let pass = best.expect("at least one pass ran");
        let mut out = design.clone();
        out.board.tracks.extend(pass.tracks);
        out.board.vias.extend(pass.vias);
        out.normalize();
        let _: Pt = Pt::default();
        Ok(RouteOutcome { connections: total, routed: total - pass.failed.len(), failed: pass.failed, passes, tracks: out.board.tracks.len() - design.board.tracks.len(), vias: out.board.vias.len() - design.board.vias.len(), design: out })
    }
}
