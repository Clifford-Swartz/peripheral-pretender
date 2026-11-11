// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Gerber reader and rasteriser: enough of the format to read back what
//! this crate writes and what KiCad plots, so that a board's Gerbers can be
//! compared with the model they were made from (and ours with KiCad's).
//!
//! Read: FS/MO, standard apertures C, R, O, P (no holes), aperture macros
//! with primitives 1, 4, 5, 20, 21 and arithmetic, LPD/LPC, G01, G02/G03
//! arcs in G75 mode, regions, D01/D02/D03, file attributes. Anything else
//! is an error, not a silent skip: a file this reader cannot read fully is
//! not one it can vouch for.

use pp_eda_core::geom::{flatten_arc, point_in_polygon, pt_seg_dist, rotate, BBox, Shape, V};
use std::collections::BTreeMap;

#[derive(Clone, Debug)]
pub enum Kind {
    Flash,
    Draw,
    Region,
}

/// One image object: shapes in nanometres (file frame), added or cleared.
#[derive(Clone, Debug)]
pub struct Object {
    pub kind: Kind,
    pub dark: bool,
    /// The flash point, or the start of a draw.
    pub at: V,
    /// The end of a draw.
    pub to: V,
    /// Filled primitives. A polygon here may be concave (a region).
    pub shapes: Vec<Shape>,
}

#[derive(Clone, Debug, Default)]
pub struct Image {
    /// File attributes: `.FileFunction` -> [`Copper`, `L1`, `Top`, ...].
    pub attributes: BTreeMap<String, Vec<String>>,
    pub objects: Vec<Object>,
}

#[derive(Clone, Debug)]
enum Template {
    Circle(f64),
    Rect(f64, f64),
    Obround(f64, f64),
    Polygon(f64, usize, f64),
    Macro(String, Vec<f64>),
}

fn split_commands(text: &str) -> Result<Vec<(bool, String)>, String> {
    // (is extended, body without the trailing '*'); an extended command
    // block may hold several '*'-terminated parts and is kept whole.
    let mut out = Vec::new();
    let mut rest = text;
    loop {
        rest = rest.trim_start();
        if rest.is_empty() {
            break;
        }
        if let Some(body) = rest.strip_prefix('%') {
            let end = body.find('%').ok_or("an extended command is not closed")?;
            out.push((true, body[..end].replace(['\r', '\n'], "")));
            rest = &body[end + 1..];
        } else {
            let end = rest.find('*').ok_or("a command does not end with '*'")?;
            out.push((false, rest[..end].replace(['\r', '\n'], "")));
            rest = &rest[end + 1..];
        }
    }
    Ok(out)
}

/// Evaluate a macro expression: numbers, `$n`, `+ - x /`, parentheses.
fn eval(expr: &str, vars: &BTreeMap<usize, f64>) -> Result<f64, String> {
    struct P<'a> {
        s: &'a [u8],
        i: usize,
        vars: &'a BTreeMap<usize, f64>,
    }
    impl P<'_> {
        fn peek(&self) -> Option<u8> {
            self.s.get(self.i).copied()
        }
        fn sum(&mut self) -> Result<f64, String> {
            let mut v = self.product()?;
            while let Some(c) = self.peek() {
                match c {
                    b'+' => {
                        self.i += 1;
                        v += self.product()?;
                    }
                    b'-' => {
                        self.i += 1;
                        v -= self.product()?;
                    }
                    _ => break,
                }
            }
            Ok(v)
        }
        fn product(&mut self) -> Result<f64, String> {
            let mut v = self.unary()?;
            while let Some(c) = self.peek() {
                match c {
                    b'x' | b'X' => {
                        self.i += 1;
                        v *= self.unary()?;
                    }
                    b'/' => {
                        self.i += 1;
                        v /= self.unary()?;
                    }
                    _ => break,
                }
            }
            Ok(v)
        }
        fn unary(&mut self) -> Result<f64, String> {
            match self.peek() {
                Some(b'-') => {
                    self.i += 1;
                    Ok(-self.unary()?)
                }
                Some(b'+') => {
                    self.i += 1;
                    self.unary()
                }
                Some(b'(') => {
                    self.i += 1;
                    let v = self.sum()?;
                    if self.peek() != Some(b')') {
                        return Err("missing ')' in a macro expression".into());
                    }
                    self.i += 1;
                    Ok(v)
                }
                Some(b'$') => {
                    self.i += 1;
                    let start = self.i;
                    while self.peek().map(|c| c.is_ascii_digit()).unwrap_or(false) {
                        self.i += 1;
                    }
                    let n: usize = std::str::from_utf8(&self.s[start..self.i]).unwrap().parse().map_err(|_| "bad macro variable")?;
                    Ok(*self.vars.get(&n).unwrap_or(&0.0))
                }
                _ => {
                    let start = self.i;
                    while self.peek().map(|c| c.is_ascii_digit() || c == b'.').unwrap_or(false) {
                        self.i += 1;
                    }
                    std::str::from_utf8(&self.s[start..self.i]).unwrap().parse().map_err(|_| format!("bad number in macro expression at {start}"))
                }
            }
        }
    }
    let clean: Vec<u8> = expr.bytes().filter(|b| !b.is_ascii_whitespace()).collect();
    let mut p = P { s: &clean, i: 0, vars };
    let v = p.sum()?;
    if p.i != clean.len() {
        return Err(format!("could not read macro expression '{expr}'"));
    }
    Ok(v)
}

/// Rotate about the origin, counter-clockwise in the file's Y-up frame.
fn turn(p: V, degrees: f64) -> V {
    if degrees == 0.0 {
        return p;
    }
    let r = degrees.to_radians();
    V::new(p.x * r.cos() - p.y * r.sin(), p.x * r.sin() + p.y * r.cos())
}

/// The shapes of one macro flash at the origin, in file units.
fn macro_shapes(body: &[String], params: &[f64]) -> Result<Vec<Shape>, String> {
    let mut vars: BTreeMap<usize, f64> = params.iter().enumerate().map(|(i, v)| (i + 1, *v)).collect();
    let mut out = Vec::new();
    for line in body {
        let line = line.trim();
        if line.is_empty() || line.starts_with("0 ") || line == "0" {
            continue;
        }
        if let Some(rest) = line.strip_prefix('$') {
            if let Some((name, expr)) = rest.split_once('=') {
                let n: usize = name.trim().parse().map_err(|_| "bad macro assignment")?;
                let v = eval(expr, &vars)?;
                vars.insert(n, v);
                continue;
            }
        }
        let v: Vec<f64> = line.split(',').map(|e| eval(e, &vars)).collect::<Result<_, _>>()?;
        let code = v[0] as i64;
        if v.len() < 2 || v[1] != 1.0 && code != 0 {
            return Err(format!("macro primitive '{line}' clears (exposure off): not read"));
        }
        match code {
            1 => {
                if v.len() < 5 {
                    return Err(format!("short circle primitive '{line}'"));
                }
                let c = turn(V::new(v[3], v[4]), v.get(5).copied().unwrap_or(0.0));
                out.push(Shape::circle(c, v[2] / 2.0));
            }
            4 => {
                let count = v[2] as usize;
                if v.len() < 3 + 2 * (count + 1) + 1 {
                    return Err(format!("short outline primitive '{line}'"));
                }
                let rot = v[3 + 2 * (count + 1)];
                let pts: Vec<V> = (0..count).map(|i| turn(V::new(v[3 + 2 * i], v[4 + 2 * i]), rot)).collect();
                out.push(Shape::polygon(pts));
            }
            5 => {
                if v.len() < 7 {
                    return Err(format!("short polygon primitive '{line}'"));
                }
                let (count, c, d, rot) = (v[2] as usize, V::new(v[3], v[4]), v[5], v[6]);
                let pts: Vec<V> = (0..count).map(|i| turn(V::new(c.x + d / 2.0 * (std::f64::consts::TAU * i as f64 / count as f64).cos(), c.y + d / 2.0 * (std::f64::consts::TAU * i as f64 / count as f64).sin()), rot)).collect();
                out.push(Shape::polygon(pts));
            }
            20 => {
                if v.len() < 8 {
                    return Err(format!("short line primitive '{line}'"));
                }
                let (w, a, b, rot) = (v[2], V::new(v[3], v[4]), V::new(v[5], v[6]), v[7]);
                let d = b.sub(a);
                let len = d.len();
                if len == 0.0 {
                    continue;
                }
                let nrm = V::new(-d.y / len * w / 2.0, d.x / len * w / 2.0);
                let pts = [a.add(nrm), b.add(nrm), b.sub(nrm), a.sub(nrm)].iter().map(|p| turn(*p, rot)).collect();
                out.push(Shape::polygon(pts));
            }
            21 => {
                if v.len() < 7 {
                    return Err(format!("short rectangle primitive '{line}'"));
                }
                let (w, h, c, rot) = (v[2], v[3], V::new(v[4], v[5]), v[6]);
                let pts = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)].iter().map(|(sx, sy)| turn(V::new(c.x + sx * w / 2.0, c.y + sy * h / 2.0), rot)).collect();
                out.push(Shape::polygon(pts));
            }
            other => return Err(format!("macro primitive {other} is not read")),
        }
    }
    Ok(out)
}

fn template_shapes(t: &Template, macros: &BTreeMap<String, Vec<String>>) -> Result<Vec<Shape>, String> {
    let o = V::new(0.0, 0.0);
    Ok(match t {
        Template::Circle(d) => vec![Shape::circle(o, d / 2.0)],
        Template::Rect(w, h) => vec![Shape::rect(o, *w, *h, 0, 0.0)],
        Template::Obround(w, h) => {
            let r = w.min(*h) / 2.0;
            if w >= h {
                vec![Shape::capsule(V::new(-(w / 2.0 - r), 0.0), V::new(w / 2.0 - r, 0.0), r)]
            } else {
                vec![Shape::capsule(V::new(0.0, -(h / 2.0 - r)), V::new(0.0, h / 2.0 - r), r)]
            }
        }
        Template::Polygon(d, count, rot) => {
            let pts = (0..*count).map(|i| turn(V::new(d / 2.0 * (std::f64::consts::TAU * i as f64 / *count as f64).cos(), d / 2.0 * (std::f64::consts::TAU * i as f64 / *count as f64).sin()), *rot)).collect();
            vec![Shape::polygon(pts)]
        }
        Template::Macro(name, params) => macro_shapes(macros.get(name).ok_or_else(|| format!("aperture macro {name} is not defined"))?, params)?,
    })
}

/// Parse a Gerber file. Coordinates and sizes come out in nanometres.
pub fn parse(text: &str) -> Result<Image, String> {
    let mut image = Image::default();
    let mut scale = 1e6; // file unit -> nm
    let mut decimals = (6u32, 6u32);
    let mut have_fs = false;
    let mut macros: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut apertures: BTreeMap<u32, Template> = BTreeMap::new();
    let mut cache: BTreeMap<u32, Vec<Shape>> = BTreeMap::new();
    let mut current: Option<u32> = None;
    let mut pos = V::new(0.0, 0.0);
    let mut dark = true;
    let mut interpolation = 1;
    let mut region: Option<Vec<Vec<V>>> = None;

    for (extended, body) in split_commands(text)? {
        if extended {
            let parts: Vec<&str> = body.split('*').filter(|p| !p.is_empty()).collect();
            let Some(first) = parts.first() else { continue };
            if let Some(rest) = first.strip_prefix("FS") {
                if !rest.starts_with("LA") {
                    return Err(format!("coordinate format {rest}: only leading-zero omission with absolute coordinates is read"));
                }
                // X<integer digits><decimal digits>Y<integer digits><decimal digits>
                let digit = |axis: char| -> Result<u32, String> {
                    let at = rest.find(axis).ok_or_else(|| format!("FS without {axis}"))?;
                    rest.as_bytes().get(at + 2).filter(|b| b.is_ascii_digit()).map(|b| (b - b'0') as u32).ok_or_else(|| "FS digits".to_string())
                };
                decimals = (digit('X')?, digit('Y')?);
                have_fs = true;
            } else if let Some(rest) = first.strip_prefix("MO") {
                scale = match rest {
                    "MM" => 1e6,
                    "IN" => 25.4e6,
                    other => return Err(format!("unit {other}")),
                };
            } else if let Some(rest) = first.strip_prefix("LP") {
                dark = match rest {
                    "D" => true,
                    "C" => false,
                    other => return Err(format!("polarity {other}")),
                };
            } else if let Some(name) = first.strip_prefix("AM") {
                macros.insert(name.to_string(), parts[1..].iter().map(|s| s.to_string()).collect());
            } else if let Some(rest) = first.strip_prefix("ADD") {
                let split = rest.find(|c: char| !c.is_ascii_digit()).ok_or("AD without a template")?;
                let code: u32 = rest[..split].parse().map_err(|_| "bad D code")?;
                let (name, params) = match rest[split..].split_once(',') {
                    Some((n, p)) => (n, p),
                    None => (&rest[split..], ""),
                };
                let values: Vec<f64> = if params.is_empty() { Vec::new() } else { params.split('X').map(|v| v.parse::<f64>().map_err(|_| format!("aperture parameter '{v}'"))).collect::<Result<_, _>>()? };
                let need = |count: usize| -> Result<(), String> {
                    if values.len() < count {
                        return Err(format!("aperture D{code} has too few parameters"));
                    }
                    if values.len() > count {
                        return Err(format!("aperture D{code} has a hole: not read"));
                    }
                    Ok(())
                };
                let template = match name {
                    "C" => {
                        need(1)?;
                        Template::Circle(values[0])
                    }
                    "R" => {
                        need(2)?;
                        Template::Rect(values[0], values[1])
                    }
                    "O" => {
                        need(2)?;
                        Template::Obround(values[0], values[1])
                    }
                    "P" => {
                        if values.len() < 2 || values.len() > 3 {
                            return Err(format!("polygon aperture D{code}: holes are not read"));
                        }
                        Template::Polygon(values[0], values[1] as usize, values.get(2).copied().unwrap_or(0.0))
                    }
                    other => Template::Macro(other.to_string(), values),
                };
                apertures.insert(code, template);
                cache.remove(&code);
            } else if let Some(rest) = first.strip_prefix("TF") {
                let mut fields = rest.split(',');
                if let Some(name) = fields.next() {
                    image.attributes.insert(name.to_string(), fields.map(str::to_string).collect());
                }
            } else if first.starts_with("TA") || first.starts_with("TO") || first.starts_with("TD") {
                // Aperture and object attributes do not change the image.
            } else if first.starts_with("IP") || first.starts_with("OF") || first.starts_with("IN") || first.starts_with("LN") {
                // Deprecated, image-neutral when at their defaults.
                if *first != "IPPOS" && !first.starts_with("IN") && !first.starts_with("LN") && *first != "OFA0B0" {
                    return Err(format!("deprecated command %{first}% changes the image: not read"));
                }
            } else {
                return Err(format!("extended command %{first}% is not read"));
            }
            continue;
        }
        let cmd = body.trim();
        if cmd.is_empty() {
            continue;
        }
        if cmd.starts_with("G04") {
            continue;
        }
        if cmd == "M02" || cmd == "M00" {
            break;
        }
        // Split a block into its letter words: G01X100Y200D01 and the like.
        let mut words: Vec<(u8, &str)> = Vec::new();
        let bytes = cmd.as_bytes();
        let mut i = 0;
        while i < bytes.len() {
            let letter = bytes[i];
            if !letter.is_ascii_alphabetic() {
                return Err(format!("cannot read block '{cmd}'"));
            }
            let start = i + 1;
            i = start;
            while i < bytes.len() && !bytes[i].is_ascii_alphabetic() {
                i += 1;
            }
            words.push((letter, &cmd[start..i]));
        }
        let coord = |text: &str, which: usize| -> Result<f64, String> {
            if !have_fs {
                return Err("a coordinate before the format statement".into());
            }
            let v: i64 = text.parse().map_err(|_| format!("coordinate '{text}'"))?;
            let d = if which == 0 { decimals.0 } else { decimals.1 };
            Ok(v as f64 / 10f64.powi(d as i32) * scale)
        };
        let mut target = pos;
        let mut offset = V::new(0.0, 0.0);
        let mut op: Option<u32> = None;
        for (letter, value) in &words {
            match letter {
                b'G' => match value.parse::<u32>().map_err(|_| format!("G code '{value}'"))? {
                    1 => interpolation = 1,
                    2 => interpolation = 2,
                    3 => interpolation = 3,
                    36 => region = Some(Vec::new()),
                    37 => {
                        for contour in region.take().unwrap_or_default() {
                            if contour.len() >= 3 {
                                image.objects.push(Object { kind: Kind::Region, dark, at: contour[0], to: contour[0], shapes: vec![Shape::polygon(contour)] });
                            }
                        }
                    }
                    75 | 54 | 55 | 70 | 71 | 90 => {}
                    74 => return Err("single-quadrant arcs (G74) are not read".into()),
                    other => return Err(format!("G{other} is not read")),
                },
                b'X' => target.x = coord(value, 0)?,
                b'Y' => target.y = coord(value, 1)?,
                b'I' => offset.x = coord(value, 0)?,
                b'J' => offset.y = coord(value, 1)?,
                b'D' => {
                    let code: u32 = value.parse().map_err(|_| format!("D code '{value}'"))?;
                    if code >= 10 {
                        if !apertures.contains_key(&code) {
                            return Err(format!("aperture D{code} is used before it is defined"));
                        }
                        current = Some(code);
                    } else {
                        op = Some(code);
                    }
                }
                b'M' => {}
                other => return Err(format!("word {} in block '{cmd}' is not read", *other as char)),
            }
        }
        let Some(op) = op else { continue };
        // The path from `pos` to `target` under the current interpolation.
        let path = |from: V, to: V| -> Vec<V> {
            if interpolation == 1 {
                return vec![from, to];
            }
            let c = from.add(offset);
            let r = c.dist(from);
            let a0 = (from.y - c.y).atan2(from.x - c.x);
            let mut a1 = (to.y - c.y).atan2(to.x - c.x);
            let tau = std::f64::consts::TAU;
            if interpolation == 3 {
                if a1 <= a0 {
                    a1 += tau;
                }
            } else if a1 >= a0 {
                a1 -= tau;
            }
            let am = (a0 + a1) / 2.0;
            let mid = V::new(c.x + r * am.cos(), c.y + r * am.sin());
            if from == to {
                // A full circle: two half arcs.
                let half = V::new(c.x - (from.x - c.x), c.y - (from.y - c.y));
                let q1 = V::new(c.x + r * (a0 + if interpolation == 3 { tau / 4.0 } else { -tau / 4.0 }).cos(), c.y + r * (a0 + if interpolation == 3 { tau / 4.0 } else { -tau / 4.0 }).sin());
                let q3 = V::new(2.0 * c.x - q1.x, 2.0 * c.y - q1.y);
                let mut p = flatten_arc(from, q1, half, 500.0);
                p.extend(flatten_arc(half, q3, to, 500.0).into_iter().skip(1));
                return p;
            }
            flatten_arc(from, mid, to, 500.0)
        };
        match op {
            2 => {
                if let Some(r) = region.as_mut() {
                    r.push(vec![target]);
                }
                pos = target;
            }
            1 => {
                let pts = path(pos, target);
                if let Some(r) = region.as_mut() {
                    match r.last_mut() {
                        Some(contour) => contour.extend(pts.into_iter().skip(1)),
                        None => r.push(pts),
                    }
                } else {
                    let code = current.ok_or("a draw with no aperture selected")?;
                    let width = match &apertures[&code] {
                        Template::Circle(d) => d * scale,
                        _ => return Err(format!("a draw with non-circular aperture D{code} is not read")),
                    };
                    for w in pts.windows(2) {
                        image.objects.push(Object { kind: Kind::Draw, dark, at: w[0], to: w[1], shapes: vec![Shape::capsule(w[0], w[1], width / 2.0)] });
                    }
                }
                pos = target;
            }
            3 => {
                let code = current.ok_or("a flash with no aperture selected")?;
                if !cache.contains_key(&code) {
                    let shapes = template_shapes(&apertures[&code], &macros)?;
                    cache.insert(code, shapes);
                }
                let shapes = cache[&code].iter().map(|s| Shape { pts: s.pts.iter().map(|p| V::new(p.x * scale + target.x, p.y * scale + target.y)).collect(), r: s.r * scale }).collect();
                image.objects.push(Object { kind: Kind::Flash, dark, at: target, to: target, shapes });
                pos = target;
            }
            other => return Err(format!("operation D{other:02} is not read")),
        }
    }
    let _ = rotate;
    Ok(image)
}

/// A bitmap of a layer: `true` where the image is dark.
pub struct Raster {
    pub width: usize,
    pub height: usize,
    pub pixel: f64,
    pub origin: V,
    pub bits: Vec<bool>,
}

/// Pixel pitch for comparisons: just under 20 um, and sample points that
/// start off-grid, so that no pad edge at a round coordinate ever passes
/// through a sample point and leaves the answer to rounding.
pub const PIXEL: f64 = 19_997.0;
const PHASE: f64 = 0.37;

impl Raster {
    pub fn new(bounds: BBox, pixel: f64) -> Raster {
        let origin = V::new(bounds.min.x - pixel, bounds.min.y - pixel);
        let width = ((bounds.max.x - bounds.min.x) / pixel).ceil() as usize + 3;
        let height = ((bounds.max.y - bounds.min.y) / pixel).ceil() as usize + 3;
        Raster { width, height, pixel, origin, bits: vec![false; width * height] }
    }

    /// Paint or clear one shape. A polygon may be concave.
    pub fn paint(&mut self, shape: &Shape, dark: bool) {
        let b = shape.bbox();
        let px = |v: f64, o: f64| ((v - o) / self.pixel - PHASE).floor() as i64;
        let x0 = px(b.min.x, self.origin.x).max(0);
        let x1 = (px(b.max.x, self.origin.x) + 1).min(self.width as i64 - 1);
        let y0 = px(b.min.y, self.origin.y).max(0);
        let y1 = (px(b.max.y, self.origin.y) + 1).min(self.height as i64 - 1);
        let n = shape.pts.len();
        for y in y0..=y1 {
            for x in x0..=x1 {
                let p = V::new(self.origin.x + (x as f64 + PHASE) * self.pixel, self.origin.y + (y as f64 + PHASE) * self.pixel);
                let inside = (n >= 3 && point_in_polygon(p, &shape.pts))
                    || (shape.r > 0.0 && (0..if n == 1 { 1 } else if n == 2 { 1 } else { n }).any(|i| pt_seg_dist(p, shape.pts[i], shape.pts[(i + 1) % n]) <= shape.r));
                if inside {
                    self.bits[y as usize * self.width + x as usize] = dark;
                }
            }
        }
    }

    pub fn dark(&self) -> usize {
        self.bits.iter().filter(|b| **b).count()
    }

    pub fn differing(&self, other: &Raster) -> usize {
        self.bits.iter().zip(&other.bits).filter(|(a, b)| a != b).count()
    }
}

pub fn raster_of_image(image: &Image, bounds: BBox, pixel: f64) -> Raster {
    let mut r = Raster::new(bounds, pixel);
    for o in &image.objects {
        for s in &o.shapes {
            r.paint(s, o.dark);
        }
    }
    r
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn macro_arithmetic() {
        let vars: BTreeMap<usize, f64> = [(1, 0.25), (2, 3.0)].into();
        assert_eq!(eval("$1+$1", &vars).unwrap(), 0.5);
        assert_eq!(eval("$2x($1+0.75)-1/4", &vars).unwrap(), 2.75);
        assert_eq!(eval("-$2", &vars).unwrap(), -3.0);
        assert!(eval("$1+", &vars).is_err());
    }

    #[test]
    fn reads_standard_gerber_constructs() {
        let text = "%TF.FileFunction,Copper,L1,Top*%\n%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\nG01*\nG75*\n%AMRot*21,1,$1,$2,0,0,$3*%\n%ADD10C,0.2*%\n%ADD11R,1X0.5*%\n%ADD12Rot,1X0.5X90*%\n%ADD13O,2X1*%\nD10*\nX0Y0D02*\nX1000000Y0D01*\nG03X1000000Y2000000I0J1000000D01*\nD11*\nX5000000Y5000000D03*\nD12*\nX8000000Y5000000D03*\nD13*\nX0Y8000000D03*\nG36*\nX0Y0D02*\nX1000000Y0D01*\nX0Y1000000D01*\nX0Y0D01*\nG37*\n%LPC*%\nD10*\nX5000000Y5000000D03*\nM02*\n";
        let image = parse(text).unwrap();
        assert_eq!(image.attributes[".FileFunction"], ["Copper", "L1", "Top"]);
        let flashes: Vec<&Object> = image.objects.iter().filter(|o| matches!(o.kind, Kind::Flash)).collect();
        assert_eq!(flashes.len(), 4);
        let b = flashes[0].shapes[0].bbox();
        assert_eq!((b.max.x - b.min.x, b.max.y - b.min.y), (1_000_000.0, 500_000.0));
        let b = flashes[1].shapes[0].bbox();
        assert!((b.max.x - b.min.x - 500_000.0).abs() < 1e-3 && (b.max.y - b.min.y - 1_000_000.0).abs() < 1e-3, "rotated by the macro");
        assert_eq!(flashes[2].shapes[0].r, 500_000.0);
        assert!(!flashes[3].dark);
        let draws = image.objects.iter().filter(|o| matches!(o.kind, Kind::Draw)).count();
        assert!(draws > 10, "one line and a flattened half circle: {draws}");
        // The arc is a counter-clockwise half circle of radius 1 about (1, 1): it bulges to x = 2.
        let far = image.objects.iter().filter(|o| matches!(o.kind, Kind::Draw)).map(|o| o.to.x).fold(f64::MIN, f64::max);
        assert!((far - 2_000_000.0).abs() < 600.0, "{far}");
        assert_eq!(image.objects.iter().filter(|o| matches!(o.kind, Kind::Region)).count(), 1);
        for bad in ["%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.2X0.1*%\nM02*\n", "%FSTAX46Y46*%\nM02*\n", "%FSLAX46Y46*%\n%MOMM*%\nD11*\nM02*\n", "%FSLAX46Y46*%\n%SRX2Y2I1J1*%\nM02*\n"] {
            assert!(parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn raster_area_matches_geometry() {
        let bounds = BBox { min: V::new(0.0, 0.0), max: V::new(5_000_000.0, 5_000_000.0) };
        let mut r = Raster::new(bounds, PIXEL);
        let disc = Shape::circle(V::new(2_500_000.0, 2_500_000.0), 1_000_000.0);
        r.paint(&disc, true);
        let area = r.dark() as f64 * PIXEL * PIXEL;
        assert!((area / disc.area() - 1.0).abs() < 0.002, "{area} vs {}", disc.area());
        let rect = Shape::rect(V::new(2_500_000.0, 2_500_000.0), 1_000_000.0, 500_000.0, 30_000, 100_000.0);
        let mut a = Raster::new(bounds, PIXEL);
        a.paint(&rect, true);
        assert!((a.dark() as f64 * PIXEL * PIXEL / rect.area() - 1.0).abs() < 0.01);
        r.paint(&disc, false);
        assert_eq!(r.dark(), 0);
    }
}
