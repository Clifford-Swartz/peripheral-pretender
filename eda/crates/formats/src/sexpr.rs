// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! S-expressions as KiCad writes them: a tree of atoms and lists that keeps
//! every token's text and whether it was quoted, so a subtree this crate
//! does not understand goes back out exactly as it came in. Our own layer
//! rather than kiutils-rs: see docs/design/eda-core.md for the evaluation.

use std::fmt::Write as _;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Sx {
    Atom { text: String, quoted: bool },
    List(Vec<Sx>),
}

pub fn sym(text: &str) -> Sx {
    Sx::Atom { text: text.to_string(), quoted: false }
}

pub fn q(text: &str) -> Sx {
    Sx::Atom { text: text.to_string(), quoted: true }
}

/// `(head item item ...)`.
pub fn list(head: &str, items: Vec<Sx>) -> Sx {
    let mut v = Vec::with_capacity(items.len() + 1);
    v.push(sym(head));
    v.extend(items);
    Sx::List(v)
}

impl Sx {
    /// Parse one expression; anything but white space after it is an error.
    pub fn parse(text: &str) -> Result<Sx, String> {
        let bytes = text.as_bytes();
        let mut pos = 0usize;
        let mut stack: Vec<Vec<Sx>> = Vec::new();
        let mut root: Option<Sx> = None;
        while pos < bytes.len() {
            let b = bytes[pos];
            if b.is_ascii_whitespace() {
                pos += 1;
                continue;
            }
            if root.is_some() {
                return Err(format!("text after the closing parenthesis at byte {pos}"));
            }
            match b {
                b'(' => {
                    stack.push(Vec::new());
                    pos += 1;
                }
                b')' => {
                    let done = stack.pop().ok_or_else(|| format!("unbalanced ')' at byte {pos}"))?;
                    let node = Sx::List(done);
                    match stack.last_mut() {
                        Some(parent) => parent.push(node),
                        None => root = Some(node),
                    }
                    pos += 1;
                }
                b'"' => {
                    let mut out: Vec<u8> = Vec::new();
                    pos += 1;
                    loop {
                        let c = *bytes.get(pos).ok_or("unterminated string")?;
                        pos += 1;
                        match c {
                            b'"' => break,
                            b'\\' => {
                                let e = *bytes.get(pos).ok_or("unterminated escape")?;
                                pos += 1;
                                match e {
                                    b'n' => out.push(b'\n'),
                                    b'r' => out.push(b'\r'),
                                    b't' => out.push(b'\t'),
                                    other => out.push(other),
                                }
                            }
                            other => out.push(other),
                        }
                    }
                    let text = String::from_utf8(out).map_err(|_| "string is not UTF-8".to_string())?;
                    let node = Sx::Atom { text, quoted: true };
                    match stack.last_mut() {
                        Some(parent) => parent.push(node),
                        None => return Err("a string outside any list".into()),
                    }
                }
                _ => {
                    let start = pos;
                    while pos < bytes.len() && !bytes[pos].is_ascii_whitespace() && bytes[pos] != b'(' && bytes[pos] != b')' && bytes[pos] != b'"' {
                        pos += 1;
                    }
                    let node = Sx::Atom { text: text[start..pos].to_string(), quoted: false };
                    match stack.last_mut() {
                        Some(parent) => parent.push(node),
                        None => return Err("an atom outside any list".into()),
                    }
                }
            }
        }
        if !stack.is_empty() {
            return Err("missing ')' at the end".into());
        }
        root.ok_or_else(|| "no expression found".to_string())
    }

    pub fn as_list(&self) -> Option<&[Sx]> {
        match self {
            Sx::List(v) => Some(v),
            _ => None,
        }
    }

    pub fn as_atom(&self) -> Option<&str> {
        match self {
            Sx::Atom { text, .. } => Some(text),
            _ => None,
        }
    }

    /// The first atom of a list: its name.
    pub fn head(&self) -> Option<&str> {
        self.as_list().and_then(|v| v.first()).and_then(|a| a.as_atom())
    }

    /// The items after the head.
    pub fn items(&self) -> &[Sx] {
        match self {
            Sx::List(v) if !v.is_empty() => &v[1..],
            _ => &[],
        }
    }

    /// The `index`-th item after the head, if it is an atom.
    pub fn atom(&self, index: usize) -> Option<&str> {
        self.items().get(index).and_then(|a| a.as_atom())
    }

    pub fn child(&self, name: &str) -> Option<&Sx> {
        self.items().iter().find(|c| c.head() == Some(name))
    }

    pub fn children<'a>(&'a self, name: &'a str) -> impl Iterator<Item = &'a Sx> + 'a {
        self.items().iter().filter(move |c| c.head() == Some(name))
    }

    fn write_atom(out: &mut String, text: &str, quoted: bool) {
        if !quoted {
            out.push_str(text);
            return;
        }
        out.push('"');
        for c in text.chars() {
            match c {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                other => out.push(other),
            }
        }
        out.push('"');
    }

    fn write_compact(&self, out: &mut String) {
        match self {
            Sx::Atom { text, quoted } => Sx::write_atom(out, text, *quoted),
            Sx::List(items) => {
                out.push('(');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push(' ');
                    }
                    item.write_compact(out);
                }
                out.push(')');
            }
        }
    }

    /// One line, single spaces: the form `unknown` items are stored in.
    pub fn to_compact(&self) -> String {
        let mut out = String::new();
        self.write_compact(&mut out);
        out
    }

    fn is_flat(&self) -> bool {
        match self {
            Sx::Atom { .. } => true,
            Sx::List(items) => items.iter().all(|i| matches!(i, Sx::Atom { .. })),
        }
    }

    fn write_pretty(&self, out: &mut String, depth: usize) {
        let Sx::List(items) = self else {
            let (text, quoted) = match self {
                Sx::Atom { text, quoted } => (text.as_str(), *quoted),
                _ => unreachable!(),
            };
            Sx::write_atom(out, text, quoted);
            return;
        };
        if self.is_flat() {
            self.write_compact(out);
            return;
        }
        out.push('(');
        let mut first_list = items.len();
        for (i, item) in items.iter().enumerate() {
            if matches!(item, Sx::List(_)) {
                first_list = i;
                break;
            }
            if i > 0 {
                out.push(' ');
            }
            item.write_pretty(out, depth);
        }
        // A point list packs its points on lines, as KiCad does.
        let packs = self.head() == Some("pts") && items[first_list..].iter().all(|i| i.head() == Some("xy") && i.is_flat());
        if packs {
            let indent = "\t".repeat(depth + 1);
            let mut line = String::new();
            for item in &items[first_list..] {
                let text = item.to_compact();
                if !line.is_empty() && indent.len() * 4 + line.len() + 1 + text.len() > 99 {
                    let _ = write!(out, "\n{indent}{line}");
                    line.clear();
                }
                if !line.is_empty() {
                    line.push(' ');
                }
                line.push_str(&text);
            }
            if !line.is_empty() {
                let _ = write!(out, "\n{indent}{line}");
            }
        } else {
            for item in &items[first_list..] {
                out.push('\n');
                for _ in 0..=depth {
                    out.push('\t');
                }
                item.write_pretty(out, depth + 1);
            }
        }
        out.push('\n');
        for _ in 0..depth {
            out.push('\t');
        }
        out.push(')');
    }

    /// KiCad's layout: tabs, one list per line, flat lists on one line.
    pub fn to_pretty(&self) -> String {
        let mut out = String::new();
        self.write_pretty(&mut out, 0);
        out.push('\n');
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_and_keeps_every_token() {
        let text = "(footprint \"R_0805\" (layer \"F.Cu\") (descr \"a \\\"quoted\\\" word\\nline two \\\\ slash\") (at 1.50 -2 90) (pts (xy 0 0) (xy 1 1)))";
        let sx = Sx::parse(text).unwrap();
        assert_eq!(sx.head(), Some("footprint"));
        assert_eq!(sx.atom(0), Some("R_0805"));
        assert_eq!(sx.child("descr").unwrap().atom(0), Some("a \"quoted\" word\nline two \\ slash"));
        // The number keeps its spelling: 1.50 stays 1.50.
        assert_eq!(sx.child("at").unwrap().atom(0), Some("1.50"));
        assert_eq!(sx.to_compact(), text);
        assert_eq!(Sx::parse(&sx.to_pretty()).unwrap(), sx);
        assert_eq!(Sx::parse(&sx.to_compact()).unwrap(), sx);
    }

    #[test]
    fn pretty_layout_matches_kicad() {
        let sx = list("segment", vec![list("start", vec![sym("1"), sym("2")]), list("net", vec![q("GND")])]);
        assert_eq!(sx.to_pretty(), "(segment\n\t(start 1 2)\n\t(net \"GND\")\n)\n");
        let pts = list("polygon", vec![list("pts", (0..12).map(|i| list("xy", vec![sym(&format!("{i}.123456")), sym("100.654321")])).collect())]);
        let text = pts.to_pretty();
        assert!(text.lines().all(|l| l.replace('\t', "    ").len() <= 99), "{text}");
        assert!(text.lines().nth(2).unwrap().starts_with("\t\t(xy 0.123456 100.654321) (xy 1.123456"));
    }

    #[test]
    fn errors_are_reported() {
        assert!(Sx::parse("(a (b)").is_err());
        assert!(Sx::parse("(a))").is_err());
        assert!(Sx::parse("(a \"open)").is_err());
        assert!(Sx::parse("").is_err());
        assert!(Sx::parse("(a) (b)").is_err());
    }
}
