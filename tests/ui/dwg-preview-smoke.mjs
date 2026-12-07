import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import vm from "node:vm";

const html = await readFile(new URL("../../ui/dwg-preview.html", import.meta.url), "utf8");
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
assert.equal(scripts.length, 1, "preview must contain exactly one inline script");

const elements = new Map();
const alerts = [];
const drawCalls = { arc: 0, dash: 0 };
const context = {
  setTransform() {}, clearRect() {}, beginPath() {}, moveTo() {}, lineTo() {},
  closePath() {}, stroke() {}, fillRect() {}, save() {}, restore() {},
  arc() { drawCalls.arc += 1; }, setLineDash() { drawCalls.dash += 1; },
  set lineWidth(value) {}, set lineCap(value) {}, set lineJoin(value) {},
  set strokeStyle(value) {}, set fillStyle(value) {},
};
function element(id) {
  if (elements.has(id)) return elements.get(id);
  const value = {
    id, textContent: "", innerHTML: "", hidden: false, value: "",
    listeners: new Map(),
    addEventListener(name, callback) { this.listeners.set(name, callback); },
    querySelectorAll() { return []; },
    getContext() { return context; },
    getBoundingClientRect() { return { width: 900, height: 640 }; },
    setPointerCapture() {},
  };
  elements.set(id, value);
  return value;
}
const document = { getElementById: element };
const window = { addEventListener() {} };
vm.runInNewContext(scripts[0][1], {
  document, window, devicePixelRatio: 1,
  alert(message) { alerts.push(message); },
});

async function load(name, data) {
  const input = element("file");
  await input.listeners.get("change")({
    target: { files: [{ name, async text() { return JSON.stringify(data); } }], value: "" },
  });
}

await load("raw-libre-dwg.json", {
  FILEHEADER: { version: "AC1015" },
  HEADER: {},
  OBJECTS: [
    { object: "LAYER", handle: [0, 1, 137], name: "FOUNDATION" },
    { entity: "LINE", layer: [5, 1, 137, 137], start: [0, 0], end: [100, 0] },
    { entity: "CIRCLE", layer: [5, 1, 137, 137], center: [50, 50], radius: 10 },
    { entity: "ARC", layer: [5, 1, 137, 137], center: [50, 50], radius: 20, start_angle: 0, end_angle: 1.57 },
    { entity: "POINT", layer: [5, 1, 137, 137], x: 20, y: 30 },
    { entity: "LWPOLYLINE", layer: [5, 1, 137, 137], points: [[0, 0], [20, 0], [20, 20]], flag: 512, bulges: [0.5, 0, 0] },
    { entity: "TEXT", layer: [5, 1, 137, 137], text: "not rendered" },
  ],
});
assert.equal(element("total").textContent, 7);
assert.equal(element("shown").textContent, 5);
assert.equal(element("layersN").textContent, 1);
assert.equal(element("unknown").textContent, 1);
assert.match(element("layers").innerHTML, /FOUNDATION/);
assert.ok(drawCalls.arc >= 3, "circle, ARC and bulged polyline should use canvas arcs");

await load("normalized-geometry.json", {
  geometry_inventory: { records: [
    { entity_type: "LWPOLYLINE", layer_reference: "L-A", geometry: {
      points: [[0, 0], [10, 0], [10, 10]], closed: true,
      effective_bulges: [0.2, 0, 0], raw_num_bulges: 3, raw_flag: 512,
    } },
    { entity_type: "CIRCLE", layer_reference: "L-A", geometry: { center: [5, 5], radius: 2 } },
  ] },
});
assert.equal(element("total").textContent, 2);
assert.equal(element("shown").textContent, 2);
assert.equal(element("unknown").textContent, 0);
assert.equal(alerts.length, 0);

const dashCountBeforeSynthetic = drawCalls.dash;
await load("viewer-adapter-report.json", {
  geometry_inventory: { records: [{
    entity_type: "LWPOLYLINE", layer_reference: "VIEWER-LAYER",
    geometry: {
      points: [[0, 0], [10, 0]], closed: true,
      raw_flag: 512, raw_flag_is_synthetic: true,
      bulges: null, effective_bulges: null,
    },
  }] },
});
assert.equal(element("shown").textContent, 1);
assert.ok(drawCalls.dash > dashCountBeforeSynthetic,
  "synthetic viewer flags must not be used to infer missing bulges");

const dashCountBeforeUnknownProvenance = drawCalls.dash;
await load("normalized-missing-flag-provenance.json", {
  geometry_inventory: { records: [{
    entity_type: "LWPOLYLINE", layer_reference: "NORMALIZED-LAYER",
    geometry: {
      points: [[0, 0], [10, 0], [10, 10]], closed: true,
      raw_flag: 512, raw_flag_is_synthetic: undefined,
      bulges: null, effective_bulges: null,
    },
  }] },
});
assert.ok(drawCalls.dash > dashCountBeforeUnknownProvenance,
  "normalized raw flags without explicit non-synthetic provenance must not infer missing bulges");

console.log("DWG preview smoke tests passed: raw LibreDWG JSON, AC1015 layer refs, 5 primitives, unsupported counts, bulge arcs, normalized reports, synthetic-flag provenance.");
