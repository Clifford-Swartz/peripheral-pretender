// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Geometry kernel for checks, routing and fabrication read-back.
//!
//! One primitive carries every copper shape the model has today: a convex
//! polygon grown by a radius (`Shape`). A circle is a point with a radius, a
//! track segment or an oval pad is a two-point polygon with a radius, a
//! rectangle is four points with none, a rounded rectangle is the inner
//! rectangle with the corner radius. One distance function then serves pad
//! to pad, track to pad, via to edge and the rest, and the router and the
//! DRC cannot disagree because they call the same code.
//!
//! Inputs are integer nanometres; distances are `f64` nanometres. Board
//! coordinates stay below 2^31 nm (2 m), so every product here is exact to
//! well under a nanometre.

use crate::units::{Mdeg, Nm};
use serde::{Deserialize, Serialize};

/// A point in integer nanometres. Y grows downwards, as in KiCad.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(from = "(Nm, Nm)", into = "(Nm, Nm)")]
pub struct Pt {
    pub x: Nm,
    pub y: Nm,
}

impl From<(Nm, Nm)> for Pt {
    fn from(v: (Nm, Nm)) -> Pt {
        Pt { x: v.0, y: v.1 }
    }
}

impl From<Pt> for (Nm, Nm) {
    fn from(p: Pt) -> (Nm, Nm) {
        (p.x, p.y)
    }
}

impl Pt {
    pub const fn new(x: Nm, y: Nm) -> Pt {
        Pt { x, y }
    }
    pub fn v(self) -> V {
        V { x: self.x as f64, y: self.y as f64 }
    }
}

/// A point or vector in floating nanometres.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct V {
    pub x: f64,
    pub y: f64,
}

impl V {
    pub const fn new(x: f64, y: f64) -> V {
        V { x, y }
    }
    pub fn sub(self, o: V) -> V {
        V::new(self.x - o.x, self.y - o.y)
    }
    pub fn add(self, o: V) -> V {
        V::new(self.x + o.x, self.y + o.y)
    }
    pub fn scale(self, k: f64) -> V {
        V::new(self.x * k, self.y * k)
    }
    pub fn dot(self, o: V) -> f64 {
        self.x * o.x + self.y * o.y
    }
    pub fn cross(self, o: V) -> f64 {
        self.x * o.y - self.y * o.x
    }
    /// Square root of a sum of squares rather than `hypot`: IEEE fixes
    /// the result of each step, so a route or a check comes out the same
    /// on every platform, where C libraries differ in `hypot`'s last bit.
    pub fn len(self) -> f64 {
        (self.x * self.x + self.y * self.y).sqrt()
    }
    pub fn dist(self, o: V) -> f64 {
        self.sub(o).len()
    }
    /// Round to the nearest nanometre.
    pub fn pt(self) -> Pt {
        Pt::new(self.x.round() as Nm, self.y.round() as Nm)
    }
}

/// Rotate by a KiCad angle: positive is counter-clockwise as drawn, which
/// with Y pointing down is `x' = x cos a + y sin a`, `y' = -x sin a + y cos a`.
/// Multiples of 90 degrees are exact.
pub fn rotate(p: V, angle: Mdeg) -> V {
    let a = (angle as i64).rem_euclid(360_000);
    let (s, c) = match a {
        0 => (0.0, 1.0),
        90_000 => (1.0, 0.0),
        180_000 => (0.0, -1.0),
        270_000 => (-1.0, 0.0),
        _ => {
            let r = (a as f64 / 1000.0).to_radians();
            (r.sin(), r.cos())
        }
    };
    V::new(p.x * c + p.y * s, -p.x * s + p.y * c)
}

/// A footprint-local point to board coordinates.
pub fn place(local: V, at: Pt, angle: Mdeg) -> V {
    rotate(local, angle).add(at.v())
}

pub fn pt_seg_dist(p: V, a: V, b: V) -> f64 {
    let d = b.sub(a);
    let l2 = d.dot(d);
    let t = if l2 > 0.0 { (p.sub(a).dot(d) / l2).clamp(0.0, 1.0) } else { 0.0 };
    p.dist(a.add(d.scale(t)))
}

fn orient(a: V, b: V, c: V) -> f64 {
    b.sub(a).cross(c.sub(a))
}

fn on_segment(a: V, b: V, p: V) -> bool {
    p.x >= a.x.min(b.x) && p.x <= a.x.max(b.x) && p.y >= a.y.min(b.y) && p.y <= a.y.max(b.y)
}

pub fn segs_intersect(a: V, b: V, c: V, d: V) -> bool {
    let o1 = orient(a, b, c);
    let o2 = orient(a, b, d);
    let o3 = orient(c, d, a);
    let o4 = orient(c, d, b);
    if ((o1 > 0.0 && o2 < 0.0) || (o1 < 0.0 && o2 > 0.0)) && ((o3 > 0.0 && o4 < 0.0) || (o3 < 0.0 && o4 > 0.0)) {
        return true;
    }
    (o1 == 0.0 && on_segment(a, b, c))
        || (o2 == 0.0 && on_segment(a, b, d))
        || (o3 == 0.0 && on_segment(c, d, a))
        || (o4 == 0.0 && on_segment(c, d, b))
}

pub fn seg_seg_dist(a: V, b: V, c: V, d: V) -> f64 {
    if segs_intersect(a, b, c, d) {
        return 0.0;
    }
    pt_seg_dist(a, c, d).min(pt_seg_dist(b, c, d)).min(pt_seg_dist(c, a, b)).min(pt_seg_dist(d, a, b))
}

/// Even-odd test; points on the boundary count as inside.
pub fn point_in_polygon(p: V, poly: &[V]) -> bool {
    let n = poly.len();
    if n < 3 {
        return false;
    }
    let mut inside = false;
    let mut j = n - 1;
    for i in 0..n {
        let (a, b) = (poly[i], poly[j]);
        if pt_seg_dist(p, a, b) == 0.0 {
            return true;
        }
        if (a.y > p.y) != (b.y > p.y) {
            let x = a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y);
            if p.x < x {
                inside = !inside;
            }
        }
        j = i;
    }
    inside
}

/// Signed area (positive when counter-clockwise in a Y-up frame).
pub fn polygon_area(poly: &[V]) -> f64 {
    let n = poly.len();
    let mut s = 0.0;
    for i in 0..n {
        s += poly[i].cross(poly[(i + 1) % n]);
    }
    s / 2.0
}

/// Andrew's monotone chain. Collinear points are dropped.
pub fn convex_hull(points: &[V]) -> Vec<V> {
    let mut p: Vec<V> = points.to_vec();
    p.sort_by(|a, b| a.x.total_cmp(&b.x).then(a.y.total_cmp(&b.y)));
    p.dedup();
    if p.len() < 3 {
        return p;
    }
    let mut hull: Vec<V> = Vec::with_capacity(p.len() * 2);
    for pass in 0..2 {
        let start = hull.len();
        let iter: Box<dyn Iterator<Item = &V>> = if pass == 0 { Box::new(p.iter()) } else { Box::new(p.iter().rev()) };
        for &q in iter {
            while hull.len() >= start + 2 && orient(hull[hull.len() - 2], hull[hull.len() - 1], q) <= 0.0 {
                hull.pop();
            }
            hull.push(q);
        }
        hull.pop();
    }
    hull
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BBox {
    pub min: V,
    pub max: V,
}

impl BBox {
    pub fn of(points: &[V]) -> BBox {
        let mut b = BBox { min: V::new(f64::INFINITY, f64::INFINITY), max: V::new(f64::NEG_INFINITY, f64::NEG_INFINITY) };
        for p in points {
            b.min.x = b.min.x.min(p.x);
            b.min.y = b.min.y.min(p.y);
            b.max.x = b.max.x.max(p.x);
            b.max.y = b.max.y.max(p.y);
        }
        b
    }
    pub fn grow(self, r: f64) -> BBox {
        BBox { min: V::new(self.min.x - r, self.min.y - r), max: V::new(self.max.x + r, self.max.y + r) }
    }
    pub fn union(self, o: BBox) -> BBox {
        BBox { min: V::new(self.min.x.min(o.min.x), self.min.y.min(o.min.y)), max: V::new(self.max.x.max(o.max.x), self.max.y.max(o.max.y)) }
    }
    /// Lower bound of the distance between two boxes.
    pub fn gap(self, o: BBox) -> f64 {
        let dx = (self.min.x - o.max.x).max(o.min.x - self.max.x).max(0.0);
        let dy = (self.min.y - o.max.y).max(o.min.y - self.max.y).max(0.0);
        (dx * dx + dy * dy).sqrt()
    }
    pub fn center(self) -> V {
        V::new((self.min.x + self.max.x) / 2.0, (self.min.y + self.max.y) / 2.0)
    }
}

/// A convex polygon (`pts`, one or more vertices in order) grown by `r`.
#[derive(Clone, Debug, PartialEq)]
pub struct Shape {
    pub pts: Vec<V>,
    pub r: f64,
}

impl Shape {
    pub fn circle(c: V, r: f64) -> Shape {
        Shape { pts: vec![c], r }
    }
    /// A stroke from `a` to `b` of total width `2 r`, round ends.
    pub fn capsule(a: V, b: V, r: f64) -> Shape {
        if a == b {
            Shape::circle(a, r)
        } else {
            Shape { pts: vec![a, b], r }
        }
    }
    pub fn polygon(pts: Vec<V>) -> Shape {
        Shape { pts, r: 0.0 }
    }
    /// A `w` by `h` rectangle centred on `c`, turned by `angle`, its corners
    /// rounded by `corner` (0 for sharp).
    pub fn rect(c: V, w: f64, h: f64, angle: Mdeg, corner: f64) -> Shape {
        let corner = corner.min(w / 2.0).min(h / 2.0).max(0.0);
        let (hx, hy) = (w / 2.0 - corner, h / 2.0 - corner);
        let mut pts: Vec<V> = Vec::with_capacity(4);
        for (sx, sy) in [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)] {
            let p = rotate(V::new(sx * hx, sy * hy), angle).add(c);
            if !pts.contains(&p) {
                pts.push(p);
            }
        }
        Shape { pts, r: corner }
    }
    pub fn bbox(&self) -> BBox {
        BBox::of(&self.pts).grow(self.r)
    }
    pub fn center(&self) -> V {
        let n = self.pts.len() as f64;
        let s = self.pts.iter().fold(V::default(), |a, p| a.add(*p));
        s.scale(1.0 / n)
    }
    pub fn grown(&self, by: f64) -> Shape {
        Shape { pts: self.pts.clone(), r: self.r + by }
    }
    fn edges(&self) -> impl Iterator<Item = (V, V)> + '_ {
        let n = self.pts.len();
        let count = match n {
            1 => 1,
            2 => 1,
            _ => n,
        };
        (0..count).map(move |i| (self.pts[i], self.pts[(i + 1) % n]))
    }
    /// Distance between the polygon cores (0 when they touch or overlap).
    pub fn core_distance(&self, other: &Shape) -> f64 {
        if self.pts.len() >= 3 && point_in_polygon(other.pts[0], &self.pts) {
            return 0.0;
        }
        if other.pts.len() >= 3 && point_in_polygon(self.pts[0], &other.pts) {
            return 0.0;
        }
        let mut best = f64::INFINITY;
        for (a, b) in self.edges() {
            for (c, d) in other.edges() {
                let dist = seg_seg_dist(a, b, c, d);
                if dist < best {
                    best = dist;
                    if best == 0.0 {
                        return 0.0;
                    }
                }
            }
        }
        best
    }
    /// The free space between two shapes: negative when they overlap (down
    /// to minus the sum of the radii; a core overlap reports that floor).
    pub fn gap(&self, other: &Shape) -> f64 {
        self.core_distance(other) - self.r - other.r
    }
    pub fn contains(&self, p: V) -> bool {
        Shape::circle(p, 0.0).gap(self) <= 0.0
    }
    /// The point of this shape's core nearest to `p` (for report markers).
    pub fn nearest_core_point(&self, p: V) -> V {
        let mut best = (f64::INFINITY, self.pts[0]);
        for (a, b) in self.edges() {
            let d = b.sub(a);
            let l2 = d.dot(d);
            let t = if l2 > 0.0 { (p.sub(a).dot(d) / l2).clamp(0.0, 1.0) } else { 0.0 };
            let q = a.add(d.scale(t));
            let dist = p.dist(q);
            if dist < best.0 {
                best = (dist, q);
            }
        }
        best.1
    }
    /// Area, exact for this primitive: polygon + perimeter * r + pi r^2.
    pub fn area(&self) -> f64 {
        let core = if self.pts.len() >= 3 { polygon_area(&self.pts).abs() } else { 0.0 };
        let perimeter: f64 = match self.pts.len() {
            1 => 0.0,
            2 => 2.0 * self.pts[0].dist(self.pts[1]),
            _ => self.edges().map(|(a, b)| a.dist(b)).sum(),
        };
        core + perimeter * self.r + std::f64::consts::PI * self.r * self.r
    }
}

/// Separation of two convex polygons by the separating-axis test: positive
/// is a lower bound of the distance apart, negative is the penetration
/// depth. Used where "touching" must not count as "overlapping".
pub fn convex_separation(a: &[V], b: &[V]) -> f64 {
    fn axis_pass(p: &[V], q: &[V]) -> f64 {
        let n = p.len();
        let sign = if polygon_area(p) >= 0.0 { 1.0 } else { -1.0 };
        let mut best = f64::NEG_INFINITY;
        for i in 0..n {
            let e = p[(i + 1) % n].sub(p[i]);
            let len = e.len();
            if len == 0.0 {
                continue;
            }
            // Outward normal of a counter-clockwise polygon.
            let normal = V::new(e.y * sign / len, -e.x * sign / len);
            let reach = q.iter().map(|v| v.sub(p[i]).dot(normal)).fold(f64::INFINITY, f64::min);
            best = best.max(reach);
        }
        best
    }
    if a.len() < 3 || b.len() < 3 {
        return f64::INFINITY;
    }
    axis_pass(a, b).max(axis_pass(b, a))
}

/// Flatten the arc through `start`, `mid`, `end` to a polyline whose chords
/// stay within `tolerance` of the arc.
pub fn flatten_arc(start: V, mid: V, end: V, tolerance: f64) -> Vec<V> {
    let d = 2.0 * (start.x * (mid.y - end.y) + mid.x * (end.y - start.y) + end.x * (start.y - mid.y));
    if d.abs() < 1e-9 {
        return vec![start, end];
    }
    let s2 = start.dot(start);
    let m2 = mid.dot(mid);
    let e2 = end.dot(end);
    let c = V::new(
        (s2 * (mid.y - end.y) + m2 * (end.y - start.y) + e2 * (start.y - mid.y)) / d,
        (s2 * (end.x - mid.x) + m2 * (start.x - end.x) + e2 * (mid.x - start.x)) / d,
    );
    let r = c.dist(start);
    let a0 = (start.y - c.y).atan2(start.x - c.x);
    let am = (mid.y - c.y).atan2(mid.x - c.x);
    let a1 = (end.y - c.y).atan2(end.x - c.x);
    let tau = std::f64::consts::TAU;
    let ccw_sweep = (a1 - a0).rem_euclid(tau);
    let mid_ccw = (am - a0).rem_euclid(tau);
    let sweep = if mid_ccw <= ccw_sweep { ccw_sweep } else { ccw_sweep - tau };
    let step = if r > tolerance { 2.0 * (1.0 - tolerance / r).acos() } else { tau / 8.0 };
    let n = ((sweep.abs() / step).ceil() as usize).clamp(2, 720);
    let mut out = Vec::with_capacity(n + 1);
    out.push(start);
    for i in 1..n {
        let a = a0 + sweep * i as f64 / n as f64;
        out.push(V::new(c.x + r * a.cos(), c.y + r * a.sin()));
    }
    out.push(end);
    out
}

/// A circle outline as a closed polyline.
pub fn flatten_circle(c: V, r: f64, tolerance: f64) -> Vec<V> {
    let step = if r > tolerance { 2.0 * (1.0 - tolerance / r).acos() } else { std::f64::consts::TAU / 8.0 };
    let n = ((std::f64::consts::TAU / step).ceil() as usize).clamp(8, 720);
    (0..=n).map(|i| {
        let a = std::f64::consts::TAU * (i % n) as f64 / n as f64;
        V::new(c.x + r * a.cos(), c.y + r * a.sin())
    }).collect()
}

/// A non-degenerate polygon with no self intersection or repeated vertex.
pub fn simple_polygon(pts: &[Pt]) -> bool {
    let n = pts.len();
    if n < 3 || pts.iter().collect::<std::collections::BTreeSet<_>>().len() != n { return false; }
    fn turn(a: Pt, b: Pt, c: Pt) -> i128 {
        (b.x as i128 - a.x as i128) * (c.y as i128 - a.y as i128)
            - (b.y as i128 - a.y as i128) * (c.x as i128 - a.x as i128)
    }
    fn between(a: Pt, b: Pt, p: Pt) -> bool {
        p.x >= a.x.min(b.x) && p.x <= a.x.max(b.x) && p.y >= a.y.min(b.y) && p.y <= a.y.max(b.y)
    }
    let area: i128 = (0..n).map(|i| pts[i].x as i128 * pts[(i + 1) % n].y as i128 - pts[(i + 1) % n].x as i128 * pts[i].y as i128).sum();
    if area == 0 { return false; }
    for i in 0..n {
        for j in i + 1..n {
            if j == i + 1 || (i == 0 && j == n - 1) { continue; }
            let (a, b, c, d) = (pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n]);
            let (ac, ad, ca, cb) = (turn(a, b, c), turn(a, b, d), turn(c, d, a), turn(c, d, b));
            if (ac.signum() != ad.signum() && ca.signum() != cb.signum() && ac != 0 && ad != 0 && ca != 0 && cb != 0)
                || (ac == 0 && between(a, b, c)) || (ad == 0 && between(a, b, d))
                || (ca == 0 && between(c, d, a)) || (cb == 0 && between(c, d, b)) { return false; }
        }
    }
    true
}

/// Join edge segments into closed loops. `None` if any segment is left
/// over or a loop does not close.
pub fn chain_loops(segments: &[(Pt, Pt)]) -> Option<Vec<Vec<Pt>>> {
    let mut degree = std::collections::BTreeMap::new();
    for (a, b) in segments {
        if a == b { return None; }
        *degree.entry(*a).or_insert(0usize) += 1;
        *degree.entry(*b).or_insert(0usize) += 1;
    }
    if degree.values().any(|n| *n != 2) { return None; }
    let mut used = vec![false; segments.len()];
    let mut loops = Vec::new();
    for first in 0..segments.len() {
        if used[first] {
            continue;
        }
        used[first] = true;
        let origin = segments[first].0;
        let mut ring = vec![origin];
        let mut here = segments[first].1;
        while here != origin {
            ring.push(here);
            let next = (0..segments.len()).find(|&i| !used[i] && (segments[i].0 == here || segments[i].1 == here))?;
            used[next] = true;
            here = if segments[next].0 == here { segments[next].1 } else { segments[next].0 };
        }
        if !simple_polygon(&ring) {
            return None;
        }
        loops.push(ring);
    }
    Some(loops)
}


#[cfg(test)]
mod tests {
    use super::*;

    struct Rng(u64);
    impl Rng {
        fn next(&mut self) -> u64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            self.0
        }
        fn range(&mut self, lo: f64, hi: f64) -> f64 {
            lo + (self.next() % 1_000_000) as f64 / 1_000_000.0 * (hi - lo)
        }
        fn shape(&mut self) -> Shape {
            let c = V::new(self.range(-5e6, 5e6).round(), self.range(-5e6, 5e6).round());
            match self.next() % 4 {
                0 => Shape::circle(c, self.range(1e4, 1e6)),
                1 => Shape::capsule(c, c.add(V::new(self.range(-3e6, 3e6).round(), self.range(-3e6, 3e6).round())), self.range(1e4, 5e5)),
                2 => Shape::rect(c, self.range(2e5, 3e6), self.range(2e5, 3e6), (self.next() % 360_000) as Mdeg, 0.0),
                _ => Shape::rect(c, self.range(6e5, 3e6), self.range(6e5, 3e6), ((self.next() % 4) * 90_000) as Mdeg, self.range(1e4, 2.5e5)),
            }
        }
    }

    /// Brute force, independent of `gap`: the boundary of a shape found by
    /// bisection along rays from its centre, with "inside" decided by point
    /// to edge distances only.
    fn inside(s: &Shape, p: V) -> bool {
        if s.pts.len() >= 3 && point_in_polygon(p, &s.pts) {
            return true;
        }
        let n = s.pts.len();
        (0..n).any(|i| pt_seg_dist(p, s.pts[i], s.pts[(i + 1) % n]) <= s.r)
    }

    fn boundary(s: &Shape, n: usize) -> Vec<V> {
        let c = s.center();
        let reach = s.bbox().max.sub(s.bbox().min).len() + 1.0;
        (0..n)
            .map(|k| {
                let a = std::f64::consts::TAU * k as f64 / n as f64;
                let dir = V::new(a.cos(), a.sin());
                let (mut lo, mut hi) = (0.0, reach);
                for _ in 0..60 {
                    let mid = (lo + hi) / 2.0;
                    if inside(s, c.add(dir.scale(mid))) {
                        lo = mid;
                    } else {
                        hi = mid;
                    }
                }
                c.add(dir.scale(lo))
            })
            .collect()
    }

    #[test]
    fn rotation_follows_kicad() {
        // A pad at local (1, 0) on a footprint turned 90 degrees sits above
        // the origin on screen: (0, -1) with Y down.
        let p = rotate(V::new(1.0, 0.0), 90_000);
        assert_eq!((p.x, p.y), (0.0, -1.0));
        let q = rotate(V::new(3.0, 4.0), 45_000);
        assert!((q.len() - 5.0).abs() < 1e-12);
    }

    #[test]
    fn gap_is_symmetric_and_matches_known_cases() {
        let a = Shape::circle(V::new(0.0, 0.0), 100.0);
        let b = Shape::rect(V::new(1000.0, 0.0), 400.0, 400.0, 0, 0.0);
        assert_eq!(a.gap(&b), 700.0);
        assert_eq!(b.gap(&a), 700.0);
        let track = Shape::capsule(V::new(-500.0, 500.0), V::new(2000.0, 500.0), 50.0);
        assert_eq!(track.gap(&b), 250.0);
        let inside = Shape::circle(V::new(1000.0, 0.0), 10.0);
        assert!(inside.gap(&b) < 0.0);
        let crossing = Shape::capsule(V::new(1000.0, -900.0), V::new(1000.0, 900.0), 10.0);
        assert!(crossing.gap(&b) < 0.0);
    }

    #[test]
    fn gap_agrees_with_boundary_sampling() {
        let mut rng = Rng(0x1234_5678_9ABC_DEF1);
        let mut checked = 0;
        for _ in 0..400 {
            let (a, b) = (rng.shape(), rng.shape());
            let g = a.gap(&b);
            assert!((g - b.gap(&a)).abs() < 1e-6, "symmetry");
            if g <= 0.0 {
                continue;
            }
            // Sampling can only overestimate the true distance, by at most
            // the sample spacing along each boundary.
            let (pa, pb) = (boundary(&a, 1440), boundary(&b, 1440));
            let mut best = f64::INFINITY;
            for p in &pa {
                for q in &pb {
                    best = best.min(p.dist(*q));
                }
            }
            let slack = 2.0 * (a.bbox().max.sub(a.bbox().min).len() + b.bbox().max.sub(b.bbox().min).len()) * std::f64::consts::PI / 720.0 * 4.0;
            assert!(best >= g - 1.0, "sampled {best} below computed {g}");
            assert!(best <= g + slack, "sampled {best} far above computed {g} (slack {slack})");
            // Growing either shape by d shrinks the gap by exactly d.
            assert!((a.grown(1234.0).gap(&b) - (g - 1234.0)).abs() < 1e-6);
            checked += 1;
        }
        assert!(checked > 100);
    }

    #[test]
    fn hull_separation_and_containment() {
        let square = vec![V::new(0.0, 0.0), V::new(10.0, 0.0), V::new(10.0, 10.0), V::new(0.0, 10.0)];
        let mut cloud = square.clone();
        cloud.push(V::new(5.0, 5.0));
        cloud.push(V::new(5.0, 0.0));
        assert_eq!(convex_hull(&cloud).len(), 4);
        let touching: Vec<V> = square.iter().map(|p| p.add(V::new(10.0, 0.0))).collect();
        assert!(convex_separation(&square, &touching).abs() < 1e-9);
        let overlapping: Vec<V> = square.iter().map(|p| p.add(V::new(8.0, 3.0))).collect();
        assert!((convex_separation(&square, &overlapping) + 2.0).abs() < 1e-9);
        let apart: Vec<V> = square.iter().map(|p| p.add(V::new(13.0, 0.0))).collect();
        assert!((convex_separation(&square, &apart) - 3.0).abs() < 1e-9);
        assert!(point_in_polygon(V::new(5.0, 5.0), &square));
        assert!(point_in_polygon(V::new(10.0, 5.0), &square));
        assert!(!point_in_polygon(V::new(10.1, 5.0), &square));
    }

    #[test]
    fn contours_join_shuffled_lines_and_reject_ambiguous_geometry() {
        let (a, b, c, d) = (Pt::new(0, 0), Pt::new(10, 0), Pt::new(10, 10), Pt::new(0, 10));
        assert_eq!(chain_loops(&[(c, b), (a, d), (a, b), (d, c)]).unwrap().len(), 1);
        assert!(chain_loops(&[(a, b), (b, c), (c, d)]).is_none());
        assert!(chain_loops(&[(a, b), (b, c), (c, d), (d, a), (a, c)]).is_none());
        assert!(chain_loops(&[(a, c), (c, b), (b, d), (d, a)]).is_none());
        assert!(chain_loops(&[(a, a)]).is_none());
        assert!(chain_loops(&[(a, b), (b, a)]).is_none());
        let far = |p: Pt| Pt::new(p.x + 100, p.y);
        assert_eq!(chain_loops(&[(a, b), (b, c), (c, d), (d, a), (far(a), far(b)), (far(b), far(c)), (far(c), far(d)), (far(d), far(a))]).unwrap().len(), 2);
    }

    #[test]
    fn arcs_flatten_within_tolerance() {
        let pts = flatten_arc(V::new(1000.0, 0.0), V::new(0.0, 1000.0), V::new(-1000.0, 0.0), 1.0);
        assert!(pts.len() > 8);
        for w in pts.windows(2) {
            let mid = w[0].add(w[1]).scale(0.5);
            assert!((1000.0 - mid.len()) <= 1.0 + 1e-9 && mid.len() <= 1000.0 + 1e-9);
        }
        assert!((Shape::circle(V::default(), 10.0).area() - std::f64::consts::PI * 100.0).abs() < 1e-9);
        assert_eq!(Shape::rect(V::default(), 4.0, 2.0, 0, 0.0).area(), 8.0);
    }
}
