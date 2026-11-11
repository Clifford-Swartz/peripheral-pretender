// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//! Electrical rule check on the netlist: the basics.
//!
//! | rule id | finds | severity |
//! |---|---|---|
//! | `pin-unconnected` | a pin on no net: a supply pin (error), an input (warning: it floats), anything else (info) | by pin type |
//! | `no-connect-connected` | a pin flagged no-connect, or of type no-connect, that is wired | error |
//! | `power-not-driven` | a net with supply inputs and nothing that supplies it | error |
//! | `output-conflict` | two outputs, or an output and a supply output, on one net | error |
//! | `single-pin-net` | a net with one pin | info |
//!
//! "Supplies" means a `power_out` pin on the net, or a path to one through
//! two-pin parts that pass a supply rail: ferrite beads, inductors, fuses,
//! jumpers. A board fed through a connector marks that connector's supply
//! pins `power_out`, the way a KiCad schematic uses a power flag.

use crate::drc::{Severity, Violation};
use pp_eda_core::board_geom::ItemRef;
use pp_eda_core::geom::Pt;
use pp_eda_core::model::{Design, PinType};
use std::collections::{BTreeMap, BTreeSet};

const PASS_THROUGH: [&str; 4] = ["ferrite_bead", "inductor", "fuse", "jumper"];

fn finding(rule: &str, severity: Severity, message: String, items: Vec<ItemRef>) -> Violation {
    Violation { rule: rule.into(), severity, message, items, at: Pt::default(), actual: None, required: None }
}

pub fn erc(design: &Design) -> Vec<Violation> {
    let mut out = Vec::new();
    let pin_nets = design.pin_nets();
    let pin_ref = |reference: &str, number: &str| ItemRef::Pin { reference: reference.to_string(), number: number.to_string() };

    // net -> [(reference, number, type)]
    let mut members: BTreeMap<&str, Vec<(&str, &str, PinType)>> = BTreeMap::new();
    for net in &design.nets {
        members.entry(net.name.as_str()).or_default();
    }
    for c in &design.components {
        for p in &c.pins {
            let wired = pin_nets.get(&(c.reference.clone(), p.number.clone()));
            let label = if p.name.is_empty() { format!("{}.{}", c.reference, p.number) } else { format!("{}.{} ({})", c.reference, p.number, p.name) };
            match wired {
                Some(net) => {
                    if p.no_connect || p.etype == PinType::NoConnect {
                        out.push(finding("no-connect-connected", Severity::Error, format!("pin {label} is marked no-connect but is on net {net}"), vec![pin_ref(&c.reference, &p.number), ItemRef::Net { name: net.clone() }]));
                    }
                    if let Some(list) = members.get_mut(net.as_str()) {
                        list.push((c.reference.as_str(), p.number.as_str(), p.etype));
                    }
                }
                None => {
                    if p.no_connect || p.etype == PinType::NoConnect {
                        continue;
                    }
                    let (severity, why) = match p.etype {
                        PinType::PowerIn => (Severity::Error, "a supply pin with no supply"),
                        PinType::Input => (Severity::Warning, "an input that floats"),
                        _ => (Severity::Info, "not connected"),
                    };
                    out.push(finding("pin-unconnected", severity, format!("pin {label}: {why}"), vec![pin_ref(&c.reference, &p.number)]));
                }
            }
        }
    }

    // Supply reachability: start from nets with a power_out pin and cross
    // pass-through parts.
    let mut powered: BTreeSet<&str> = members.iter().filter(|(_, pins)| pins.iter().any(|p| p.2 == PinType::PowerOut)).map(|(n, _)| *n).collect();
    let bridges: Vec<Vec<&str>> = design
        .components
        .iter()
        .filter(|c| PASS_THROUGH.contains(&c.kind.as_str()) && c.pins.len() == 2)
        .map(|c| c.pins.iter().filter_map(|p| pin_nets.get(&(c.reference.clone(), p.number.clone())).map(|s| s.as_str())).collect())
        .collect();
    loop {
        let before = powered.len();
        for b in &bridges {
            if b.iter().any(|n| powered.contains(n)) {
                powered.extend(b.iter().copied());
            }
        }
        if powered.len() == before {
            break;
        }
    }

    for (net, pins) in &members {
        let refs = |filter: &dyn Fn(PinType) -> bool| -> Vec<ItemRef> { pins.iter().filter(|p| filter(p.2)).map(|p| pin_ref(p.0, p.1)).collect() };
        let net_ref = ItemRef::Net { name: net.to_string() };
        if pins.iter().any(|p| p.2 == PinType::PowerIn) && !powered.contains(net) {
            let mut items = vec![net_ref.clone()];
            items.extend(refs(&|t| t == PinType::PowerIn));
            out.push(finding("power-not-driven", Severity::Error, format!("net {net} feeds supply pins but nothing supplies it (no power_out pin, directly or through a bead, inductor, fuse or jumper)"), items));
        }
        let drivers = refs(&|t| matches!(t, PinType::Output | PinType::PowerOut));
        if drivers.len() >= 2 {
            let names: Vec<String> = drivers.iter().map(|d| d.to_string()).collect();
            let mut items = vec![net_ref.clone()];
            items.extend(drivers);
            out.push(finding("output-conflict", Severity::Error, format!("net {net} has {} drivers: {}", names.len(), names.join(", ")), items));
        }
        if pins.len() == 1 {
            out.push(finding("single-pin-net", Severity::Info, format!("net {net} has one pin, {}.{}", pins[0].0, pins[0].1), vec![net_ref, pin_ref(pins[0].0, pins[0].1)]));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use pp_eda_core::model::*;

    fn part(reference: &str, kind: &str, pins: &[(&str, PinType)]) -> Component {
        Component { reference: reference.into(), kind: kind.into(), pins: pins.iter().map(|(n, t)| Pin { number: n.to_string(), etype: *t, ..Default::default() }).collect(), ..Default::default() }
    }

    fn net(name: &str, nodes: &[(&str, &str)]) -> Net {
        Net { name: name.into(), class: String::new(), nodes: nodes.iter().map(|(r, p)| Node { reference: r.to_string(), pin: p.to_string() }).collect() }
    }

    fn rules(v: &[Violation], severity: Severity) -> Vec<String> {
        v.iter().filter(|x| x.severity == severity).map(|x| x.rule.clone()).collect()
    }

    #[test]
    fn a_powered_mcu_with_a_bead_is_clean() {
        let mut d = Design::new("erc");
        d.components.push(part("J1", "connector", &[("1", PinType::PowerOut), ("2", PinType::PowerOut)]));
        d.components.push(part("U1", "mcu", &[("1", PinType::PowerIn), ("2", PinType::PowerIn), ("3", PinType::PowerIn), ("4", PinType::PowerOut), ("5", PinType::Bidirectional)]));
        d.components.push(part("FB1", "ferrite_bead", &[("1", PinType::Passive), ("2", PinType::Passive)]));
        d.components.push(part("C1", "capacitor", &[("1", PinType::Passive), ("2", PinType::Passive)]));
        d.nets.push(net("VDD", &[("J1", "1"), ("U1", "1"), ("FB1", "1")]));
        d.nets.push(net("VDDANA", &[("FB1", "2"), ("U1", "2")]));
        d.nets.push(net("GND", &[("J1", "2"), ("U1", "3"), ("C1", "2")]));
        d.nets.push(net("VDDCORE", &[("U1", "4"), ("C1", "1")]));
        let v = erc(&d);
        assert!(rules(&v, Severity::Error).is_empty(), "{v:#?}");
        assert_eq!(rules(&v, Severity::Info), ["pin-unconnected"], "the free GPIO is listed, no more");

        // Take the bead out: VDDANA has a supply pin and no supply.
        d.components[2].kind = "resistor".into();
        assert_eq!(rules(&erc(&d), Severity::Error), ["power-not-driven"]);
        // Unwire a supply pin.
        d.components[2].kind = "ferrite_bead".into();
        d.nets[1].nodes.pop();
        let v = erc(&d);
        assert_eq!(rules(&v, Severity::Error), ["pin-unconnected"]);
        assert!(v.iter().any(|x| x.rule == "single-pin-net"));
    }

    #[test]
    fn outputs_fighting_and_no_connects() {
        let mut d = Design::new("erc");
        d.components.push(part("U1", "ic", &[("1", PinType::Output), ("2", PinType::Input), ("3", PinType::NoConnect)]));
        d.components.push(part("U2", "ic", &[("1", PinType::Output), ("2", PinType::Input), ("3", PinType::Bidirectional)]));
        d.components[1].pins[2].no_connect = true;
        d.nets.push(net("A", &[("U1", "1"), ("U2", "1")]));
        let v = erc(&d);
        assert_eq!(rules(&v, Severity::Error), ["output-conflict"]);
        assert_eq!(rules(&v, Severity::Warning), ["pin-unconnected", "pin-unconnected"], "two floating inputs");
        d.nets[0] = net("A", &[("U1", "1"), ("U2", "2")]);
        d.nets.push(net("B", &[("U1", "3"), ("U2", "3"), ("U1", "2")]));
        let v = erc(&d);
        assert_eq!(rules(&v, Severity::Error), ["no-connect-connected", "no-connect-connected"]);
    }
}
