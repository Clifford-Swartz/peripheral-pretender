// Peripheral Pretender web board view. Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The boards on the workspace (workspace.js has the bench, the palette and
// the empty state): each is a TwinView, its picture, LEDs, buttons and
// plugged Click boards drawn in bench millimetres where it sits. Drag a
// board by its title bar; click it to select it. The side panel shows the
// selected board: its firmware, Click controls, CIRCUITPY files, data
// gateway and console. Messages about one board carry "twin": its key.
"use strict";

const $ = (id) => document.getElementById(id);
let ws, catalog = {}, adapters = {};
const twins = {};                       // key -> TwinView
let selected = null;                    // the key the side panel shows
let workspaceMsg = null;

// The Clicks wired on the bench (bench.js parts) are drawn in a layer of
// their own at the bench's origin: a stage 1000 mm square, y down
const WIRED_FRAME = { board: { view_mm: { origin: [0, 0], size: [1000, 1000] } } };

// The mikroBUS pin behind a Click signal name ("int", "pwm", ...) on header h
function clickPin(h, role) {
  return (h.mikrobus && h.mikrobus[role]) || (role === "int" ? h.int_pin : role);
}

// Fraction of the last frame a pad was high: driven time from the duty
// figures, the rest at its resolved level (a pull, an external driver)
function pinHigh(tv, pin) {
  const { group, bit } = pinRef(pin);
  const level = group in tv.levels ? (tv.levels[group] >>> bit) & 1 : 0;
  const g = tv.pinsNow[group];
  if (!g || !g[bit]) return level;
  const [hi, lo] = g[bit];
  return hi + Math.max(0, 1 - hi - lo) * level;
}

// Seven segments in a 10.6 x 16 box: a b c d e f g as polygons, dp a dot
function segPolys() {
  const h = (cy) => [[2.3, cy], [2.85, cy - .55], [7.15, cy - .55], [7.7, cy],
                     [7.15, cy + .55], [2.85, cy + .55]];
  const v = (cx, y0, y1) => [[cx, y0], [cx + .55, y0 + .55], [cx + .55, y1 - .55],
                             [cx, y1], [cx - .55, y1 - .55], [cx - .55, y0 + .55]];
  return { a: h(1.6), b: v(8.4, 2.1, 7.9), c: v(8.4, 8.1, 13.9), d: h(14.4),
           e: v(1.6, 8.1, 13.9), f: v(1.6, 2.1, 7.9), g: h(8) };
}

// A yes-or-no question drawn in the page, resolving true for yes. A VS Code
// webview is sandboxed without modals, where confirm() answers false unseen.
// While it is up, keys go to it alone: Escape says no, Enter its focused button
// With @placeholder it asks for text too (prompt() is blocked as well):
// the text, or null
function ask(text, yes = "OK", placeholder = null) {
  return new Promise((resolve) => {
    const back = document.createElement("div");
    back.className = "ask";
    back.innerHTML = `<div class="ask-card" role="alertdialog" aria-modal="true">
      <p></p>${placeholder === null ? "" : '<input class="ask-input" spellcheck="false">'}
      <div class="ask-btns"><button class="no">Cancel</button><button class="yes"></button></div></div>`;
    back.querySelector("p").textContent = text;
    back.querySelector(".yes").textContent = yes;
    const input = back.querySelector(".ask-input");
    if (input) input.placeholder = placeholder;
    const key = (e) => {
      e.stopPropagation();
      if (e.key === "Escape") done(false);
      else if (e.key === "Enter" && input) done(true);
    };
    const done = (answer) => {
      window.removeEventListener("keydown", key, true);
      back.remove();
      resolve(input ? (answer ? input.value : null) : answer);
    };
    back.addEventListener("pointerdown", (e) => { if (e.target === back) done(false); });
    back.querySelector(".no").onclick = () => done(false);
    back.querySelector(".yes").onclick = () => done(true);
    window.addEventListener("keydown", key, true);
    document.body.appendChild(back);
    (input || back.querySelector(".yes")).focus();
  });
}

function connect() {
  // From the base URL, not the page's: a VS Code webview loads this page
  // from its own origin with <base href> pointing at the engine
  const url = new URL("/ws", document.baseURI);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(url);
  ws.onmessage = (e) => handle(JSON.parse(e.data));
  ws.onclose = () => {
    if(typeof PCB!=="undefined")PCB.signal({type:'disconnected'});
    if(typeof Studio!=="undefined")Studio.signal({type:'disconnected'});
    setStatus("error", "disconnected"); setTimeout(connect, 1000);
  };
}

// To the engine; what the side panel sends is for the selected board
function send(msg) {
  if (!msg.twin && ["uart", "save-file", "dgi", "button"].includes(msg.type)) msg.twin = selected;
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function setStatus(state, text) {
  const el = $("status");
  el.className = `status ${state}`;
  el.textContent = text;
}

// A board's stage: its picture plus room beside it for plugged Clicks
function view(tv) {
  const b = tv.board;
  return b.view_mm || { origin: b.origin_mm, size: b.size_mm };
}

// Board millimetres (origin bottom-left) to percentages of the stage
function pos(tv, atMm) {
  const { origin: [x0, y0], size: [w, h] } = view(tv);
  return [((atMm[0] - x0) / w) * 100, ((y0 - atMm[1]) / h) * 100];
}

// A box of @sizeMm centred on @atMm, in stage percentages
function place(tv, el, atMm, sizeMm) {
  const [x, y] = pos(tv, atMm), [w, h] = view(tv).size;
  el.style.left = `${x}%`;
  el.style.top = `${y}%`;
  el.style.width = `${(sizeMm[0] / w) * 100}%`;
  el.style.height = `${(sizeMm[1] / h) * 100}%`;
}

function pinRef(pin) {
  return { group: pin[1].toLowerCase(), bit: +pin.slice(2) };
}

// -- a board on the workspace --------------------------------------------------

class TwinView {
  constructor(t) {
    this.key = t.key;
    this.el = document.createElement("div");
    this.el.className = "board-inst";
    this.el.dataset.twin = t.key;
    this.el.innerHTML = `
      <div class="board-label" title="Drag to move the board; click to select it">
        <i class="dot"></i><b></b><span class="st"></span>
        <span class="flt" hidden title="Faults injected into this board (side panel)"></span>
        <button class="board-off" title="Take this board off the bench">×</button>
      </div>
      <img class="board-img" alt="Board" draggable="false">
      <div class="overlays"></div>`;
    this.img = this.el.querySelector(".board-img");
    this.overlays = this.el.querySelector(".overlays");
    this.leds = [];
    this.clicks = {};
    this.wired = {};
    this.levels = {};
    this.pinsNow = {};
    this.clickState = {};
    this.uart = "";
    this.status = { state: "idle", text: "starting" };
    this.files = null;
    this.dgiinfo = null;
    this.faults = [];
    this.faultError = "";
    $("world").appendChild(this.el);
    this.labelEvents();
    this.dropEvents();
    this.el.addEventListener("click", (e) => {
      if (e.target.closest(".button, .click-btn, .click-stick, .board-label")) return;
      select(this.key);
    });
    this.update(t);
  }

  update(t) {
    const rebuild = !this.board || this.board.id !== t.board.id;
    this.board = t.board;
    this.spiHosts = t.spi_hosts || [];
    this.engine = t.engine || "qemu";
    this.engines = t.engines || ["qemu"];
    this.renodeClicks = t.renode_clicks || [];
    // What it runs on now and, when that is not the engine chosen, why;
    // what the running engine said it cannot do
    this.engineChoice = t.engine_choice || "auto";
    this.engineDefault = t.engine_default || "qemu";
    this.engineRunning = t.engine_running || null;
    this.engineReason = t.engine_reason || "";
    this.revisions = t.revisions || {};
    this.revisionChoice = t.revision_choice ?? null;
    this.revisionDefault = t.revision_default ?? null;
    this.revisionRunning = t.revision_running ?? null;
    this.unsupported = t.unsupported || [];
    this.at = t.at;
    this.chipSetup = t.chip_setup || {};
    this.el.style.left = `${this.at[0] * Workspace.PX}px`;
    this.el.style.top = `${this.at[1] * Workspace.PX}px`;
    if (rebuild && !Panels.isDock) buildBoard(this);
    this.label();
  }

  label() {
    const n = Object.keys(twins).length;
    this.el.querySelector(".board-label b").textContent =
      `${n > 1 ? `${this.key} · ` : ""}${this.board.name.replace(/\s*\(.*$/, "")}`;
    this.el.querySelector(".board-label .st").textContent =
      this.status.state === "running" ? this.status.elf || "" : this.status.text || this.status.error || "";
    this.el.classList.toggle("running", this.status.state === "running");
    this.el.classList.toggle("selected", this.key === selected && n > 1);
    const flt = this.el.querySelector(".board-label .flt");
    flt.hidden = !this.faults.length;
    flt.textContent = `⚡ ${this.faults.length} fault${this.faults.length > 1 ? "s" : ""}`;
  }

  // The title bar: drag moves the board; × takes it off
  labelEvents() {
    const bar = this.el.querySelector(".board-label");
    let drag = null;
    bar.querySelector(".board-off").addEventListener("click", (e) => {
      e.stopPropagation();
      ask(`Take the ${this.board.name} off the bench? Its Clicks come off; the parts stay.`,
          "Take it off").then((yes) => { if (yes) send({ type: "remove-board", twin: this.key }); });
    });
    bar.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.target.closest(".board-off")) return;
      e.stopPropagation();
      try { bar.setPointerCapture(e.pointerId); } catch (_) { /* synthetic */ }
      drag = { x: e.clientX, y: e.clientY, at: [...this.at], moved: false };
    });
    bar.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const k = Workspace.unit();
      const dx = (e.clientX - drag.x) * k, dy = (e.clientY - drag.y) * k;
      if (!drag.moved && Math.hypot(dx, dy) < 1) return;
      drag.moved = true;
      this.at = [drag.at[0] + dx, drag.at[1] + dy];
      this.el.style.left = `${this.at[0] * Workspace.PX}px`;
      this.el.style.top = `${this.at[1] * Workspace.PX}px`;
    });
    const end = () => {
      if (!drag) return;
      if (drag.moved) {
        send({ type: "move-board", twin: this.key,
               at: [Math.round(this.at[0] * 10) / 10, Math.round(this.at[1] * 10) / 10] });
      } else {
        select(this.key);
      }
      drag = null;
    };
    bar.addEventListener("pointerup", end);
    bar.addEventListener("pointercancel", end);
  }

  // An ELF dropped on the board runs on it
  dropEvents() {
    this.el.addEventListener("dragover", (e) => {
      if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) {
        e.preventDefault();
        this.el.classList.add("drop-over");
      }
    });
    this.el.addEventListener("dragleave", () => this.el.classList.remove("drop-over"));
    this.el.addEventListener("drop", (e) => {
      e.preventDefault();
      this.el.classList.remove("drop-over");
      if (e.dataTransfer.files[0]) { select(this.key); upload(e.dataTransfer.files[0], this.key); }
    });
  }

  remove() {
    this.el.remove();
    for (const s of document.querySelectorAll(`.ext-stack[data-owner="${this.key}"]`)) s.remove();
  }
}

function buildBoard(tv) {
  const b = tv.board, v = view(tv);
  tv.el.classList.toggle("bare-chip", b.kind === "chip");
  tv.img.src = `/board/${b.image}?board=${b.id}`;   // per board: no stale cache
  tv.el.style.width = `${v.size[0] * Workspace.PX}px`;
  tv.el.style.height = `${v.size[1] * Workspace.PX}px`;
  place(tv, tv.img, [b.origin_mm[0] + b.size_mm[0] / 2,
                     b.origin_mm[1] - b.size_mm[1] / 2], b.size_mm);
  const layer = tv.overlays;
  layer.textContent = "";
  tv.leds = b.leds.map((led) => {
    const el = document.createElement("div");
    place(tv, el, led.at_mm, [5.3, 5.3]);
    el.className = "led";
    el.style.background = `radial-gradient(circle, #fff 0 12%, ${led.color} 22%, ${led.color}66 45%, transparent 70%)`;
    el.title = `${led.id} (${led.pin})`;
    layer.appendChild(el);
    return { ...led, el, ...pinRef(led.pin) };
  });
  for (const btn of b.buttons) {
    const el = document.createElement("div");
    place(tv, el, btn.at_mm, btn.size_mm);
    el.className = "button";
    el.innerHTML = `<span class="tag">${btn.id}</span>`;
    const press = (down) => {
      el.classList.toggle("down", down);
      send({ type: "button", twin: tv.key, id: btn.action, pressed: down });
    };
    el.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      try { el.setPointerCapture(e.pointerId); } catch (_) { /* synthetic */ }
      press(true);
    });
    el.addEventListener("pointerup", () => press(false));
    el.addEventListener("pointercancel", () => press(false));
    layer.appendChild(el);
  }
  buildParts(tv);
  for (const h of b.headers.filter((x) => x.slot)) {
    const art = document.createElement("div");
    art.className = "ext-stack";
    art.dataset.slot = h.slot;
    layer.appendChild(art);
  }
}

// The board's own parts (board.json "parts"): a display panel, NeoPixels
// and an IMU to tilt, drawn like their Click counterparts; their state
// comes under "<part>.<property>" in the polled properties
function buildParts(tv) {
  const layer = tv.overlays;
  for (const part of tv.board.parts || []) {
    const d = part.display;
    if (d && d.type === "panel") {
      const cv = document.createElement("canvas");
      cv.className = "click-panel";
      cv.width = d.width;
      cv.height = d.height;
      cv.dataset.prop = `${part.id}.${d.property}`;
      cv.title = part.name || part.id;
      place(tv, cv, d.at_mm, d.size_mm);
      cv.style.transform = "translate(-50%, -50%)";
      layer.appendChild(cv);
    }
    const px = part.pixels;
    if (px) {
      px.at_mm.forEach((at, i) => {
        const el = document.createElement("div");
        el.className = "pixel";
        el.dataset.prop = `${part.id}.${px.property}`;
        el.dataset.index = i;
        el.title = `${part.name || part.id} #${i}`;
        place(tv, el, at, [px.size_mm, px.size_mm]);
        layer.appendChild(el);
      });
    }
    const au = part.audio;
    if (au) {
      // A speaker: the DAC's waveform played in the browser
      const el = document.createElement("div");
      el.className = "click-sound board-sound";
      el.dataset.prop = `${part.id}.${au.property}`;
      el.title = `${part.name || part.id} (click to mute or unmute)`;
      el.innerHTML = "<i></i><i></i><span></span>";
      el.addEventListener("click", () => {
        muted = !muted;
        updateClickParts(tv);
      });
      place(tv, el, au.at_mm, [au.size_mm, au.size_mm]);
      el.style.transform = "translate(-50%, -50%)";
      layer.appendChild(el);
    }
    for (const st of part.sticks || []) {
      const el = makeStick(tv.key, { part: part.id }, st, tv.img);
      place(tv, el, st.at_mm, [st.size_mm, st.size_mm]);
      el.style.transform = "translate(-50%, -50%)";
      el.classList.add("board-stick");
      layer.appendChild(el);
    }
  }
}

// Draw a plugged Click from its rendered top side, on @frame (a board, or
// WIRED_FRAME for one wired on the bench). On a header that needs an
// adapter, the adapter's socket sits on the header and the Click on the
// adapter's mikroBUS socket (rotated as the adapter holds it); a header
// that is a mikroBUS socket itself (a Curiosity Nano Base) gives "socket"
// (where the Click's header centre goes, rotation); otherwise the Click is
// centred on click_at_mm. LEDs and signal pins are overlays. h.twin: the
// board it talks to.
function drawClick(frame, stack, h, id, def) {
  if (stack.dataset.click === (id || "")) return;
  stack.dataset.click = id || "";
  stack.textContent = "";
  if (!def || !def.image) return;
  const ad = h.adapter && adapters[h.adapter];
  let at = h.click_at_mm, rot = 0, socket = h.socket, dx = 0, dy = 0;
  if (ad) {
    dx = h.at_mm[0] - ad.header_at_mm[0];
    dy = h.at_mm[1] - ad.header_at_mm[1];
    const img = document.createElement("img");
    img.className = "adapter-board";
    img.src = `/adapters/${ad.image}`;
    img.alt = img.title = `${ad.name} (${ad.part}) on ${h.id}`;
    place(frame, img, [ad.origin_mm[0] + ad.size_mm[0] / 2 + dx,
                       ad.origin_mm[1] - ad.size_mm[1] / 2 + dy], ad.size_mm);
    stack.appendChild(img);
    socket = ad.socket;
  }
  if (socket) {
    rot = socket.rotation;
    // The socket holds the Click's header centre; the image centre is
    // off it by the Click's own geometry, turned with the Click
    const hc = def.header_center_mm || [11.43, 8.89];
    const ox = def.origin_mm[0] + def.size_mm[0] / 2 - hc[0];
    const oy = def.origin_mm[1] - def.size_mm[1] / 2 - hc[1];
    const r = (rot * Math.PI) / 180;
    at = [socket.at_mm[0] + dx + ox * Math.cos(r) + oy * Math.sin(r),
          socket.at_mm[1] + dy - ox * Math.sin(r) + oy * Math.cos(r)];
  }
  const art = document.createElement("div");
  art.className = "click-board";
  stack.appendChild(art);
  const [ox, oy] = def.origin_mm, [w, hh] = def.size_mm;
  place(frame, art, at, def.size_mm);
  art.style.transform = `translate(-50%, -50%) rotate(${rot}deg)`;
  art.title = `${def.name} on ${h.id}`;
  const img = document.createElement("img");
  img.src = `/clicks/${def.image}`;
  img.alt = def.name;
  img.draggable = false;
  art.appendChild(img);
  art.dataset.slot = h.slot;
  if (!stack.classList.contains("wired")) {
    // On a board's socket: a component of the project, selected here as
    // in Circuit and PCB ("slot:<board>/<slot>")
    art.dataset.plugged = `${h.twin}/${h.slot}`;
    art.addEventListener("click", (e) => {
      if (e.target.closest(".click-btn, .click-stick, button, input")) return;
      e.stopPropagation();
      if (typeof Studio !== "undefined") Studio.selectSource(`slot:${h.twin}/${h.slot}`);
    });
  }
  const put = (el, mm, d, dh) => {
    el.style.left = `${((mm[0] - ox) / w) * 100}%`;
    el.style.top = `${((oy - mm[1]) / hh) * 100}%`;
    el.style.width = `${(d / w) * 100}%`;
    if (dh) el.style.height = `${(dh / hh) * 100}%`;
    art.appendChild(el);
  };
  for (const led of def.leds || []) {
    const el = document.createElement("div");
    el.className = led.pin ? "click-led pinned" : "click-led";
    el.style.background = `radial-gradient(circle, #fff 0 12%, ${led.color} 25%, ${led.color}55 48%, transparent 70%)`;
    el.title = led.id;
    if (led.pin) {
      el.dataset.pin = clickPin(h, led.pin);
      el.dataset.activeLow = led.active_low ? "1" : "";
    }
    put(el, led.at_mm, led.size_mm || 3.2);
  }
  // Buttons on the Click: held while the pointer is down
  for (const btn of def.buttons || []) {
    const el = document.createElement("div");
    el.className = "click-btn";
    el.title = `${btn.id} (hold to keep it pressed)`;
    const press = (down) => {
      el.classList.toggle("down", down);
      send({ type: "control", twin: h.twin, slot: h.slot, id: btn.id, value: down ? 1 : 0 });
    };
    el.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      try { el.setPointerCapture(e.pointerId); } catch (_) { /* synthetic */ }
      press(true);
    });
    el.addEventListener("pointerup", () => press(false));
    el.addEventListener("pointercancel", () => press(false));
    put(el, btn.at_mm, btn.size_mm[0], btn.size_mm[1]);
  }
  // Relays: their state follows the driving pin
  for (const rel of def.relays || []) {
    const el = document.createElement("div");
    el.className = "click-relay";
    el.dataset.pin = clickPin(h, rel.pin);
    el.innerHTML = `<span>${rel.id}</span><b>ON</b>`;
    el.title = `${rel.id} (${el.dataset.pin})`;
    put(el, rel.at_mm, rel.size_mm[0], rel.size_mm[1]);
  }
  // A seven-segment display: digits from a register of the Click's device
  if (def.display && def.display.type === "7seg") {
    const polys = segPolys();
    for (const d of def.display.digits) {
      const el = document.createElement("div");
      el.className = "click-7seg";
      el.dataset.shift = d.shift;
      el.dataset.prop = `${h.slot}.${def.display.property}`;
      el.dataset.enable = clickPin(h, def.display.enable_pin);
      el.style.setProperty("--seg", def.display.color);
      const segs = Object.entries(def.display.segments).map(([name, bit]) =>
        name === "dp"
          ? `<circle data-bit="${bit}" cx="9.6" cy="14.6" r=".65"/>`
          : `<polygon data-bit="${bit}" points="${polys[name].map((p) => p.join(",")).join(" ")}"/>`);
      el.innerHTML = `<svg viewBox="0 0 10.6 16" preserveAspectRatio="none">${segs.join("")}</svg>`;
      put(el, d.at_mm, d.size_mm[0], d.size_mm[1]);
    }
  }
  // An LED matrix: digit d of the display property ("d0 d1 ... d7", hex
  // bytes) lights column col_digits.indexOf(d), bit row_bits[r] row r
  if (def.display && def.display.type === "matrix") {
    const m = def.display;
    m.rows_mm.forEach((y, r) => m.cols_mm.forEach((x, c) => {
      const el = document.createElement("div");
      el.className = "click-dot";
      el.dataset.prop = `${h.slot}.${m.property}`;
      el.dataset.digit = m.col_digits[c];
      el.dataset.bit = m.row_bits[r];
      el.style.setProperty("--seg", m.color);
      put(el, [x - m.size_mm[0] / 2, y + m.size_mm[1] / 2], m.size_mm[0],
          m.size_mm[1]);
    }));
  }
  // LEDs driven by bits of a polled property (the Rotary Click's ring on
  // two 74HC595: "outputs" bit n is LED n+1)
  if (def.display && def.display.type === "bits") {
    for (const led of def.display.leds) {
      const el = document.createElement("div");
      el.className = "click-led pinned bits";
      el.style.background = `radial-gradient(circle, #fff 0 12%, ${def.display.color} 25%, ${def.display.color}55 48%, transparent 70%)`;
      el.title = led.id || `bit ${led.bit}`;
      el.dataset.prop = `${h.slot}.${def.display.property}`;
      el.dataset.bit = led.bit;
      put(el, led.at_mm, def.display.size_mm || 3.2);
    }
  }
  // A display panel (OLED C's SSD1351, later TFTs): the controller's
  // "frame" (base64 RGB565, rows top to bottom) on a canvas over the glass;
  // "rotate_deg" turns it counter-clockwise on the Click about its centre
  // (the LCD mini's display, lying turned on the Click)
  if (def.display && def.display.type === "panel") {
    const d = def.display, cv = document.createElement("canvas");
    cv.className = "click-panel";
    cv.width = d.width;
    cv.height = d.height;
    cv.dataset.prop = `${h.slot}.${d.property}`;
    put(cv, [d.at_mm[0] - d.size_mm[0] / 2, d.at_mm[1] + d.size_mm[1] / 2],
        d.size_mm[0], d.size_mm[1]);
    if (d.rotate_deg) cv.style.transform = `rotate(${-d.rotate_deg}deg)`;
  }
  // A colour sensor: the light it sees, from its controls, over the sensor
  if (def.display && def.display.type === "swatch") {
    const d = def.display, el = document.createElement("div");
    el.className = "click-swatch";
    el.dataset.slot = h.slot;
    put(el, [d.at_mm[0] - d.size_mm / 2, d.at_mm[1] + d.size_mm / 2],
        d.size_mm, d.size_mm);
  }
  // A fan on the Click's terminals: turns with its rpm property (drawn
  // at a tenth of the speed, which a screen can show), the rpm under it
  // A DC motor (type "motor"): its end with the shaft's disc, turning
  // either way by the signed rpm
  if (def.display && (def.display.type === "fan" || def.display.type === "motor")) {
    const d = def.display, el = document.createElement("div");
    el.className = "click-fan";
    el.dataset.prop = `${h.slot}.${d.property}`;
    const blades = [0, 72, 144, 216, 288].map((a) =>
      `<path transform="rotate(${a} 50 50)" d="M50 50 C44 30 46 12 58 8 C70 12 66 34 50 50Z"/>`).join("");
    el.innerHTML = d.type === "fan"
      ? `<svg viewBox="0 0 100 100"><rect x="2" y="2" width="96" height="96" rx="10" ` +
        `fill="#1b1d22" stroke="#555" stroke-width="2"/><circle cx="50" cy="50" r="46" fill="#0d0e11"/>` +
        `<g class="rotor" fill="#3a3f48" stroke="#6b7280" stroke-width="1">${blades}` +
        `<circle cx="50" cy="50" r="11" fill="#22252b"/></g></svg><span></span>`
      : `<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="#b8bec6" stroke="#6b7280" ` +
        `stroke-width="2"/><circle cx="50" cy="50" r="40" fill="#9aa1aa"/>` +
        `<rect x="12" y="44" width="10" height="12" fill="#c58b2b"/><rect x="78" y="44" width="10" ` +
        `height="12" fill="#c58b2b"/><g class="rotor"><circle cx="50" cy="50" r="24" fill="#e7c25a" ` +
        `stroke="#8a6d1f" stroke-width="2"/><rect x="47" y="28" width="6" height="22" fill="#5b4510"/>` +
        `<circle cx="50" cy="50" r="5" fill="#d9dde2" stroke="#555"/></g></svg><span></span>`;
    put(el, [d.at_mm[0] - d.size_mm / 2, d.at_mm[1] + d.size_mm / 2],
        d.size_mm, d.size_mm);
    spinFans();
  }
  // Servos on a PWM Click's headers: each horn at its channel's angle
  // (the polled "angles", -1: no pulse, the servo limp and dim)
  if (def.display && def.display.type === "servos") {
    const d = def.display;
    for (const sv of d.servos) {
      const el = document.createElement("div");
      el.className = "click-servo";
      el.dataset.prop = `${h.slot}.${d.property}`;
      el.dataset.ch = sv.ch;
      el.innerHTML = `<svg viewBox="0 0 100 100"><rect x="20" y="8" width="60" height="84" rx="6" ` +
        `fill="#1f3b73" stroke="#0e1d3a" stroke-width="2"/><circle cx="50" cy="34" r="14" fill="#e8e8e8"/>` +
        `<g class="horn"><path d="M44 34 L47 4 L53 4 L56 34 Z" fill="#f4f4f4" stroke="#888" ` +
        `stroke-width="1.5"/><circle cx="50" cy="34" r="8" fill="#f4f4f4" stroke="#888" stroke-width="1.5"/>` +
        `<circle cx="50" cy="34" r="2.5" fill="#666"/></g></svg><span>S${sv.ch + 1}</span>`;
      put(el, [sv.at_mm[0] - d.size_mm / 2, sv.at_mm[1] + d.size_mm / 2],
          d.size_mm, d.size_mm);
    }
  }
  // Sticks: a joystick knob to drag (springs back; hold still to push
  // it), or, in "tilt" mode, which way the Click leans (stays put;
  // double-click levels it)
  art.dataset.rot = rot;
  for (const st of def.sticks || []) {
    put(makeStick(h.twin, { slot: h.slot }, st, art), [st.at_mm[0] - st.size_mm / 2,
                                                       st.at_mm[1] + st.size_mm / 2],
        st.size_mm, st.size_mm);
  }
  // A text readout (RTC 6's time): a polled string property. It is the
  // twin's, not printed on the Click, so it stays upright on a turned Click
  if (def.display && def.display.type === "text") {
    const d = def.display, el = document.createElement("div");
    el.className = "click-text";
    el.dataset.prop = `${h.slot}.${d.property}`;
    el.innerHTML = `<svg viewBox="0 0 ${d.size_mm[0]} ${d.size_mm[1]}"><text x="${d.size_mm[0] / 2}" ` +
      `y="${d.size_mm[1] * 0.72}" font-size="${d.size_mm[1] * 0.78}" fill="${d.color || "#9fe8ff"}" ` +
      `text-anchor="middle" textLength="${d.size_mm[0] * 0.92}" lengthAdjust="spacingAndGlyphs"></text></svg>`;
    put(el, [d.at_mm[0] - d.size_mm[0] / 2, d.at_mm[1] + d.size_mm[1] / 2],
        d.size_mm[0], d.size_mm[1]);
    if (rot) el.style.transform = `rotate(${-rot}deg)`;
  }
  // A buzzer: its tone follows the Click's frequency property
  if (def.sound) {
    const el = document.createElement("div");
    el.className = "click-sound";
    el.dataset.slot = `${h.twin}.${h.slot}`;
    el.dataset.prop = `${h.slot}.${def.sound.property}`;
    el.dataset.duty = `${h.slot}.${def.sound.duty_property}`;
    el.title = "Buzzer (click to mute or unmute)";
    el.innerHTML = "<i></i><i></i><span></span>";
    el.addEventListener("click", () => {
      muted = !muted;
      for (const tv of Object.values(twins)) updateClickParts(tv);
    });
    put(el, [def.sound.at_mm[0] - def.sound.size_mm / 2,
             def.sound.at_mm[1] + def.sound.size_mm / 2],
        def.sound.size_mm, def.sound.size_mm);
  }
  for (const sig of def.signals) {
    if (!sig.at_mm) continue;
    const el = document.createElement("div");
    el.className = "click-pin";
    el.dataset.pin = clickPin(h, sig.pin);
    el.dataset.activeLow = sig.active_low ? "1" : "";
    el.title = `${sig.id} (${el.dataset.pin})`;
    put(el, sig.at_mm, 2.6);
  }
  const tv = twins[h.twin];
  if (tv) updateClickParts(tv);
}

// Turn every fan on the page by its rpm while any is shown
let fanFrame = 0, fanLast = 0;
function spinFans() {
  if (fanFrame) return;
  const step = (t) => {
    const fans = document.querySelectorAll(".click-fan");
    if (!fans.length) { fanFrame = 0; return; }
    const dt = fanLast ? Math.min(0.1, (t - fanLast) / 1000) : 0;
    fanLast = t;
    for (const el of fans) {
      const a = (Number(el.dataset.angle || 0) +
                 Number(el.dataset.rpm || 0) / 60 * 360 * dt / 10) % 360;
      el.dataset.angle = a;
      el.querySelector(".rotor").setAttribute("transform", `rotate(${a.toFixed(1)} 50 50)`);
    }
    fanFrame = requestAnimationFrame(step);
  };
  fanFrame = requestAnimationFrame(step);
}

// -- Click boards: on a header, or wired on the bench ---------------------------

// A Click wired on the bench as a header: its pins are the pads its
// wires reach (drawClick and the rows read them like a slot's)
function wiredHeader(pid, w) {
  w = w || { pins: {} };
  return { slot: pid, id: pid, mikrobus: w.pins, int_pin: w.pins.int, twin: w.twin };
}

// Every wired Click, whichever board it is on
function allWired() {
  const out = {};
  for (const tv of Object.values(twins)) Object.assign(out, tv.wired);
  return out;
}

// Draw the Clicks on the bench (bench.js parts of type "click") under
// their pins: the picture once per Click and turn, moved with the part
function drawWired(parts) {
  const layer = $("wired-layer"), keep = new Set(), wired = allWired();
  for (const p of parts.filter((x) => x.type === "click" && catalog[x.click])) {
    keep.add(p.id);
    let stack = layer.querySelector(`.ext-stack[data-wired="${p.id}"]`);
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "ext-stack wired";
      stack.dataset.wired = p.id;
      layer.appendChild(stack);
    }
    const w = wired[p.id];
    const key = `${p.click}:${p.rot || 0}:${JSON.stringify(w || {})}`;
    if (stack.dataset.key !== key) {
      stack.dataset.key = key;
      stack.dataset.click = "";
      stack.dataset.owner = (w && w.twin) || "";
      // The header centre at the layer's (0, 0); the stack moves with it
      const h = { ...wiredHeader(p.id, w), socket: { at_mm: [0, 0], rotation: p.rot || 0 } };
      drawClick(WIRED_FRAME, stack, h, p.click, catalog[p.click]);
      stack.classList.toggle("unplugged", !(w && w.plugged));
    }
    stack.style.transform = `translate(${p.x * Workspace.PX}px, ${p.y * Workspace.PX}px)`;
  }
  for (const s of layer.querySelectorAll(".ext-stack[data-wired]")) {
    if (!keep.has(s.dataset.wired)) s.remove();
  }
}

// The Clicks of a board: their pictures on its headers, and the side
// panel's rows if it is the selected board
function showClicks(tv, msg) {
  tv.clicks = msg.clicks || {};
  tv.wired = msg.wired || {};
  for (const h of (Panels.isDock ? [] : tv.board.headers.filter((x) => x.slot))) {
    const c = tv.clicks[h.slot], def = c && catalog[c.id];
    const art = tv.overlays.querySelector(`.ext-stack[data-slot="${h.slot}"]`);
    drawClick(tv, art, { ...h, twin: tv.key }, c && c.id, def);
  }
  if (tv.key === selected) clickRows(tv);
  showSignals(tv, tv.levels);
}

// One row per extension header and per wired Click of @tv: the plugged
// Click (from the palette; × takes it off), its controls (live) and
// signals (from the pad it drives)
function clickRows(tv) {
  const box = $("clicks"), heads = tv.board.headers.filter((x) => x.slot);
  const rows = [...heads.map((h) => [{ ...h, twin: tv.key }, tv.clicks[h.slot], false]),
                ...Object.entries(tv.wired).map(([pid, w]) => [wiredHeader(pid, w), w, true])];
  $("clicks-head").hidden = !rows.length;
  $("clicks-where").textContent = heads.length ? `mikroBUS on ${heads.map((h) => h.id).join("/")}` : "";
  const keys = new Set(rows.map(([h]) => h.slot));
  for (const r of box.querySelectorAll(".slot")) {
    if (!keys.has(r.dataset.slot) || r.dataset.twin !== tv.key) r.remove();
  }
  for (const [h, c, isWired] of rows) {
    let row = box.querySelector(`.slot[data-slot="${h.slot}"]`);
    if (!row) {
      row = document.createElement("div");
      row.className = isWired ? "slot wired" : "slot";
      row.dataset.slot = h.slot;
      row.dataset.twin = tv.key;
      const head = document.createElement("div");
      head.className = "slot-head";
      head.innerHTML = `<b>${h.id}</b><span class="slot-click"></span>`;
      // A product design's circuit is parts on the bench, not a Click to
      // take off
      if (!(c && c.circuit)) {
        const off = document.createElement("button");
        off.className = "slot-off";
        off.title = isWired ? `Take ${h.slot} off the bench` : `Take the Click off ${h.id}`;
        off.textContent = "×";
        off.addEventListener("click", () => {
          if (isWired) Bench.removePart(h.slot);
          else send({ type: "click", twin: tv.key, slot: h.slot, click: null });
        });
        head.appendChild(off);
      }
      const body = document.createElement("div");
      body.className = "slot-body";
      row.append(head, body);
      box.appendChild(row);
    }
    const def = c && catalog[c.id], body = row.querySelector(".slot-body");
    row.querySelector(".slot-click").textContent = def
      ? c.circuit ? `${def.name}'s circuit${c.plugged ? " · on its pads" : " · not connected"}`
      : `${def.name}${isWired ? (c.plugged ? " · wired" : " · not connected") : ""}`
      : "empty: drag a Click here from the palette";
    row.classList.toggle("empty", !def);
    if (!def) { body.textContent = ""; body.dataset.click = ""; continue; }
    if (body.dataset.click !== c.id) {
      body.dataset.click = c.id;
      body.innerHTML = `<div class="click-desc">${def.chip} · ${def.bus} · ${def.description}</div>`;
      if (c.circuit) circuitView(body, h, def);
      for (const ctl of def.controls) {
        const r = document.createElement("label");
        r.className = "control";
        r.innerHTML = `<span>${ctl.label}</span>
          <input type="range" min="${ctl.min}" max="${ctl.max}" step="${ctl.step}">
          <output></output>`;
        const range = r.querySelector("input");
        range.dataset.id = ctl.id;
        range.addEventListener("input", () => {
          r.querySelector("output").textContent = `${(+range.value).toFixed(2)} ${ctl.unit}`;
          send({ type: "control", twin: h.twin, slot: h.slot, id: ctl.id, value: +range.value });
        });
        body.appendChild(r);
      }
      // A BLE module's phone: link toggles, a line to send, what it sent
      for (const tg of def.toggles || []) {
        const r = document.createElement("label");
        r.className = "control toggle";
        r.innerHTML = `<span>${tg.label}</span><input type="checkbox">`;
        const cb = r.querySelector("input");
        cb.dataset.prop = `${h.slot}.${tg.property}`;
        cb.addEventListener("change", () =>
          send({ type: "control", twin: h.twin, slot: h.slot, id: tg.id, value: cb.checked ? 1 : 0 }));
        body.appendChild(r);
      }
      for (const inp of def.inputs || []) {
        const f = document.createElement("form");
        f.className = "click-input";
        f.innerHTML = `<input placeholder="${inp.label}" autocomplete="off"><button>Send</button>`;
        f.addEventListener("submit", (e) => {
          e.preventDefault();
          const field = f.querySelector("input");
          send({ type: "click-text", twin: h.twin, slot: h.slot, id: inp.id,
                 text: field.value + (inp.suffix || "") });
          field.value = "";
        });
        body.appendChild(f);
      }
      for (const mon of def.monitors || []) {
        const m = document.createElement("div");
        m.className = "click-monitor";
        m.innerHTML = `<small>${mon.label}</small><pre></pre>`;
        m.querySelector("pre").dataset.prop = `${h.slot}.${mon.property}`;
        body.appendChild(m);
      }
      for (const sig of def.signals) {
        const s = document.createElement("div");
        s.className = "signal";
        s.dataset.pin = clickPin(h, sig.pin);
        s.dataset.activeLow = sig.active_low ? "1" : "";
        s.innerHTML = `<i></i>${sig.id} <small>(${s.dataset.pin})</small>`;
        body.appendChild(s);
      }
    }
    for (const range of body.querySelectorAll("input[type=range]")) {
      const ctl = def.controls.find((x) => x.id === range.dataset.id);
      const v = c.values[ctl.id];
      if (document.activeElement !== range) range.value = v;
      range.parentElement.querySelector("output").textContent = `${(+v).toFixed(2)} ${ctl.unit}`;
    }
    // A colour sensor's swatch: its controls' colour, on its picture
    const d = def.display;
    const where = isWired ? document.querySelector(`.ext-stack[data-wired="${h.slot}"]`)
      : tv.overlays.querySelector(`.ext-stack[data-slot="${h.slot}"]`);
    const sw = where && where.querySelector(".click-swatch");
    if (sw && d) {
      const [r, g, b] = d.controls.map((id) => Math.round(+c.values[id] || 0));
      const lit = Math.min(1, (+c.values[d.brightness] || 0) / d.full);
      sw.style.background = `rgb(${r}, ${g}, ${b})`;
      sw.style.opacity = 0.25 + 0.75 * lit;
      sw.style.boxShadow = `0 0 ${(4 + 10 * lit).toFixed(1)}px rgb(${r}, ${g}, ${b})`;
    }
  }
}

// A product design has no Click board to draw on: what the Click showed
// (its display, its LEDs) and its push buttons go in its row of the side
// panel, fed by the same properties of the same model
function circuitView(body, h, def) {
  const view = document.createElement("div");
  view.className = "circuit-view";
  const d = def.display;
  if (d && d.type === "panel") {
    const cv = document.createElement("canvas");
    cv.className = "click-panel";
    cv.width = d.width;
    cv.height = d.height;
    cv.dataset.prop = `${h.slot}.${d.property}`;
    view.appendChild(cv);
  }
  if (d && d.type === "bits") {
    const bits = document.createElement("div");
    bits.className = "circuit-bits";
    for (const led of d.leds) {
      const el = document.createElement("div");
      el.className = "click-led pinned bits";
      el.style.background = d.color;
      el.title = led.id || `bit ${led.bit}`;
      el.dataset.prop = `${h.slot}.${d.property}`;
      el.dataset.bit = led.bit;
      bits.appendChild(el);
    }
    view.appendChild(bits);
  }
  for (const btn of def.buttons || []) {
    const b = document.createElement("button");
    b.textContent = btn.id;
    const hold = (down) => send({ type: "control", twin: h.twin, slot: h.slot, id: btn.id, value: down ? 1 : 0 });
    b.addEventListener("pointerdown", () => hold(true));
    for (const up of ["pointerup", "pointerleave"]) b.addEventListener(up, () => hold(false));
    view.appendChild(b);
  }
  if (view.children.length) body.appendChild(view);
}

// Elements of @tv's: on the board, its wired Clicks on the bench, and the
// side panel's rows when it is selected
function within(tv, selector) {
  const roots = [tv.el, ...document.querySelectorAll(`.ext-stack[data-owner="${tv.key}"]`)];
  if (tv.key === selected) roots.push($("clicks"));
  return roots.flatMap((r) => [...r.querySelectorAll(selector)]);
}

// Pin-driven parts on the Clicks: LEDs, relays, seven-segment digits
function updateClickParts(tv) {
  const state = tv.clickState;
  for (const el of within(tv, ".click-led.pinned:not(.bits)")) {
    const f = pinHigh(tv, el.dataset.pin);
    el.style.opacity = Math.min(1, el.dataset.activeLow ? 1 - f : f);
  }
  for (const el of within(tv, ".click-relay")) {
    const on = pinHigh(tv, el.dataset.pin) > 0.5;
    if (on !== el.classList.contains("on") && el.dataset.seen) tick();
    el.dataset.seen = "1";
    el.classList.toggle("on", on);
  }
  for (const el of within(tv, ".click-dot")) {
    const bytes = String(state[el.dataset.prop] || "").split(" ");
    const v = parseInt(bytes[Number(el.dataset.digit)] || "0", 16) || 0;
    el.classList.toggle("on", ((v >>> Number(el.dataset.bit)) & 1) === 1);
  }
  for (const cb of within(tv, ".control.toggle input")) {
    if (cb.dataset.prop in state) cb.checked = state[cb.dataset.prop] === true;
  }
  for (const pre of within(tv, ".click-monitor pre")) {
    const v = String(state[pre.dataset.prop] ?? "");
    if (pre.textContent !== v) {
      pre.textContent = v;
      pre.scrollTop = pre.scrollHeight;
    }
  }
  for (const el of within(tv, ".click-led.bits")) {
    const v = Number(state[el.dataset.prop] || 0);
    el.style.opacity = ((v >>> Number(el.dataset.bit)) & 1) ? 1 : 0;
  }
  for (const cv of within(tv, ".click-panel")) {
    const frame = state[cv.dataset.prop] || "";
    if (shownFrames.get(cv) === frame) continue;
    shownFrames.set(cv, frame);
    drawPanel(cv, frame);
  }
  // NeoPixels: "RRGGBB RRGGBB ..." per chain, glowing at their colour
  for (const el of within(tv, ".pixel")) {
    const hex = String(state[el.dataset.prop] || "").split(" ")[Number(el.dataset.index)] || "000000";
    if (el.dataset.hex === hex) continue;
    el.dataset.hex = hex;
    const v = parseInt(hex, 16) || 0, r = v >> 16, g = (v >> 8) & 255, bl = v & 255;
    const peak = Math.max(r, g, bl), k = peak ? 255 / peak : 0;
    el.style.background = `radial-gradient(circle, #fff 0 10%, rgb(${r * k},${g * k},${bl * k}) 30%, transparent 72%)`;
    el.style.opacity = peak ? Math.min(1, 0.25 + peak / 160) : 0;
  }
  for (const el of within(tv, ".click-text")) {
    const t = el.querySelector("text"), v = String(state[el.dataset.prop] ?? "");
    if (t.textContent !== v) t.textContent = v;
  }
  // Speakers: each new chunk of the DAC's waveform is queued to play
  for (const el of within(tv, ".board-sound")) {
    const chunk = String(state[el.dataset.prop] || "");
    const seq = chunk.split(" ", 2)[1];
    if (chunk && seq !== el.dataset.seq) {
      el.dataset.seq = seq;
      el.dataset.until = String(performance.now() + 300);
      if (!muted) playPcm(chunk);
    }
    el.classList.toggle("on", performance.now() < Number(el.dataset.until || 0));
    el.classList.toggle("muted", muted);
  }
  const sounding = new Set();
  for (const el of within(tv, ".click-sound:not(.board-sound)")) {
    const hz = Number(state[el.dataset.prop] || 0);
    const duty = Number(state[el.dataset.duty] || 0) / 1000;
    const on = hz >= 20 && hz <= 20000;
    el.classList.toggle("on", on);
    el.classList.toggle("muted", muted);
    el.querySelector("span").textContent = on
      ? (hz >= 1000 ? `${(hz / 1000).toFixed(2)} kHz` : `${hz} Hz`) : "";
    if (on) sounding.add(el.dataset.slot);
    tone(el.dataset.slot, on && !muted ? hz : 0, duty);
  }
  for (const slot of Object.keys(tones)) {
    if (slot.startsWith(`${tv.key}.`) && (!sounding.has(slot) ||
        !document.querySelector(`.click-sound[data-slot="${slot}"]`))) {
      tone(slot, 0, 0);
    }
  }
  for (const el of within(tv, ".click-servo")) {
    const deg = Number(String(state[el.dataset.prop] || "").split(" ")[el.dataset.ch] ?? -1);
    const live = deg >= 0;
    el.classList.toggle("limp", !live);
    if (live) el.querySelector(".horn").style.transform = `rotate(${deg - 90}deg)`;
    el.querySelector("span").textContent = `S${Number(el.dataset.ch) + 1}${live ? ` ${deg}°` : ""}`;
  }
  for (const el of within(tv, ".click-fan")) {
    const rpm = Number(state[el.dataset.prop] || 0);
    el.dataset.rpm = rpm;
    el.querySelector("span").textContent = `${rpm} rpm`;
  }
  for (const el of within(tv, ".click-7seg")) {
    const value = Number(state[el.dataset.prop] || 0);
    const bright = Math.min(1, pinHigh(tv, el.dataset.enable));
    for (const seg of el.querySelectorAll("[data-bit]")) {
      const lit = (value >>> (Number(el.dataset.shift) + Number(seg.dataset.bit))) & 1;
      seg.style.opacity = lit ? Math.max(0.08, bright) : 0.07;
    }
  }
}

// A stick control on a Click (see drawClick) or a board part; @target
// is {slot} or {part}; sends {"type": "stick"} for board @twin
function makeStick(twin, target, st, art) {
  const el = document.createElement("div"), knob = document.createElement("b");
  const tilt = st.mode === "tilt";
  el.className = tilt ? "click-stick tilt" : "click-stick";
  el.title = tilt ? `${st.label || "Tilt"}: drag to lean the Click, double-click to level it`
                  : `${st.label || "Joystick"}: drag to move, hold still to push`;
  el.appendChild(knob);
  let pos = [0, 0], start = null, pressed = false, holdTimer = null, last = 0;
  const show = () => {
    knob.style.left = `${50 + pos[0] * 50}%`;
    knob.style.top = `${50 - pos[1] * 50}%`;
    if (tilt && target.part) {
      // The whole board leans; it is wide, so tilt it gently
      art.style.transform = `translate(-50%, -50%) perspective(160em) ` +
        `rotateY(${pos[0] * 12}deg) rotateX(${pos[1] * 25}deg)`;
    } else if (tilt) {
      const r = Number(art.dataset.rot || 0);
      art.style.transform = `translate(-50%, -50%) rotate(${r}deg) perspective(60em) ` +
        `rotateY(${pos[0] * 30}deg) rotateX(${pos[1] * 30}deg)`;
    }
  };
  const sendPos = (force) => {
    const now = performance.now();
    if (!force && now - last < 30) return;
    last = now;
    send({ type: "stick", twin, ...target, id: st.id, x: pos[0], y: pos[1],
           ...(st.press_property ? { pressed } : {}) });
  };
  // Screen offset from the stick's centre to stick units (-1..1, y up),
  // turned back by the Click's rotation on the board
  const toStick = (e) => {
    const b = el.getBoundingClientRect(), rad = b.width / 2;
    const dx = e.clientX - (b.left + rad), dy = e.clientY - (b.top + rad);
    const r = (Number(art.dataset.rot || 0) * Math.PI) / 180;
    let x = (dx * Math.cos(r) + dy * Math.sin(r)) / rad;
    let y = -(-dx * Math.sin(r) + dy * Math.cos(r)) / rad;
    const m = Math.hypot(x, y);
    if (m > 1) { x /= m; y /= m; }
    return [x, y];
  };
  el.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    try { el.setPointerCapture(e.pointerId); } catch (_) { /* synthetic */ }
    start = [e.clientX, e.clientY];
    el.classList.add("held");
    if (st.press_property) {
      holdTimer = setTimeout(() => { pressed = true; el.classList.add("pushed"); sendPos(true); }, 250);
    }
  });
  el.addEventListener("pointermove", (e) => {
    if (!start || Math.hypot(e.clientX - start[0], e.clientY - start[1]) < 3) return;
    clearTimeout(holdTimer);
    if (pressed) { pressed = false; el.classList.remove("pushed"); }
    pos = toStick(e);
    show();
    sendPos(false);
  });
  const end = () => {
    if (!start) return;
    start = null;
    clearTimeout(holdTimer);
    pressed = false;
    el.classList.remove("held", "pushed");
    if (!tilt) pos = [0, 0];                    // a joystick springs back
    show();
    sendPos(true);
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
  el.addEventListener("dblclick", () => { pos = [0, 0]; show(); sendPos(true); });
  show();
  return el;
}

// RGB565 pixels (base64, two bytes each, high first) onto a canvas
const shownFrames = new WeakMap();
function drawPanel(cv, b64) {
  const ctx = cv.getContext("2d"), img = ctx.createImageData(cv.width, cv.height);
  const n = cv.width * cv.height;
  let bytes = null;
  try { bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)); } catch (_) { /* none */ }
  for (let i = 0; i < n; i++) {
    const v = bytes && bytes.length >= 2 * n ? (bytes[2 * i] << 8) | bytes[2 * i + 1] : 0;
    const r = (v >> 11) & 0x1f, g = (v >> 5) & 0x3f, b = v & 0x1f;
    img.data[4 * i] = (r << 3) | (r >> 2);
    img.data[4 * i + 1] = (g << 2) | (g >> 4);
    img.data[4 * i + 2] = (b << 3) | (b >> 2);
    img.data[4 * i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
}

// Web Audio: browsers start it only after a user gesture on the page
let audio, muted = false;
const tones = {};
function audioCtx() {
  audio = audio || new AudioContext();
  if (audio.state === "suspended") audio.resume();
  return audio;
}
document.addEventListener("pointerdown", () => { try { audioCtx(); } catch (_) { /* no audio */ } });

// A buzzer's tone per "<board>.<slot>": a square wave at @hz (0: silent).
// The level follows the fundamental of a pulse train of duty @duty:
// sin(pi * duty)
function tone(slot, hz, duty) {
  let t = tones[slot];
  if (!hz) {
    if (t) t.gain.gain.setTargetAtTime(0, t.ctx.currentTime, 0.01);
    return;
  }
  try {
    const ctx = audioCtx();
    if (!t) {
      const osc = ctx.createOscillator(), gain = ctx.createGain();
      osc.type = "square";
      gain.gain.value = 0;
      osc.connect(gain).connect(ctx.destination);
      osc.start();
      t = tones[slot] = { ctx, osc, gain };
    }
    t.osc.frequency.setTargetAtTime(hz, ctx.currentTime, 0.005);
    t.gain.gain.setTargetAtTime(0.06 * Math.sin(Math.PI * Math.min(1, duty || 0.5)),
                                ctx.currentTime, 0.01);
  } catch (_) { /* no audio */ }
}

// A chunk of a DAC's waveform, "<rate> <seq> <base64 of signed 16-bit
// little-endian samples>", queued after the previous one. The DC level
// (the DAC idles at mid-scale) is filtered out; a queue that runs more
// than half a second behind starts again.
let pcmNext = 0, pcmDc = 0;
function playPcm(chunk) {
  try {
    const ctx = audioCtx();
    const [rate, , b64] = chunk.split(" ");
    const raw = atob(b64), n = raw.length >> 1;
    if (!n) return;
    const buf = ctx.createBuffer(1, n, Number(rate)), data = buf.getChannelData(0);
    for (let i = 0; i < n; i++) {
      let v = raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8);
      if (v & 0x8000) v -= 0x10000;
      pcmDc += (v - pcmDc) * 0.0005;
      data[i] = Math.max(-1, Math.min(1, (v - pcmDc) / 32768 * 0.5));
    }
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    if (pcmNext < ctx.currentTime || pcmNext > ctx.currentTime + 0.5) {
      pcmNext = ctx.currentTime + 0.08;
    }
    src.start(pcmNext);
    pcmNext += buf.duration;
  } catch (_) { /* no audio */ }
}

// A relay's click, from a short burst of noise
function tick() {
  try {
    audioCtx();
    const n = Math.floor(audio.sampleRate * 0.012);
    const buf = audio.createBuffer(1, n, audio.sampleRate), data = buf.getChannelData(0);
    for (let i = 0; i < n; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / n);
    const src = audio.createBufferSource(), gain = audio.createGain();
    gain.gain.value = 0.25;
    src.buffer = buf;
    src.connect(gain).connect(audio.destination);
    src.start();
  } catch (_) { /* no audio */ }
}

function showSignals(tv, lv) {
  tv.levels = lv;
  updateClickParts(tv);
  for (const s of within(tv, ".signal, .click-pin")) {
    const { group, bit } = pinRef(s.dataset.pin);
    if (!(group in lv)) { s.classList.remove("active"); continue; }
    const high = (lv[group] >>> bit) & 1;
    s.classList.toggle("active", high === (s.dataset.activeLow ? 0 : 1));
  }
}

// Brightness: the fraction of the last frame the LED's pad was driven to
// its "on" level, so a PWM-dimmed LED glows at its duty cycle
function showPins(tv, pins) {
  tv.pinsNow = pins;
  updateClickParts(tv);
  for (const led of tv.leds) {
    const g = pins[led.group];
    const f = g && g[led.bit] ? g[led.bit][led.active_low ? 1 : 0] : 0;
    // Steps (blinking) show at once; PWM levels are smoothed over frames
    led.level = Math.abs(f - (led.level ?? 0)) > 0.6 ? f
              : 0.6 * f + 0.4 * (led.level ?? 0);
    led.el.style.opacity = led.level > 0.01 ? Math.max(0.12, Math.pow(led.level, 0.6)) : 0;
    led.el.classList.toggle("on", f > 0.5);
  }
}

// -- the side panel: the selected board --------------------------------------------

function appendUart(text) {
  const c = $("console");
  const stick = c.scrollTop + c.clientHeight >= c.scrollHeight - 4;
  c.textContent = (c.textContent + text.replace(/\r/g, "")).slice(-20000);
  if (stick) c.scrollTop = c.scrollHeight;
}

// The CIRCUITPY drive (CircuitPython boards): its files, and code.py to
// edit; saving restarts the twin with the new file
function showFiles(msg) {
  if (!msg || !msg.files) return;
  $("file-list").textContent = msg.files.filter((f) => !f.dir)
    .map((f) => `${f.path} (${f.size} B)`).join("\n");
  if (document.activeElement !== $("code-py")) $("code-py").value = msg.code || "";
}

function showStatus(tv) {
  const s = tv.status, name = Object.keys(twins).length > 1 ? `${tv.key}: ` : "";
  if (s.state === "running") {
    setStatus("running", `${name}running ${s.elf}${s.engine === "renode" ? " on Renode"
      : s.engine_reason ? " on pp-qemu" : ""}`);
  }
  else if (s.state === "stopped") setStatus("stopped", `${name}${s.text || `stopped (exit ${s.code})`}`);
  else if (s.state === "error") setStatus("error", `${name}${s.error}`);
  else setStatus("idle", `${name}${s.text || ""}`);
}

// The engine choice, where the board runs on more than QEMU
function showEngine(tv) {
  $("engine-row").hidden = !tv || tv.engines.length < 2;
  $("revision-row").hidden = !tv || tv.engine !== "renode" || !Object.keys(tv.revisions).length;
  if (!tv) return;
  const revisionName = value => Object.entries(tv.revisions).find(([, number]) => number === value)?.[0] ?? String(value);
  const revision = $("silicon-revision");
  const choices = [["auto", `Default (${revisionName(tv.revisionDefault)})`], ...Object.entries(tv.revisions).map(([name, value]) => [String(value), name])];
  revision.replaceChildren(...choices.map(([value, label]) => new Option(label, value)));
  revision.value = tv.revisionChoice === null ? "auto" : String(tv.revisionChoice);
  $("revision-note").textContent = tv.engineRunning === "renode" && tv.revisionRunning !== null
    ? `Running ${revisionName(tv.revisionRunning)} on Renode. Simulation only; match the observed device.`
    : "Simulation only; match the observed device.";
  for (const o of $("engine").options) {
    o.disabled = o.value !== "auto" && !tv.engines.includes(o.value);
    if (o.value === "auto") {
      o.textContent = `Default (${tv.engineDefault === "renode" ? "Renode" : "pp-qemu"})`;
    }
  }
  $("engine").value = tv.engineChoice;
  // What runs it now; why not the one chosen; what the engine said it
  // cannot do (never shown as if it could)
  const notes = [];
  if (tv.engine === "renode" && tv.engineRunning === "qemu" && tv.engineReason) {
    notes.push(`running on pp-qemu: ${tv.engineReason}`);
  } else if (tv.engineRunning === "renode") {
    notes.push("running on Renode");
  }
  if (tv.unsupported.length) notes.push(`not on Renode: ${tv.unsupported.join("; ")}`);
  $("engine-note").textContent = notes.join(". ");
}

$("engine").addEventListener("change", () => {
  const tv = twins[selected];
  if (tv) send({ type: "engine", twin: tv.key, engine: $("engine").value });
});
$("silicon-revision").addEventListener("change", () => {
  const tv = twins[selected];
  if (tv) send({ type: "revision", twin: tv.key, revision: $("silicon-revision").value === "auto" ? null : Number($("silicon-revision").value) });
});

function renderSide() {
  const tv = twins[selected];
  $("drop").classList.toggle("off", !tv);
  showEngine(tv);
  $("clicks").textContent = "";
  $("chip-setup").textContent = "";
  $("chip-setup").hidden = !tv || tv.board.kind !== "chip";
  if (!tv) {
    $("vcom").textContent = "";
    $("hint").innerHTML = "Add a board from the palette (or a template on the bench) to run firmware.";
    $("clicks-head").hidden = true;
    $("files-head").hidden = $("files").hidden = true;
    $("console").textContent = "";
    if (typeof DV !== "undefined") DV.board(null);
    return;
  }
  const b = tv.board, several = Object.keys(twins).length > 1;
  if (b.kind === "chip") renderChipSetup(tv);
  $("vcom").textContent = `${several ? `${tv.key} · ` : ""}${b.vcom || ""}`;
  // The hint names this board's buttons
  const names = b.buttons.map((x) => `<b>${x.id}</b>`);
  $("hint").innerHTML = (several ? `<b>${tv.key}</b> ${b.name}: ` : "") +
    (names.length ? `click ${names.join(" and ")} on the board` +
      ((b.parts || []).some((p) => p.sticks) ? "; drag the stick to tilt it." : ".") : "");
  $("files-head").hidden = $("files").hidden = !b.circuitpython;
  if (b.circuitpython) showFiles(tv.files);
  $("console").textContent = tv.uart.replace(/\r/g, "");
  $("console").scrollTop = $("console").scrollHeight;
  clickRows(tv);
  showSignals(tv, tv.levels);
  renderFaults(tv);
  if (typeof DV !== "undefined") {
    DV.board(b);
    if (tv.dgiinfo) DV.info(tv.dgiinfo);
  }
  showStatus(tv);
  Panels.refresh();
}

function renderChipSetup(tv) {
  const box = $("chip-setup");
  const labels = { vcc_mv: "Supply (mV)", xosc_hz: "External clock (Hz, 0 = absent)",
    xosc32k_hz: "External 32K clock (Hz, 0 = absent)", xosc1_hz: "External clock 1 (Hz, 0 = absent)" };
  const fields = {};
  for (const [key, value] of Object.entries(tv.chipSetup)) {
    const row = document.createElement("label"); row.style.display = "block";
    row.textContent = labels[key] || key;
    const input = document.createElement("input");
    input.type = "number"; input.step = "1"; input.min = "0";
    input.value = value; input.style.width = "100%";
    fields[key] = input; row.appendChild(input); box.appendChild(row);
  }
  const apply = document.createElement("button");
  apply.textContent = "Apply and restart";
  apply.onclick = () => {
    const settings = Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, Number(input.value)]));
    if (Object.values(settings).every(Number.isSafeInteger)) {
      send({ type: "chip-setup", twin: tv.key, settings });
    }
  };
  box.appendChild(apply);
}

function select(key) {
  if (!twins[key]) return;
  if (selected === key) {
    if (typeof Studio !== "undefined") Studio.selectTwin(key);
    return;
  }
  selected = key;
  send({ type: "select", twin: key });
  for (const tv of Object.values(twins)) tv.label();
  renderSide();
  Workspace.selected();
  if (typeof Timeline !== "undefined") Timeline.selected();
  if (typeof Studio !== "undefined") Studio.selectTwin(key);
}

// -- messages -------------------------------------------------------------------

function onWorkspace(msg) {
  workspaceMsg = msg;
  catalog = msg.catalog || {};
  adapters = msg.adapters || {};
  const keys = new Set(msg.twins.map((t) => t.key));
  for (const [key, tv] of Object.entries(twins)) {
    if (!keys.has(key)) { tv.remove(); delete twins[key]; }
  }
  for (const t of msg.twins) {
    if (twins[t.key]) twins[t.key].update(t);
    else twins[t.key] = new TwinView(t);
  }
  selected = keys.has(msg.selected) ? msg.selected : (msg.twins[0] || {}).key || null;
  for (const tv of Object.values(twins)) tv.label();
  if (typeof Bench !== "undefined") Bench.board(msg);
  if (!Panels.isDock) Workspace.board(msg);
  renderSide();
  if (typeof Studio !== "undefined") Studio.project(msg.project);
}

function handle(msg) {
  if(typeof PCB!=="undefined")PCB.signal(msg);
  if(typeof Studio!=="undefined")Studio.signal(msg);
  switch (msg.type) {
  case "workspace": onWorkspace(msg); return;
  case "packs": if (typeof Workspace !== "undefined") Workspace.packs(msg); return;
  case "bench":
    if (typeof Bench !== "undefined") Bench.bench(msg.bench);
    if (typeof Studio !== "undefined") Studio.project(msg.project);
    return;
  case "project": if (typeof Studio !== "undefined") Studio.project(msg.project); return;
  case "benchstate": if (typeof Bench !== "undefined") Bench.state(msg); return;
  case "timeline": if (typeof Timeline !== "undefined") Timeline.data(msg); return;
  case "recorder": if (typeof Timeline !== "undefined") Timeline.recorder(msg); return;
  }
  const tv = msg.twin && twins[msg.twin];
  if (!tv) {
    if (msg.type === "status" && !Object.keys(twins).length) {
      setStatus(msg.state === "error" ? "error" : "idle", msg.text || msg.error || "");
    }
    return;
  }
  const sel = tv.key === selected;
  switch (msg.type) {
  case "files": tv.files = msg; if (sel) showFiles(msg); break;
  case "dgiinfo":
    tv.dgiinfo = msg;
    if (sel && typeof DV !== "undefined") DV.info(msg);
    break;
  case "dgidata": if (sel && typeof DV !== "undefined") DV.data(msg); break;
  case "dgigpio": if (sel && typeof DV !== "undefined") DV.gpio(msg); break;
  case "clicks":
    showClicks(tv, msg);
    if (typeof Bench !== "undefined") Bench.redraw();
    $("fault-args").dataset.kind = "";          // the I2C Clicks changed
    if (sel) faultArgs();
    break;
  case "faults":
    tv.faults = msg.faults || [];
    tv.faultError = msg.error || "";
    tv.label();
    if (sel) renderFaults(tv);
    break;
  case "engine":
    tv.engine = msg.engine;
    tv.engineChoice = msg.choice || "auto";
    tv.engineDefault = msg.default || "qemu";
    tv.engineRunning = msg.running || null;
    tv.engineReason = msg.reason || "";
    tv.revisions = msg.revisions || {};
    tv.revisionChoice = msg.revision_choice ?? null;
    tv.revisionDefault = msg.revision_default ?? null;
    tv.revisionRunning = msg.revision_running ?? null;
    tv.unsupported = msg.unsupported || [];
    if (sel) showEngine(tv);
    break;
  case "levels": showSignals(tv, msg.levels); break;
  case "clickstate": tv.clickState = msg.state; updateClickParts(tv); break;
  case "pins": showPins(tv, msg.pins); break;
  case "uart":
    tv.uart = (tv.uart + msg.data).slice(-20000);
    if (sel) appendUart(msg.data);
    break;
  case "reset":
    tv.uart = "";
    if (sel) $("console").textContent = "";
    showPins(tv, {});
    showSignals(tv, {});
    if (sel && typeof DV !== "undefined") DV.reset();
    break;
  case "status":
    tv.status = msg;
    tv.el.classList.toggle("powered", msg.state === "running");
    tv.label();
    if (sel) showStatus(tv);
    break;
  }
  if (sel && ["status","files","clicks","faults","dgiinfo"].includes(msg.type)) Panels.refresh();
}

// -- injected faults (the side panel) -------------------------------------------

function faultText(f) {
  const hex = (v) => v.toString(16).toUpperCase().padStart(2, "0");
  const tv = twins[selected];
  if (f.kind === "short") return `${f.pad} shorted to ${f.level ? "VDD" : "GND"}`;
  if (f.kind === "nack") {
    const c = f.slot && tv && tv.clicks[f.slot];
    const what = c && catalog[c.id] ? ` (${f.slot.toUpperCase()} ${catalog[c.id].name})` : "";
    return `I2C 0x${hex(f.addr)} not answering${what}`;
  }
  return `${(f.host || "").toUpperCase()} MISO stuck, reads ${hex(f.value)}`;
}

function renderFaults(tv) {
  const list = $("fault-list");
  list.textContent = "";
  $("fault-add").hidden = !tv;
  $("fault-error").textContent = tv ? tv.faultError : "";
  if (!tv) return;
  tv.faults.forEach((f, i) => {
    const row = document.createElement("div");
    row.className = "fault";
    row.innerHTML = `<span>⚡</span><span class="fault-what"></span><button title="Remove this fault">×</button>`;
    row.querySelector(".fault-what").textContent = faultText(f);
    row.querySelector("button").addEventListener("click", () => {
      send({ type: "faults", twin: tv.key, faults: tv.faults.filter((_, j) => j !== i) });
    });
    list.appendChild(row);
  });
  faultArgs();
}

// The inputs the chosen kind of fault needs, for the selected board
function faultArgs() {
  const tv = twins[selected], kind = $("fault-kind").value, args = $("fault-args");
  if (!tv) return;
  if (args.dataset.kind === `${kind}:${tv.key}`) return;
  args.dataset.kind = `${kind}:${tv.key}`;
  const b = tv.board;
  if (kind === "short") {
    const pads = new Set([...b.leds.map((l) => l.pin), ...b.buttons.map((x) => x.pin),
                        ...(b.package?.pins || []).filter(p => p.gpio).map(p => p.pad),
                          ...Object.values(b.pin_labels || {}),
                          ...b.headers.flatMap((h) => Object.values(h.mikrobus || {}))].filter(Boolean));
    args.innerHTML = `<input id="fa-pad" list="fa-pads" placeholder="${[...pads][0] || 'Pad'}" size="6" spellcheck="false">
      <select id="fa-level"><option value="0">to GND</option><option value="1">to VDD</option></select>
      <datalist id="fa-pads">${[...pads].sort().map((p) => `<option value="${p}">`).join("")}</datalist>`;
  } else if (kind === "nack") {
    const i2c = Object.entries(tv.clicks).filter(([, c]) => c && /^I2C/.test((catalog[c.id] || {}).bus || ""));
    args.innerHTML = `<select id="fa-click">${i2c.map(([slot, c]) =>
      `<option value="${slot}">${slot.toUpperCase()} ${catalog[c.id].name} (${catalog[c.id].bus.slice(4)})</option>`).join("")}
      <option value="">address…</option></select>
      <input id="fa-addr" placeholder="0x18" size="5" spellcheck="false">`;
  } else {
    args.innerHTML = `<select id="fa-host">${(tv.spiHosts || []).map((h) =>
      `<option value="${h}">${h.toUpperCase()}</option>`).join("")}</select>
      <select id="fa-val"><option value="ff">reads FF</option><option value="0">reads 00</option></select>`;
  }
}

$("fault-kind").addEventListener("change", faultArgs);
$("fault-add").addEventListener("submit", (e) => {
  e.preventDefault();
  const tv = twins[selected];
  if (!tv) return;
  const kind = $("fault-kind").value, val = (id) => ($(id) || {}).value || "";
  let f;
  if (kind === "short") f = { kind, pad: val("fa-pad").trim(), level: Number(val("fa-level")) };
  else if (kind === "nack") f = val("fa-click") ? { kind, slot: val("fa-click") }
    : { kind, addr: val("fa-addr").trim().replace(/^0x/i, "") };
  else f = { kind, host: val("fa-host"), value: val("fa-val") };
  send({ type: "faults", twin: tv.key, faults: [...tv.faults, f] });
});

async function upload(file, key) {
  key = key || selected;
  if (!key) { Workspace.hint("Add a board first, then drop its firmware."); return; }
  setStatus("idle", `loading ${file.name}`);
  const r = await fetch(`/api/firmware?twin=${encodeURIComponent(key)}&name=${encodeURIComponent(file.name)}`,
                        { method: "POST", body: file });
  if (!r.ok) setStatus("error", await r.text());
}

const drop = $("drop");
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => {
  e.preventDefault();
  drop.classList.remove("over");
  if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]);
});
$("file").addEventListener("change", (e) => { if (e.target.files[0]) upload(e.target.files[0]); });
$("send").addEventListener("submit", (e) => {
  e.preventDefault();
  send({ type: "uart", data: $("send-text").value + "\r\n" });
  $("send-text").value = "";
});

$("save-code").addEventListener("click", () => {
  setStatus("idle", "saving code.py, restarting");
  send({ type: "save-file", path: "code.py", text: $("code-py").value });
});
