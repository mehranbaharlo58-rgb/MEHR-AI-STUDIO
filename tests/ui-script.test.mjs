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
  assert.ok(html.includes('sessionStorage.setItem("mehr-customer-token"'));
  assert.ok(!html.includes('localStorage.setItem("mehr-customer-token"'));
  assert.ok(!html.includes("mehr-api-token"));
  assert.ok(!html.toLowerCase().includes("owner token"));
  assert.ok(html.includes('"Authorization":"Bearer "+c.token'));
});

test("dashboard sends prior successful turns as bounded in-memory conversation history", () => {
  assert.ok(html.includes('language("fa");'));
  assert.ok(html.includes('document.documentElement.dir=lang==="fa"?"rtl":"ltr"'));
  assert.ok(html.includes('const messages=[...conversationHistory,{role:"user",content:prompt}]'));
  assert.ok(html.includes('conversationHistory=[...conversationHistory,{role:"user",content:prompt},{role:"assistant",content:data.generated.text}].slice(-18)'));
});

test("dashboard sends correlation IDs and displays request IDs and real readiness wording", () => {
  assert.ok(html.includes('"X-Correlation-ID":correlationId'));
  assert.ok(html.includes('data.requestId||r.headers.get("X-Request-ID")'));
  assert.ok(html.includes('شناسه درخواست: '));
  assert.ok(html.includes('/api/readiness'));
  assert.ok(html.includes('اجرای زنده مدل هنوز آزمایش نشده'));
});

test("dashboard defaults to Persian RTL and exposes only the two construction MVP workflows", () => {
  assert.ok(html.includes('language("fa");'));
  assert.ok(html.includes('data-template="report"'));
  assert.ok(html.includes('data-template="documents"'));
  assert.ok(html.includes('.card[data-template="actions"],.card[data-template="custom"]{display:none!important}'));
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
  assert.ok(liveHtml.includes('sessionStorage.getItem("mehr-customer-token")'));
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


test("dashboard ships with Persian RTL before scripts execute and valid CSS rule separators", () => {
  const nl = String.fromCharCode(10);
  assert.ok(html.startsWith("<!doctype html>" + nl + '<html lang="fa" dir="rtl">'));
  assert.ok(html.includes('.tools label[for="upload"],#upload{display:none!important}' + nl + '.card[data-template="actions"],.card[data-template="custom"]{display:none!important}'));
  assert.ok(!html.includes("\\\\n.card[data-template="));
});
