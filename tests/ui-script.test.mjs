import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const html = readFileSync(new URL("../ui/index.html", import.meta.url), "utf8");
const scriptStart = html.indexOf("<script>");
const scriptEnd = html.indexOf("</script>", scriptStart);
const appScript = html.slice(scriptStart + 8, scriptEnd);

test("dashboard contains one parseable inline application script", () => {
  assert.notEqual(scriptStart, -1);
  assert.notEqual(scriptEnd, -1);
  assert.equal(html.indexOf("<script>", scriptEnd), -1);
  assert.doesNotThrow(() => new vm.Script(appScript));
});

test("dashboard keeps API credentials in session-only browser storage", () => {
  assert.ok(html.includes('sessionStorage.setItem("mehr-api-token"'));
  assert.ok(!html.includes('localStorage.setItem("mehr-api-token"'));
  assert.ok(html.includes('Authorization:"Bearer "+c.token'));
});

test("dashboard sends prior successful turns as bounded in-memory conversation history", () => {
  assert.ok(html.includes('let lang="en",timer,conversationHistory=[];'));
  assert.ok(html.includes('const messages=[...conversationHistory,{role:"user",content:prompt}]'));
  assert.ok(html.includes('conversationHistory=[...conversationHistory,{role:"user",content:prompt},{role:"assistant",content:data.generated.text}].slice(-18)'));
});

test("dashboard warns that file selection is not a real upload", () => {
  assert.ok(html.includes("File names shown only; upload/content processing is not implemented yet"));
});

const liveHtml = readFileSync(new URL("../ui/live-room.html", import.meta.url), "utf8");
const liveStart = liveHtml.indexOf("<script>");
const liveEnd = liveHtml.indexOf("</script>", liveStart);
const liveScript = liveHtml.slice(liveStart + 8, liveEnd);

test("dashboard links to Live Room and defaults to the deployed Worker URL", () => {
  assert.ok(html.includes('id="liveRoomNav"'));
  assert.ok(html.includes('window.location.href="./live-room.html"'));
  assert.ok(html.includes('https://mehr-ai-studio.mehran-baharlo58.workers.dev'));
});

test("Live Room sends text prompts through the authenticated Worker API", () => {
  assert.ok(liveHtml.includes('sessionStorage.getItem("mehr-api-token")'));
  assert.ok(liveScript.includes('"/api/generate"'));
  assert.ok(liveScript.includes('"Authorization":"Bearer "+token'));
  assert.ok(liveHtml.includes("دوربین و میکروفون در این صفحه فقط پیش‌نمایش محلی هستند"));
});

test("Live Room script parses and stops local media on page exit", () => {
  assert.notEqual(liveStart, -1);
  assert.notEqual(liveEnd, -1);
  assert.doesNotThrow(() => new vm.Script(liveScript));
  assert.ok(liveScript.includes('window.addEventListener("pagehide",stopMedia)'));
  assert.ok(liveScript.includes('getTracks().forEach(t=>t.stop())'));
});

const dwgHtml = readFileSync(new URL("../ui/dwg-workspace.html", import.meta.url), "utf8");
const dwgStart = dwgHtml.indexOf("<script>");
const dwgEnd = dwgHtml.indexOf("</script>", dwgStart);
const dwgScript = dwgHtml.slice(dwgStart + 8, dwgEnd);

test("DWG workspace inline script parses and resolves LibreDWG layer handles", () => {
  assert.notEqual(dwgStart, -1);
  assert.notEqual(dwgEnd, -1);
  assert.doesNotThrow(() => new vm.Script(dwgScript));
  assert.ok(dwgScript.includes("function layerNameOf(o,layerMap)"));
  assert.ok(dwgScript.includes("layerMap.set(h,String(o.name||h))"));
  assert.ok(dwgScript.includes("String(raw[2])"));
});

test("DWG workspace separates structural objects from graphical entities", () => {
  assert.ok(dwgScript.includes("structuralCounts[t]=(structuralCounts[t]||0)+1;return"));
  assert.ok(dwgScript.includes("entity_counts:counts,structural_counts:structuralCounts"));
  assert.ok(dwgScript.includes("موجودیت‌های ترسیمی: "));
  assert.ok(!dwgScript.includes("شمارش خام رکوردها: "));
});
