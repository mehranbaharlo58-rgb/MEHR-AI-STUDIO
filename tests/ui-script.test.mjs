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


const imageHtml = readFileSync(new URL("../ui/image-studio.html", import.meta.url), "utf8");
const imageStart = imageHtml.indexOf("<script>");
const imageEnd = imageHtml.indexOf("</script>", imageStart);
const imageScript = imageHtml.slice(imageStart + 8, imageEnd);

test("dashboard links to the authenticated Image Studio page", () => {
  assert.ok(html.includes('id="imageStudioNav"'));
  assert.ok(html.includes('window.location.href="./image-studio.html"'));
});

test("Image Studio script parses and uses session-only bearer credentials", () => {
  assert.notEqual(imageStart, -1);
  assert.notEqual(imageEnd, -1);
  assert.doesNotThrow(() => new vm.Script(imageScript));
  assert.ok(imageScript.includes('sessionStorage.getItem("mehr-api-token")'));
  assert.ok(imageScript.includes('Authorization:"Bearer "+token'));
  assert.ok(!imageHtml.includes('localStorage.setItem("mehr-api-token"'));
});

test("Image Studio uses authenticated model, credit, job and asset endpoints", () => {
  for (const endpoint of [
    '"/api/image/models"',
    '"/api/image/credits"',
    '"/api/image/jobs"',
    '"/api/image/assets?limit=50"',
    '"/api/image/assets/"+encodeURIComponent(asset.asset_id)',
  ]) {
    assert.ok(imageScript.includes(endpoint), endpoint);
  }
  assert.ok(imageScript.includes("pendingKey=crypto.randomUUID()"));
  assert.ok(imageScript.includes("idempotency_key:pendingKey"));
});
