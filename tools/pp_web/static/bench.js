// Peripheral Pretender parts bench. Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Parts on the workspace (workspace.js): an SVG layer over the boards, in
// bench millimetres. Parts sit on or beside the boards, drawn to scale,
// and jumper wires run from their legs into the holes of the boards'
// headers (board.json "pin_headers", sent as "bench_holes" with where each
// is on the bench), to pad tags or to rail tags. A pad or hole end names
// its board: "pin:b2/PA05", "hole:b2/J801.6". The
// server solves the circuit (bench.py) and sends "benchstate"; this draws
// it: LED glow, motor spin, servo horn, meter readings, wire voltages. A
// bench with a capacitor or an inductor runs in ngspice, in lockstep with
// the twin ("solver" in benchstate); the bar says so.
//
// Editing: parts come from the palette (click, or drag one where it
// goes). Drag a part onto a header and drop it: each leg near a hole
// plugs into it (drawn as a bent lead, like a real part pushed into a
// header); drag it away to unplug, right-click a leg to pull just that
// one out, R to turn it. Or click a leg, then a header hole (or another
// leg or tag) to run a jumper wire. Select a part or wire and press
// Delete, or right-click it. While it runs: hold a button, drag a
// pot's knob, double-click a switch.
"use strict";

const Bench = (() => {
  const SVGNS = "http://www.w3.org/2000/svg";
  let lib = {}, pins = [], holes = {}, data = { parts: [], wires: [], anchors: {} };
  let solved = { parts: {}, pads: {}, nets: {}, warnings: [] };
  let svg, layerHoles, layerWires, layerParts, rubber;
  let wiring = null, selected = null, drag = null, held = false;
  let sharedNet = null, sharedKey = "";  // the project's selected net
  let twinList = [];                     // the boards: key, board, at
  const U = 0.2;                         // mm per drawing unit
  const spin = {};                       // motor id -> angle
  let routeStamp = "", wireRouter = null;

  // Terminal offsets and the drawing of each part type, at (0, 0), in
  // drawing units (U mm each: see unit())
  const SHAPES = {
    resistor: { terms: { a: [-40, 0], b: [40, 0] }, draw: (p) =>
      `<path class="lead" d="M-40 0H-24M24 0H40"/>
       <rect class="body" x="-24" y="-8" width="48" height="16" rx="4"/>
       <path class="band" d="M-16 -8V8M-9 -8V8M-2 -8V8M14 -8V8"/>
       <text y="-13">${fmtOhms(p.ohms)}</text>` },
    led: { terms: { a: [-32, 0], k: [32, 0] }, draw: (p) =>
      `<circle class="glow" r="22" fill="${LED_COLORS[p.color] || "#f33"}"/>
       <path class="lead" d="M-32 0H-10M10 0H32"/>
       <path class="body" fill="${LED_COLORS[p.color] || "#f33"}" d="M-10 -10V10L10 0Z"/>
       <path class="lead" d="M10 -10V10"/>
       <text y="-16">${p.color} LED</text>` },
    diode: { terms: { a: [-32, 0], k: [32, 0] }, draw: () =>
      `<path class="lead" d="M-32 0H-10M10 0H32"/>
       <path class="body" d="M-10 -10V10L10 0Z"/><path class="lead" d="M10 -10V10"/>
       <text y="-16">diode</text>` },
    rgb_led: { terms: { r: [-36, -16], g: [-36, 0], b: [-36, 16], k: [36, 0] },
      draw: () =>
      `<circle class="glow" r="26" fill="#fff"/>
       <path class="lead" d="M-36 -16H-16M-36 0H-16M-36 16H-16M16 0H36"/>
       <circle class="body rgb" r="16"/>
       <text y="-30">RGB LED</text>` },
    button: { terms: { a: [-32, 0], b: [32, 0] }, draw: () =>
      `<path class="lead" d="M-32 0H-16M16 0H32"/>
       <rect class="body cap" x="-16" y="-14" width="32" height="28" rx="6"/>
       <circle class="knob" r="8"/>
       <text y="-19">button (hold)</text>` },
    switch: { terms: { a: [-32, 0], b: [32, 0] }, draw: (p) =>
      `<path class="lead" d="M-32 0H-14M14 0H32"/>
       <circle class="dot" cx="-14" r="3"/><circle class="dot" cx="14" r="3"/>
       <path class="lever ${p.on ? "on" : ""}" d="${p.on ? "M-14 0L14 0" : "M-14 0L10 -14"}"/>
       <rect class="hit" x="-18" y="-18" width="36" height="24"/>
       <text y="-21">switch: ${p.on ? "on" : "off"}</text>` },
    pot: { terms: { a: [-40, 0], b: [40, 0], w: [0, 34] }, draw: (p) =>
      `<path class="lead" d="M-40 0H-24M24 0H40M0 34V14"/>
       <rect class="body" x="-24" y="-8" width="48" height="16" rx="4"/>
       <rect class="track" x="-22" y="-3" width="44" height="6" rx="3"/>
       <circle class="knob pot-knob" cx="${-20 + 40 * p.position}" r="7"/>
       <text y="-13">${fmtOhms(p.ohms)} pot</text>` },
    motor: { terms: { a: [-38, 0], b: [38, 0] }, draw: () =>
      `<path class="lead" d="M-38 0H-22M22 0H38"/>
       <circle class="body" r="22"/>
       <g class="rotor"><path d="M0 -17V17M-17 0H17" class="blade"/><circle r="4" class="hub"/></g>
       <text y="-27">motor</text>` },
    nmos: { terms: { g: [-36, 0], d: [16, -32], s: [16, 32] }, draw: () =>
      `<rect class="hitbox" x="-30" y="-26" width="50" height="52"/>
       <path class="lead" d="M-36 0H-8M-8 -12V12M-2 -14V14M-2 -9H16V-32M-2 9H16V32M-2 0H16"/>
       <path class="lead" d="M4 -4L-2 0L4 4"/>
       <text x="22" y="4" text-anchor="start">N-FET</text>` },
    servo: { terms: { sig: [-44, -12], vcc: [-44, 0], gnd: [-44, 12] }, draw: () =>
      `<path class="lead" d="M-44 -12H-26M-44 0H-26M-44 12H-26"/>
       <rect class="body" x="-26" y="-18" width="52" height="36" rx="4"/>
       <g class="horn"><path d="M0 0V-30" class="arm"/><circle r="6" class="hub"/></g>
       <text y="32">servo</text>` },
    capacitor: { terms: { a: [-32, 0], b: [32, 0] }, draw: (p) =>
      `<path class="lead" d="M-32 0H-5M5 0H32"/>
       <path class="plate" d="M-5 -14V14M5 -14V14"/>
       <rect class="hit" x="-10" y="-16" width="20" height="32"/>
       <text y="-19">${fmtUnit(p.farads, "F")}</text>` },
    inductor: { terms: { a: [-40, 0], b: [40, 0] }, draw: (p) =>
      `<path class="lead" d="M-40 0H-24M24 0H40"/>
       <path class="coil" d="M-24 0a6 6 0 0 1 12 0a6 6 0 0 1 12 0a6 6 0 0 1 12 0a6 6 0 0 1 12 0"/>
       <rect class="hit" x="-26" y="-10" width="52" height="14"/>
       <text y="-13">${fmtUnit(p.henries, "H")}</text>` },
    ferrite_bead: { terms: { a: [-40, 0], b: [40, 0] }, draw: () =>
      `<path class="lead" d="M-40 0H-22M22 0H40"/>
       <rect class="body bead" x="-22" y="-9" width="44" height="18" rx="9"/>
       <text y="-14">ferrite bead</text>` },
    voltmeter: { terms: { p: [-24, 22], n: [24, 22] }, draw: () =>
      `<path class="lead" d="M-24 22V12M24 22V12"/>
       <rect class="body meter" x="-32" y="-14" width="64" height="26" rx="4"/>
       <text class="reading" y="4">-- V</text>
       <text class="pm" x="-24" y="34">+</text><text class="pm" x="24" y="34">−</text>` },
  };
  const TAG_TERM = [34, 0];

  // A Click board on the bench: its mikroBUS header (two rows of eight,
  // 22.86 mm apart, AN and PWM at the top) centred on the part's (x, y),
  // the Click's picture (drawn by app.js) around it as the catalog places
  // it; pins in the bench's terminal names (bench.py "click")
  const MB_LEFT = ["an", "rst", "cs", "sck", "miso", "mosi", "3v3", "gnd"];
  const MB_RIGHT = ["pwm", "int", "rx", "tx", "scl", "sda", "5v", "gnd2"];
  const MB_LABEL = { "3v3": "3V3", "5v": "5V", gnd2: "GND" };
  function clickShape(p) {
    const def = (typeof catalog !== "undefined" && catalog[p.click]) || null;
    const terms = {};
    MB_LEFT.forEach((t, k) => { terms[t] = [-11.43 / U, (-8.89 + 2.54 * k) / U]; });
    MB_RIGHT.forEach((t, k) => { terms[t] = [11.43 / U, (-8.89 + 2.54 * k) / U]; });
    return {
      terms,
      draw: () => {
        // The handle to drag it by: the header area, so the Click's own
        // buttons and sticks (on its picture, under the bench) stay usable
        const box = def ? `<rect class="click-hit" x="${-13.5 / U}" y="${-10.5 / U}"
                             width="${27 / U}" height="${21 / U}" rx="8"/>` : "";
        const label = (t, [x, y], left) =>
          `<text class="mb-pin" x="${x + (left ? -9 : 9)}" y="${y + 3}"
                 text-anchor="${left ? "end" : "start"}">${MB_LABEL[t] || t.toUpperCase()}</text>`;
        return box + MB_LEFT.map((t) => label(t, terms[t], true)).join("") +
          MB_RIGHT.map((t) => label(t, terms[t], false)).join("");
      },
    };
  }
  // A packaged part (bench.py PACKAGED: an IC, a module, a connector):
  // a body with its pins down two sides in package order, each with the
  // maker's name for it. Its behaviour is not here: on a product board
  // the Click's model is wired to the pads its pins are on.
  const packShapes = {};
  function packShape(type) {
    const def = lib[type];
    if (!def || !def.packaged) return null;
    if (packShapes[type]) return packShapes[type];
    const pins = def.terminals, rows = Math.ceil(pins.length / 2), P = 14, W = 46;
    const top = -(rows - 1) * P / 2, terms = {};
    pins.forEach((t, i) => {
      terms[t] = i < rows ? [-W - 14, top + i * P] : [W + 14, top + (pins.length - 1 - i) * P];
    });
    const draw = (p) => {
      const names = def.pin_names || {};
      const legs = pins.map((t) => {
        const [x, y] = terms[t], left = x < 0;
        return `<path class="lead" d="M${x} ${y}H${left ? -W : W}"/>
          <text class="mb-pin" x="${left ? -W + 4 : W - 4}" y="${y + 3}"
                text-anchor="${left ? "start" : "end"}">${t === names[t] ? t : `${t} ${names[t] || ""}`}</text>`;
      }).join("");
      return `<rect class="body pack" x="${-W}" y="${top - P}" width="${2 * W}" height="${rows * P + P}" rx="4"/>
        ${legs}<text y="${top - P - 5}">${p.id ? p.id + " · " : ""}${def.name.replace(/\s*\(.*$/, "")}</text>`;
    };
    return (packShapes[type] = { terms, draw });
  }
  function shapeOf(p) {
    return p.type === "click" ? clickShape(p) : SHAPES[p.type] || packShape(p.type);
  }
  const LED_COLORS = { red: "#ff3b2f", yellow: "#ffd21a", orange: "#ff8c1a",
                       green: "#2bff55", blue: "#3b82ff", white: "#ffffff" };
  const RAIL_COLORS = { "3V3": "#ff6b5e", "5V": "#ffae42", GND: "#6f7c8c" };
  const WIRE_COLORS = ["#e8322d", "#2d7fe8", "#2bbf55", "#f0b400", "#b05cff", "#ff7a1a"];

  function fmtOhms(r) {
    return r >= 1e6 ? `${+(r / 1e6).toFixed(2)} MΩ` : r >= 1e3 ? `${+(r / 1e3).toFixed(2)} kΩ`
      : `${+r.toFixed(1)} Ω`;
  }
  function fmtV(v) { return v == null ? "" : `${v.toFixed(2)} V`; }
  // 4.7e-6, "F" -> "4.7 µF"
  function fmtUnit(v, unit) {
    let scale = 1e-12, prefix = "p";
    for (const [s, p] of [[1e-12, "p"], [1e-9, "n"], [1e-6, "µ"], [1e-3, "m"], [1, ""]]) {
      if (Math.abs(v) >= s * 0.9995) [scale, prefix] = [s, p];
    }
    return `${+(v / scale).toFixed(2)} ${prefix}${unit}`;
  }
  function el(tag, attrs = {}, html) {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (html != null) e.innerHTML = html;
    return e;
  }

  // Millimetres per drawing unit: parts are drawn to scale with the board
  function unit() { return U; }
  // A pad or hole end's name for people: its board's key only when
  // there are several boards
  function padName(name) {
    const [key, bare] = name.includes("/") ? name.split("/") : ["", name];
    return twinList.length > 1 && key ? `${bare} (${key})` : bare;
  }

  function endPos(end) {
    if (end.startsWith("hole:")) return holes[end] ? holes[end].at : null;
    const u = unit();
    if (end.startsWith("pin:") || end.startsWith("rail:")) {
      const at = data.anchors[end];
      return at ? [at[0] + TAG_TERM[0] * u, at[1] + TAG_TERM[1] * u] : null;
    }
    const [pid, term] = end.split(".");
    const p = data.parts.find((x) => x.id === pid);
    const off = p && legOffset(p, term);
    return off ? [p.x + off[0] * u, p.y + off[1] * u] : null;
  }

  // A leg's offset from the part's centre, turned with the part
  function legOffset(p, term) {
    const shape = shapeOf(p), off = shape && shape.terms[term];
    if (!off) return null;
    const [x, y] = off;
    switch ((p.rot || 0) % 360) {
    case 90: return [-y, x];
    case 180: return [-x, -y];
    case 270: return [y, -x];
    default: return [x, y];
    }
  }

  function rotate(p) {
    p.rot = ((p.rot || 0) + 90) % 360;
    if ((p.plug || []).length) plug(p);
    commit();
    render();
  }

  function netVolts(end) {
    if (end.startsWith("hole:") && holes[end]) end = holes[end].net;
    return solved.nets[end];
  }
  function endName(end) {
    const h = holes[end];
    if (!h) return end.startsWith("pin:") ? padName(end.slice(4)) : end;
    const net = padName(h.net.split(":")[1]);
    return `${padName(end.slice(5))} ${h.label}${h.label === net ? "" : ` (${net})`}`;
  }

  function commit() { send({ type: "bench", bench: data }); }

  // A wire from a plugged leg into its hole: drawn as the leg itself
  function plugWire([a, b]) {
    const [leg, hole] = a.startsWith("hole:") ? [b, a] : [a, b];
    if (!hole.startsWith("hole:") || leg.startsWith("hole:")) return null;
    const p = data.parts.find((x) => leg.startsWith(`${x.id}.`));
    const term = leg.slice(leg.indexOf(".") + 1);
    return p && (p.plug || []).includes(term) && p.plugHoles && p.plugHoles[term] === hole
      ? { part: p, leg, hole } : null;
  }

  // Which hole each plugged leg is in (from the wires; not stored)
  function findPlugHoles() {
    for (const p of data.parts) {
      p.plugHoles = {};
      for (const term of p.plug || []) {
        const w = data.wires.findLast((x) => x.includes(`${p.id}.${term}`) &&
                                         x.some((e) => e.startsWith("hole:")));
        if (w) p.plugHoles[term] = w.find((e) => e.startsWith("hole:"));
      }
    }
  }

  // The holes @p's legs would plug into where it is now. Its legs are
  // shrunk onto the header grid around the part (an LED's two legs one
  // 2.54 mm pitch apart, as if pushed into neighbouring holes), and each
  // goes into the nearest free hole of the one header nearest the part.
  const PITCH_UNITS = 64;                // an LED's leg span: one pitch
  function snapTargets(p) {
    const u = unit(), reach = Math.max(6, 24 * u);
    let near = null, nearD = reach;
    for (const [end, h] of Object.entries(holes)) {
      if (!h.net) continue;
      const d = Math.hypot(h.at[0] - p.x, h.at[1] - p.y);
      if (d < nearD) { near = end; nearD = d; }
    }
    if (!near) return {};
    const header = near.slice(0, near.lastIndexOf(".") + 1);
    const pool = Object.entries(holes).filter(([end, h]) => h.net && end.startsWith(header));
    const legs = Object.keys(shapeOf(p).terms).map((term) => {
      const [ox, oy] = legOffset(p, term);
      return [`${p.id}.${term}`, p.x + ox / PITCH_UNITS * 2.54, p.y + oy / PITCH_UNITS * 2.54];
    });
    // Nearest pairs first, each leg and hole once
    const pairs = [];
    for (const [leg, x, y] of legs) {
      for (const [end, h] of pool) pairs.push([Math.hypot(h.at[0] - x, h.at[1] - y), leg, end]);
    }
    pairs.sort((a, b) => a[0] - b[0]);
    const out = {}, taken = new Set();
    for (const [d, leg, end] of pairs) {
      if (leg in out || taken.has(end) || d > 2.54 * 1.6) continue;
      out[leg] = end;
      taken.add(end);
    }
    return out;
  }

  // Drop @p where it is: its old plugs come out, and each leg near a hole
  // goes into it
  function plug(p) {
    data.wires = data.wires.filter((w) => {
      const pw = plugWire(w);
      return !(pw && pw.part === p);
    });
    const targets = snapTargets(p);
    p.plug = Object.keys(targets).map((leg) => leg.slice(leg.indexOf(".") + 1));
    p.plugHoles = {};
    for (const [leg, hole] of Object.entries(targets)) {
      data.wires.push([leg, hole]);
      p.plugHoles[leg.slice(leg.indexOf(".") + 1)] = hole;
    }
  }

  function nextId(type) {
    const stem = { resistor: "r", led: "led", rgb_led: "rgb", diode: "d", button: "sw",
                   switch: "s", pot: "pot", motor: "m", nmos: "q", servo: "servo",
                   voltmeter: "vm", capacitor: "c", inductor: "l" }[type] || type;
    let n = 1;
    while (data.parts.some((p) => p.id === `${stem}${n}`) ||
           twinList.some((tw) => tw.board.headers.some((h) => h.slot === `${stem}${n}`))) n++;
    return `${stem}${n}`;
  }

  // A free spot for a new part: right of the boards (where their Clicks
  // and headers are), in columns going right
  function freeSpot() {
    const dx = 22, dy = 16;
    const taken = [...data.parts.map((p) => [p.x, p.y]), ...Object.values(data.anchors)];
    const sizeOf = (tw) => (tw.board.view_mm || { size: tw.board.size_mm }).size;
    const x0 = Math.max(0, ...twinList.map((tw) => tw.at[0] + sizeOf(tw)[0])) + 14;
    const y0 = twinList.length ? Math.min(...twinList.map((tw) => tw.at[1])) : 0;
    const h = Math.max(80, ...twinList.map((tw) => sizeOf(tw)[1]));
    for (let col = 0; col < 40; col++) {
      for (let y = y0 + 10; y < y0 + h; y += dy) {
        const x = x0 + col * dx;
        if (!taken.some(([a, b]) => Math.abs(a - x) < dx * 0.8 && Math.abs(b - y) < dy * 0.8)) return [x, y];
      }
    }
    return [x0, y0 + 10];
  }

  // A new part at @at (bench mm; dropped from the palette: its legs plug
  // into the holes there) or at a free spot; @props over its defaults
  function addPart(type, at, props) {
    const [x, y] = at || freeSpot();
    const part = { id: nextId(type), type, x, y, ...lib[type].props, ...(props || {}) };
    data.parts.push(part);
    if (at && type !== "click") plug(part);
    selected = { part: part.id };
    commit();
    render();
  }

  function addAnchor(end, at) {
    if (data.anchors[end] && !at) { selected = { anchor: end }; render(); return; }
    data.anchors[end] = at || freeSpot();
    commit();
    render();
  }

  // A part type drawn on its own: the palette's icons
  function icon(type) {
    if (lib[type] && lib[type].packaged) {
      return `<svg class="pal-icon" viewBox="-50 -42 100 84"><g class="part">
        <rect class="body pack" x="-22" y="-26" width="44" height="52" rx="4"/>
        <path class="lead" d="M-34 -15H-22M-34 0H-22M-34 15H-22M22 -15H34M22 0H34M22 15H34"/></g></svg>`;
    }
    const shape = SHAPES[type];
    if (!shape) return "";
    const p = { id: "", type, ...(lib[type] ? lib[type].props : {}) };
    return `<svg class="pal-icon" viewBox="-50 -42 100 84"><g class="part bp-${type}">${shape.draw(p)}</g></svg>`;
  }

  // Bounding boxes of what is on the bench (bench mm), for Fit
  function boxes() {
    const out = [];
    for (const p of data.parts) {
      const r = p.type === "click" ? 30 : lib[p.type] && lib[p.type].packaged
        ? 14 + lib[p.type].terminals.length * 0.7 : 10;
      out.push([p.x - r, p.y - r, p.x + r, p.y + r]);
    }
    for (const at of Object.values(data.anchors)) out.push([at[0] - 8, at[1] - 4, at[0] + 8, at[1] + 4]);
    for (const t of data.ties || []) {
      const half = t.collapsed ? t.length / 2 : 3;
      const rad = t.angle * Math.PI / 180;
      const dx = Math.abs(Math.cos(rad) * half) + 3, dy = Math.abs(Math.sin(rad) * half) + 3;
      out.push([t.x - dx, t.y - dy, t.x + dx, t.y + dy]);
    }
    return out;
  }

  function removeSelected() {
    if (!selected) return;
    if (selected.wire != null) data.wires.splice(selected.wire, 1);
    if (selected.part) {
      const id = selected.part;
      data.parts = data.parts.filter((p) => p.id !== id);
      data.wires = data.wires.filter((w) => !w.some((e) => e.startsWith(`${id}.`)));
    }
    if (selected.anchor) {
      const end = selected.anchor;
      delete data.anchors[end];
      data.wires = data.wires.filter((w) => !w.includes(end));
    }
    selected = null;
    commit();
    render();
  }

  function toStage(e) {
    return Workspace.toWorld(e.clientX, e.clientY);
  }

  function clickEnd(end, e) {
    e.stopPropagation();
    e.preventDefault();
    if (wiring && wiring !== end) {
      const pair = [wiring, end];
      if (!data.wires.some(([a, b]) => (a === pair[0] && b === pair[1]) || (a === pair[1] && b === pair[0]))) {
        data.wires.push(pair);
        commit();
      }
      wiring = null;
      render();
      return;
    }
    wiring = wiring === end ? null : end;
    render();
  }

  // Physical geometry stays in millimetres; interaction marks stay in screen pixels.
  function screenUnit() { return Workspace.unit(); }
  function connectedEnds(seed) {
    const ends = new Set(seed || []);
    const canonical = e => holes[e]?.net || e;
    let changed = true;
    while (changed) {
      changed = false;
      const nets = new Set([...ends].map(canonical));
      for (const pair of data.wires) {
        if (pair.some(e => nets.has(canonical(e)))) {
          for (const e of pair) if (!ends.has(e)) { ends.add(e); changed = true; }
        }
      }
    }
    return ends;
  }
  function nearestHole(e, fallback) {
    const at = toStage(e), reach = 10 * screenUnit();
    let best = fallback, distance = reach;
    for (const [end, h] of Object.entries(holes)) {
      if (!h.net) continue;
      const d = Math.hypot(h.at[0] - at[0], h.at[1] - at[1]);
      if (d < distance) { distance = d; best = end; }
    }
    return best;
  }
  function terminal(g, end, x, y) {
    const t = el("circle", { class: "term", cx: x, cy: y, r: 3 * screenUnit() / unit(), style: "stroke-width:14px;stroke:transparent" });
    t.dataset.end = end;
    if (wiring === end) t.classList.add("armed");
    t.appendChild(el("title"));
    t.addEventListener("pointerdown", (e) => { if (e.button === 0) clickEnd(end, e); });
    // Right-click a leg: pull it out of its hole and drop its wires
    t.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const n = data.wires.length;
      data.wires = data.wires.filter((w) => !w.includes(end));
      const [pid, term] = end.split(".");
      const part = data.parts.find((x) => x.id === pid);
      if (part && part.plug) part.plug = part.plug.filter((t) => t !== term);
      if (data.wires.length !== n) { commit(); render(); }
    });
    g.appendChild(t);
  }

  // Drag a part or a tag by pointer; the window follows the pointer so
  // the layer itself can let clicks through to the board
  function draggable(g, getPos, setPos, part = null) {
    g.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.target.classList.contains("term")) return;
      e.stopPropagation();
      const [x0, y0] = toStage(e), [px, py] = getPos();
      drag = { dx: px - x0, dy: py - y0, moved: false, setPos, part, snap: {} };
    });
  }

  function renderHoles() {
    const u = unit();
    const used = new Set(data.wires.flat());
    for (const [end, h] of Object.entries(holes)) {
      if (!h.net) continue;
      const c = el("g", { class: "pin-target" });
      c.dataset.end = end;
      const hit = el("circle", { class: "pin-hit", cx: h.at[0], cy: h.at[1], r: 10 * screenUnit() });
      const dot = el("circle", { class: "hole", cx: h.at[0], cy: h.at[1], r: 2.5 * screenUnit() });
      dot.dataset.end = end;
      if (used.has(end)) dot.classList.add("used");
      if (wiring === end) dot.classList.add("armed");
      if (drag && drag.part && Object.values(drag.snap).includes(end)) dot.classList.add("snap");
      const title = el("title");
      title.textContent = endName(end);
      dot.appendChild(el("title"));
      c.append(hit, dot, title);
      c.addEventListener("pointermove", e => {
        const nearest = nearestHole(e, end);
        for (const target of layerHoles.children) target.classList.toggle("hovered", target.dataset.end === nearest);
        const v = netVolts(nearest);
        title.textContent = `${endName(nearest)}${v != null ? ` · ${fmtV(v)}` : ""}`;
      });
      c.addEventListener("pointerleave", () => {
        for (const target of layerHoles.children) target.classList.remove("hovered");
      });
      c.addEventListener("pointerdown", e => clickEnd(nearestHole(e, end), e));
      c.addEventListener("contextmenu", e => {
        e.preventDefault(); e.stopPropagation();
        const pin = nearestHole(e, end);
        data.wires = data.wires.filter(pair => !pair.includes(pin));
        selected = null; commit(); render();
      });
      layerHoles.appendChild(c);
    }
  }

  function renderAnchors() {
    const u = unit();
    for (const [end, at] of Object.entries(data.anchors)) {
      const g = el("g", { class: "tag", transform: `translate(${at[0]},${at[1]}) scale(${u})` });
      g.dataset.end = end;
      const isPin = end.startsWith("pin:"), name = end.slice(isPin ? 4 : 5);
      const info = isPin ? pins.find((p) => p.pad === name) : null;
      const label = isPin ? `${padName(name)}${info && info.label ? ` ${info.label}` : ""}` : name;
      g.innerHTML = `<rect x="-36" y="-15" width="70" height="30" rx="5"/>
        <text x="-1" y="-2" class="tag-name">${label}</text>
        <text x="-1" y="10" class="tag-sub"></text>`;
      if (selected && selected.anchor === end) g.classList.add("selected");
      draggable(g, () => data.anchors[end], (x, y) => { data.anchors[end] = [x, y]; });
      g.addEventListener("click", (e) => {
        if (drag && drag.moved) return;
        e.stopPropagation(); selected = { anchor: end }; render();
      });
      g.addEventListener("contextmenu", (e) => {
        e.preventDefault(); selected = { anchor: end }; removeSelected();
      });
      const title = el("title");
      title.textContent = `${label} (right-click to remove)`;
      g.appendChild(title);
      terminal(g, end, ...TAG_TERM);
      layerParts.appendChild(g);
    }
  }

  function renderParts() {
    const u = unit();
    for (const p of data.parts) {
      const shape = shapeOf(p);
      if (!shape) continue;
      const g = el("g", { class: `part bp-${p.type}`,
                          transform: `translate(${p.x},${p.y}) scale(${u}) rotate(${p.rot || 0})` },
                   shape.draw(p));
      g.dataset.id = p.id;
      if (selected && selected.part === p.id) g.classList.add("selected");
      const title = el("title");
      title.textContent = `${p.id}: ${p.type === "click" && catalog[p.click] ? catalog[p.click].name : lib[p.type].name}`;
      g.prepend(title);
      draggable(g, () => [p.x, p.y], (x, y) => { p.x = x; p.y = y; }, p);
      g.addEventListener("click", (e) => {
        if (drag && drag.moved) return;
        e.stopPropagation(); selected = { part: p.id }; render();
        if (typeof Studio !== "undefined") Studio.selectPart(p.id);
      });
      g.addEventListener("contextmenu", (e) => {
        e.preventDefault(); selected = { part: p.id }; removeSelected();
      });
      partControls(g, p);
      for (const [term, [x, y]] of Object.entries(shape.terms)) terminal(g, `${p.id}.${term}`, x, y);
      layerParts.appendChild(g);
    }
  }

  // The parts you work while the circuit runs
  function partControls(g, p) {
    if (p.type === "button") {
      const cap = g.querySelector(".cap");
      const press = (down) => {
        if (!!p.pressed === down) return;
        p.pressed = down;
        held = down;
        g.classList.toggle("down", down);
        send({ type: "bench-prop", id: p.id, prop: "pressed", value: down });
      };
      // Held: pressed. Moved while held: picked up instead (the part's
      // own drag handler sees the same pointerdown)
      cap.addEventListener("pointerdown", (e) => {
        try { cap.setPointerCapture(e.pointerId); } catch (_) { /* synthetic */ }
        press(true);
      });
      p.release = () => press(false);
      cap.addEventListener("pointerup", () => press(false));
      cap.addEventListener("pointercancel", () => press(false));
      g.classList.toggle("down", !!p.pressed);
    }
    if (p.type === "switch") {
      g.querySelector(".hit").addEventListener("dblclick", (e) => {
        e.stopPropagation();
        send({ type: "bench-prop", id: p.id, prop: "on", value: !p.on });
      });
    }
    if (p.type === "pot") {
      const knob = g.querySelector(".pot-knob");
      let last = 0;
      knob.addEventListener("pointerdown", (e) => {
        e.stopPropagation();
        try { knob.setPointerCapture(e.pointerId); } catch (_) { /* synthetic */ }
        knob.dataset.held = "1";
        held = true;
      });
      knob.addEventListener("pointermove", (e) => {
        if (!knob.dataset.held) return;
        const [x] = toStage(e);
        const pos = Math.max(0, Math.min(1, ((x - p.x) / unit() + 20) / 40));
        p.position = pos;
        knob.setAttribute("cx", -20 + 40 * pos);
        const now = performance.now();
        if (now - last > 40) {
          last = now;
          send({ type: "bench-prop", id: p.id, prop: "position", value: pos });
        }
      });
      const up = () => {
        if (!knob.dataset.held) return;
        delete knob.dataset.held;
        held = false;
        send({ type: "bench-prop", id: p.id, prop: "position", value: p.position });
      };
      knob.addEventListener("pointerup", up);
      knob.addEventListener("pointercancel", up);
    }
  }

  function routingGeometry() {
    const viewport=svg.getBoundingClientRect();
    if(!viewport.width||!viewport.height){routeStamp='';wireRouter=null;return false;}
    const stamp=JSON.stringify([data.parts.map(p=>[p.id,p.type,p.click,p.x,p.y,p.rot]),
      data.anchors,twinList.map(t=>[t.key,t.at,t.board.id])]);
    if(stamp===routeStamp&&wireRouter)return true;
    const bodies=[];
    for(const g of layerParts.querySelectorAll('.part')) {
      const p=data.parts.find(p=>p.id===g.dataset.id), points=[];
      if(!p)continue;
      const rad=(p.rot||0)*Math.PI/180,c=Math.cos(rad),s=Math.sin(rad);
      for(const node of g.querySelectorAll('.body,.plate,.coil,.hitbox,.click-hit,.hit')) {
        const b=node.getBBox();
        for(const [x,y] of [[b.x,b.y],[b.x+b.width,b.y],[b.x+b.width,b.y+b.height],[b.x,b.y+b.height]])
          points.push([p.x+U*(x*c-y*s),p.y+U*(x*s+y*c)]);
      }
      if(points.length)bodies.push({id:'part:'+p.id,x1:Math.min(...points.map(p=>p[0])),y1:Math.min(...points.map(p=>p[1])),
        x2:Math.max(...points.map(p=>p[0])),y2:Math.max(...points.map(p=>p[1]))});
    }
    for(const [end,at] of Object.entries(data.anchors))
      bodies.push({id:'tag:'+end,x1:at[0]-36*U,y1:at[1]-15*U,x2:at[0]+34*U,y2:at[1]+15*U});
    for(const t of twinList) {
      const v=t.board.view_mm||{size:t.board.size_mm};
      if(v.size)bodies.push({id:'board:'+t.key,x1:t.at[0],y1:t.at[1],x2:t.at[0]+v.size[0],y2:t.at[1]+v.size[1]});
    }
    wireRouter=WireRouter.create(bodies);routeStamp=stamp;
    return true;
  }
  function wirePort(end) {
    if(end.startsWith('hole:'))return {owner:'board:'+end.slice(5).split('/')[0]};
    if(end.startsWith('rail:')||end.startsWith('pin:'))return {owner:'tag:'+end,direction:[1,0]};
    const [id,term]=end.split('.'),p=data.parts.find(p=>p.id===id),off=p&&legOffset(p,term);
    if(!p||!off)return null;
    const body=wireRouter.rects.find(r=>r.id==='part:'+id),at=endPos(end);
    let direction;
    // Terminals lie beyond the body: leave on that side before bending.
    if(body) {
      const clear=1.2;
      if(at[0]<body.x1+clear)direction=[-1,0];
      else if(at[0]>body.x2-clear)direction=[1,0];
      else if(at[1]<body.y1+clear)direction=[0,-1];
      else if(at[1]>body.y2-clear)direction=[0,1];
    }
    return {owner:'part:'+id,...(direction?{direction}:{})};
  }
  // Orthogonal jumper paths, with pin escapes and component clearance.
  function renderWires() {
    const u = unit();
    if(!routingGeometry())return;
    let blocked=0;
    // While a part is dragged: where its legs would go in
    if (drag && drag.part) {
      for (const [leg, hole] of Object.entries(drag.snap)) {
        const a = endPos(leg), b = endPos(hole);
        if (a && b) layerWires.appendChild(el("path", { d: `M${a[0]} ${a[1]}L${b[0]} ${b[1]}`, class: "snap-line" }));
      }
    }
    const marked = new Set();
    const net = connectedEnds(selected?.wire != null ? data.wires[selected.wire] : []);
    // The net selected in Circuit or PCB, as the ends it has here
    for (const end of sharedNet || []) net.add(end);
    data.wires.forEach(([a, b], i) => {
      const pa = endPos(a), pb = endPos(b);
      if (!pa || !pb) return;
      const pw = plugWire([a, b]);
      if (pw) {
        if (drag && drag.moved && drag.part === pw.part) return;   // being pulled out
        const from = endPos(pw.leg), to = endPos(pw.hole);
        const g = el("g", { class: "plugged" });
        const lead = `M${from[0]} ${from[1]}L${to[0]} ${to[1]}`;
        g.appendChild(el("path", { d: lead, class: "wire-hit" }));
        g.appendChild(el("path", { d: lead, class: "plug-lead" }));
        g.appendChild(el("circle", { cx: to[0], cy: to[1], r: 2.5 * screenUnit(), class: "plug-pin" }));
        const title = el("title");
        title.dataset.ends = `${endName(pw.leg)} in ${endName(pw.hole)} (right-click pulls it out)`;
        title.dataset.end = pw.hole;
        g.appendChild(title);
        if (selected && selected.wire === i) g.classList.add("selected");
        g.addEventListener("pointerdown", (e) => e.stopPropagation());
        g.addEventListener("click", (e) => {
          e.stopPropagation(); selected = { wire: i }; render();
          if (typeof Studio !== "undefined") Studio.selectEnd(pw.hole);
        });
        g.addEventListener("contextmenu", (e) => {     // pull this leg out
          e.preventDefault(); selected = { wire: i }; removeSelected();
        });
        layerWires.appendChild(g);
        return;
      }
      const waypoints=WireBundles.route(pa,pb,[a,b],data.ties||[],screenUnit());
      const routed=wireRouter.connect(waypoints,wirePort(a),wirePort(b));
      // A blocked placement gets visible end stubs, never a line through a body.
      const d=routed?WireRouter.svg(routed):`M${pa[0]} ${pa[1]}h0M${pb[0]} ${pb[1]}h0`;
      if(!routed)blocked++;
      const g = el("g", { class: "wire" });
      g.dataset.routing=routed?'clear':'blocked';
      g.appendChild(el("path", { d, class: "wire-hit" }));
      g.appendChild(el("path", { d, class: "wire-line", stroke: WIRE_COLORS[i % WIRE_COLORS.length] }));
      const core = el("path", { d, class: "wire-core" });
      core.dataset.end = a;
      g.appendChild(core);
      for (const end of [a, b]) {
        if (marked.has(end) || holes[end]) continue;
        marked.add(end);
        const [x, y] = endPos(end);
        g.appendChild(el("circle", { class: "wire-end", cx: x, cy: y, r: 2.5 * screenUnit(), fill: WIRE_COLORS[i % WIRE_COLORS.length] }));
      }
      if (net.has(a) || net.has(b)) g.classList.add("net-selected");
      if (selected && selected.wire === i) g.classList.add("selected");
      const title = el("title");
      title.dataset.ends = `${endName(a)} — ${endName(b)}`;
      if(!routed)title.dataset.ends+=' · no clear route: move a component or wire tie';
      title.dataset.end = a;
      g.appendChild(title);
      g.addEventListener("pointerdown", (e) => e.stopPropagation());
      g.addEventListener("click", (e) => {
        e.stopPropagation(); selected = { wire: i }; render();
        if (typeof Studio !== "undefined") Studio.selectEnd(a);
      });
      g.addEventListener("contextmenu", (e) => {
        e.preventDefault(); selected = { wire: i }; removeSelected();
      });
      layerWires.appendChild(g);
    });
    let status=document.getElementById('wire-routing-status');
    if(!status){status=document.createElement('span');status.id='wire-routing-status';status.setAttribute('role','status');
      status.style.color='#ffb86b';document.getElementById('bench-pane').appendChild(status);}
    status.textContent=blocked?`${blocked} wires need space: move an overlapping component or tie`:'';
  }

  function voltColor(v) {
    if (v == null) return "#55606e";
    const t = Math.max(0, Math.min(1, v / 5));
    return `hsl(${210 - 210 * t}, ${40 + 50 * t}%, ${45 + 15 * t}%)`;
  }

  // The solved state on the drawn parts, without rebuilding them
  function paint() {
    if (!layerParts) return;
    for (const g of layerParts.querySelectorAll(".part")) {
      const p = data.parts.find((x) => x.id === g.dataset.id);
      const st = solved.parts[g.dataset.id] || {};
      if (!p) continue;
      if (p.type === "led" || p.type === "diode") {
        const glow = g.querySelector(".glow");
        if (glow) glow.style.opacity = st.brightness ? Math.min(1, 0.15 + Math.sqrt(st.brightness)) : 0;
      }
      if (p.type === "rgb_led") {
        const [r, gg, b] = st.rgb || [0, 0, 0];
        const m = Math.max(r, gg, b), k = m ? 1 / m : 0;
        const col = `rgb(${255 * r * k},${255 * gg * k},${255 * b * k})`;
        g.querySelector(".rgb").setAttribute("fill", m ? col : "#2a2f36");
        const glow = g.querySelector(".glow");
        glow.setAttribute("fill", col);
        glow.style.opacity = m ? Math.min(1, 0.15 + Math.sqrt(m)) : 0;
      }
      if (p.type === "voltmeter") {
        g.querySelector(".reading").textContent = st.volts != null ? fmtV(st.volts) : "-- V";
      }
      if (p.type === "servo") {
        const horn = g.querySelector(".horn");
        horn.setAttribute("transform", `rotate(${st.angle != null ? st.angle - 90 : 0})`);
        horn.classList.toggle("idle", st.angle == null);
      }
      if (p.type === "motor") {
        g.dataset.rpm = st.rpm || 0;
        g.querySelector("text").textContent = st.rpm ? `motor ${st.rpm} rpm` : "motor";
      }
      g.classList.toggle("warn", !!st.warn);
      if (p.type !== "click") g.querySelector("title").textContent = `${p.id}: ${lib[p.type].name}${st.warn ? ` — ${st.warn}` : ""}`;
    }
    for (const g of layerParts.querySelectorAll(".tag")) {
      const end = g.dataset.end, isPin = end.startsWith("pin:");
      const name = end.slice(isPin ? 4 : 5), pad = isPin ? solved.pads[name] : null;
      let fill = RAIL_COLORS[name] || "#26303a", sub = "";
      if (pad) {
        const v = pad.volts;
        fill = pad.driven ? (v > 1.65 ? "#7a2620" : "#1d3b66") : "#26303a";
        sub = pad.driven ? `out ${fmtV(v)}` : pad.reads != null ? `in ${fmtV(v)} → ${pad.reads}` : fmtV(v);
        if (pad.amps != null) sub = `out ${fmtV(v)} · ${(pad.amps * 1000).toFixed(1)} mA`;
      } else if (!isPin) {
        sub = name === "GND" ? "0 V" : name === "5V" ? "5 V" : "VDD";
      } else sub = "not wired";
      const rect = g.querySelector("rect");
      rect.setAttribute("fill", fill);
      rect.classList.toggle("warn", !!(pad && pad.warn));
      g.querySelector(".tag-sub").textContent = sub;
    }
    for (const core of layerWires.querySelectorAll(".wire-core")) {
      core.setAttribute("stroke", voltColor(netVolts(core.dataset.end)));
    }
    for (const t of layerWires.querySelectorAll("title")) {
      const v = netVolts(t.dataset.end);
      t.textContent = `${t.dataset.ends}${v != null ? ` · ${fmtV(v)}` : ""} (right-click to remove)`;
    }
    for (const t of svg.querySelectorAll(".term, .hole")) {
      const v = netVolts(t.dataset.end), title = t.querySelector("title");
      if (title) title.textContent = `${endName(t.dataset.end)}${v != null ? ` · ${fmtV(v)}` : ""}`;
    }
    for (const h of layerHoles.querySelectorAll(".hole")) {
      const net = holes[h.dataset.end].net;
      const pad = net.startsWith("pin:") && solved.pads[net.slice(4)];
      h.classList.toggle("high", !!pad && pad.volts > 1.65);
    }
    const warn = document.getElementById("bench-warn");
    if (warn) warn.textContent = (solved.warnings || []).join(" · ");
    const solver = document.getElementById("bench-solver");
    if (solver) solver.hidden = solved.solver !== "ngspice";
  }

  function render() {
    if (!svg) return;
    findPlugHoles();
    svg.classList.toggle("wiring", !!wiring);
    for (const l of [layerHoles, layerWires, layerParts]) l.textContent = "";
    renderHoles();
    renderAnchors();
    renderParts();
    renderWires();
    WireBundles.render(layerParts);
    paint();
    showProps();
    if (typeof drawWired === "function") drawWired(data.parts);
  }

  // The selected part's properties, editable in the bar
  function showProps() {
    const box = document.getElementById("bench-props");
    const p = selected && selected.part && data.parts.find((x) => x.id === selected.part);
    // Live pin frames must not replace an input while its value is edited.
    if (p && box.dataset.part === p.id && box.contains(document.activeElement)
        && document.activeElement.matches("input,select")) return;
    box.dataset.part = p?.id || "";
    box.textContent = "";
    if (!p && selected?.wire != null) {
      const pair = data.wires[selected.wire];
      if (pair) {
        const label = document.createElement("span");
        label.textContent = `${endName(pair[0])} — ${endName(pair[1])}`;
        const disconnect = document.createElement("button");
        disconnect.textContent = "Disconnect wire";
        disconnect.onclick = removeSelected;
        box.append(label, disconnect);
        return;
      }
    }
    if (!p) {
      box.innerHTML = wiring
        ? `<span class="muted">wire from <b>${endName(wiring)}</b>: click a header hole, a leg or a tag (Esc cancels)</span>`
        : `<span class="muted">drop a part on a header to plug it in (R turns it) · click a leg, then a hole, for a jumper · right-click a leg to pull it out</span>`;
      return;
    }
    const head = document.createElement("b");
    head.textContent = p.id;
    box.appendChild(head);
    for (const [k, def] of Object.entries(lib[p.type].props)) {
      if (k === "pressed" || k === "click") continue;
      const lab = document.createElement("label");
      lab.textContent = `${k} `;
      let input;
      if (k === "color") {
        input = document.createElement("select");
        input.innerHTML = Object.keys(LED_COLORS).map((c) => `<option>${c}</option>`).join("");
        input.value = p[k];
      } else if (typeof def === "boolean") {
        input = document.createElement("input");
        input.type = "checkbox";
        input.checked = !!p[k];
      } else {
        input = document.createElement("input");
        input.type = "number";
        input.step = "any";
        input.value = p[k];
        input.style.width = "7em";
      }
      input.addEventListener("change", () => {
        const v = input.type === "checkbox" ? input.checked
          : input.type === "number" ? Number(input.value) : input.value;
        send({ type: "bench-prop", id: p.id, prop: k, value: v });
      });
      lab.appendChild(input);
      box.appendChild(lab);
    }
    const rot = document.createElement("button");
    rot.textContent = "Rotate (R)";
    rot.addEventListener("click", () => rotate(p));
    box.appendChild(rot);
    const del = document.createElement("button");
    del.textContent = "Remove";
    del.addEventListener("click", removeSelected);
    box.appendChild(del);
  }

  function animate(t) {
    for (const g of layerParts ? layerParts.querySelectorAll(".part.bp-motor") : []) {
      const id = g.dataset.id, rpm = Number(g.dataset.rpm || 0);
      spin[id] = ((spin[id] || 0) + rpm * 6 * (t - (animate.last || t)) / 1000) % 360;
      const rotor = g.querySelector(".rotor");
      if (rotor) rotor.setAttribute("transform", `rotate(${spin[id]})`);
    }
    animate.last = t;
    requestAnimationFrame(animate);
  }

  function buildBar() {
    document.getElementById("bench-clear").onclick = async () => {
      if (!data.parts.length && !Object.keys(data.anchors).length) return;
      if (!await ask("Remove every part and wire?", "Remove")) return;
      data = { parts: [], wires: [], anchors: {} };
      selected = wiring = null;
      commit();
      render();
    };
  }

  function init() {
    svg = document.getElementById("bench-svg");
    layerHoles = el("g");
    layerWires = el("g");
    layerParts = el("g");
    rubber = el("path", { class: "rubber" });
    svg.append(layerHoles, layerWires, layerParts, rubber);
    window.addEventListener("pointermove", (e) => {
      if (!svg) return;
      const [x, y] = toStage(e);
      if (drag) {
        drag.moved = true;
        if (drag.part && drag.part.release && drag.part.pressed) drag.part.release();
        drag.setPos(x + drag.dx, y + drag.dy);
        if (drag.part) drag.snap = snapTargets(drag.part);
        render();
      }
      const p = wiring && endPos(wiring);
      rubber.setAttribute("d", p ? `M${p[0]} ${p[1]}L${x} ${y}` : "");
    });
    window.addEventListener("pointerup", () => {
      if (drag && drag.moved) {
        if (drag.part && drag.part.type !== "click") plug(drag.part);
        commit();
        const d = drag;
        setTimeout(() => { if (drag === d) drag = null; render(); }, 0);
        return;
      }
      setTimeout(() => { drag = null; }, 0);
    });
    // A click on the bench (not on a part, hole or wire) ends wiring and
    // drops the selection
    document.getElementById("canvas").addEventListener("click", () => {
      if (wiring || selected) { wiring = null; selected = null; render(); }
    });
    document.addEventListener("keydown", (e) => {
      if (document.body.dataset.designView && document.body.dataset.designView !== "simulation") return;
      if (e.target.closest && e.target.closest("input, textarea, select")) return;
      if (e.key === "Escape") { wiring = null; selected = null; render(); }
      if ((e.key === "r" || e.key === "R") && selected && selected.part) {
        const p = data.parts.find((x) => x.id === selected.part);
        if (p) rotate(p);
      }
      if ((e.key === "Delete" || e.key === "Backspace") && selected) {
        e.preventDefault(); removeSelected();
      }
    });
    WireBundles.init({canvas: document.getElementById("canvas"), getData: () => data, endPos, plugWire,
      routeWire:(a,b,pair)=>wireRouter&&wireRouter.connect(WireBundles.route(a,b,pair,data.ties||[],screenUnit()),wirePort(pair[0]),wirePort(pair[1])),
      routeCable:(a,b)=>wireRouter&&wireRouter.segment(a,b),
      render, commit, unit: screenUnit, partUnit: unit});
    Workspace.onView(() => render());
    new ResizeObserver(() => render()).observe(svg);
    requestAnimationFrame(animate);
  }

  return {
    init,
    selectPart(id) {
      if (drag || held || (selected?.part || null) === id) return;
      selected = id && data.parts.some(p => p.id === id) ? {part:id} : null;
      render();
    },
    // The ends of the net selected in another view (null: none)
    selectNet(ends) {
      const key = ends ? [...ends].sort().join() : "";
      if (key === sharedKey) return;
      sharedKey = key; sharedNet = ends;
      if (svg && !drag && !held) render();       // no bench in a docked panel
    },
    board(msg) {
      twinList = msg.twins || [];
      lib = msg.bench_lib || {};
      pins = msg.bench_pins || [];
      holes = {};
      for (const [end, h] of Object.entries(msg.bench_holes || {})) {
        holes[end] = { ...h };              // "at": bench mm
      }
      buildBar();
      render();
    },
    addPart,
    addAnchor,
    icon,
    boxes,
    // Take part @id (a wired Click) off the bench with its wires
    removePart(id) { selected = { part: id }; removeSelected(); },
    redraw() { render(); },
    bench(b) {
      // Keep a part being dragged where the pointer has it, and a held
      // button or knob under the pointer
      if (drag || held || WireBundles.busy()) return;
      data = { parts: b.parts || [], wires: b.wires || [], anchors: b.anchors || {}, ties: b.ties || [] };
      for (const end of data.wires.flat()) {
        if (!data.anchors[end] && /^(pin|rail):/.test(end)) data.anchors[end] = freeSpot();
      }
      if (selected && selected.part && !data.parts.some((p) => p.id === selected.part)) selected = null;
      render();
      if (!Panels.isDock) Workspace.bench();
    },
    state(s) {
      solved = s;
      paint();
    },
  };
})();
