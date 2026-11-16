// Coverage stays in the engine; the GUI and MCP read the same registry.
"use strict";
(() => {
  const dialog = document.getElementById("coverage-dialog");
  const target = document.getElementById("coverage-target");
  const content = document.getElementById("coverage-content");
  const text = (parent, tag, value) => {
    const e = document.createElement(tag); e.textContent = value; parent.append(e); return e;
  };
  let sequence = 0;
  async function read(url) {
    const response = await fetch(new URL(url, document.baseURI));
    if (!response.ok) throw new Error(await response.text());
    return response.json();
  }
  async function render() {
    const current = ++sequence;
    content.textContent = "Loading coverage…";
    try {
      const data = await read("/api/models" + (target.value ? "?board=" + encodeURIComponent(target.value) : ""));
      if (current !== sequence) return;
      content.replaceChildren();
      text(content, "p", data.validation_note);
      if (data.board) {
        text(content, "p", "Board comparison: " + (data.board.hardware_compared === false ? "physical validation pending" : "consult board-specific captures") + ". " + data.board.note);
        if (data.board.limitations.length) text(content, "p", "Board gaps: " + data.board.limitations.join("; "));
      }
      for (const example of data.examples || []) {
        text(content, "h3", "Reference example: " + example.id);
        text(content, "p", example.scope);
        text(content, "p", "Recorded simulation: " + example.recorded_run.simulation + "; physical validation: " + example.recorded_run.physical_validation + ".");
        text(content, "p", "Recorded evidence applies to the fingerprinted inputs and test runtime; it is not a fresh run.");
      }
      for (const model of data.models) {
        text(content, "h3", model.device.toUpperCase());
        text(content, "p", model.package_scope);
        for (const feature of model.features) {
          const row = text(content, "details", "");
          text(row, "summary", feature.id + " — " + feature.status);
          text(row, "p", feature.scope);
          const limits = text(row, "ul", "");
          feature.limitations.forEach(s => text(limits, "li", s));
          feature.evidence.forEach(e => text(row, "p", "Evidence (" + e.kind + "): " + e.path + " — " + e.scope + (e.available ? "" : " [missing]")));
        }
      }
      text(content, "p", "Unlisted features: unsupported. No universal chip or revision coverage is implied.");
    } catch (error) { if (current === sequence) content.textContent = "Coverage unavailable: " + error.message; }
  }
  target.onchange = render;
  document.getElementById("open-coverage").onclick = async () => {
    if (!dialog.open) dialog.showModal();
    target.replaceChildren(new Option("All registered chips", ""));
    try {
      const project = await read("/api/project");
      for (const c of project.components.filter(c => c.source.startsWith("twin:"))) {
        target.add(new Option(c.ref + " · " + c.name, c.model));
        if (c.id === project.ui.selected) target.value = c.model;
      }
      if (!target.value && target.options.length > 1) target.selectedIndex = 1;
      await render();
    } catch (error) { content.textContent = "Coverage unavailable: " + error.message; }
  };
})();
