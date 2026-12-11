import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { resolve, extname, sep } from "node:path";
import { chromium } from "playwright";

const root = process.cwd();
const mime = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8"
};

test("browser creates, unlocks, auto-locks on reload, and gates encrypted memory", async () => {
  const server = createServer(async (req, res) => {
    try {
      const pathname = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname);
      const relative = pathname === "/" ? "index.html" : pathname.slice(1);
      const file = resolve(root, relative);
      if (file !== root && !file.startsWith(root + sep)) {
        res.writeHead(403).end("Forbidden");
        return;
      }
      const body = await readFile(file);
      res.writeHead(200, { "content-type": mime[extname(file)] || "application/octet-stream" });
      res.end(body);
    } catch {
      res.writeHead(404).end("Not found");
    }
  });
  await new Promise(resolveListen => server.listen(0, "127.0.0.1", resolveListen));
  const address = server.address();
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  await context.addInitScript(() => {
    localStorage.setItem("iai_skills", JSON.stringify([{ name: "Legacy encrypted migration", desc: "Copied from old localStorage." }]));
  });
  const page = await context.newPage();
  try {
    await page.route("https://mehr-ai-studio.mehran-baharlo58.workers.dev/api/config", async route => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, guest_enabled: true, turnstile_sitekey: "test-sitekey", turnstile_action: "iai_guest_session" }) });
    });
    await page.route("https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit", async route => {
      await route.fulfill({ status: 200, contentType: "text/javascript", body: "window.turnstile={render:(element,options)=>{options.callback('test-turnstile-response');return 'test-widget';}};" });
    });
    await page.route("https://mehr-ai-studio.mehran-baharlo58.workers.dev/api/session", async route => {
      const request = route.request();
      assert.equal(request.postDataJSON().turnstileToken, "test-turnstile-response");
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, token: "signed-guest-session", expires_in: 900 }) });
    });
    await page.route("https://mehr-ai-studio.mehran-baharlo58.workers.dev/api/health", async route => {
      const origin = route.request().headers().origin || "";
      const headers = {
        "access-control-allow-origin": origin,
        "access-control-allow-methods": "GET, POST, OPTIONS",
        "access-control-allow-headers": "Authorization, Content-Type",
        "access-control-max-age": "86400",
        "vary": "Origin"
      };
      if (route.request().method() === "OPTIONS") {
        await route.fulfill({ status: 204, headers });
        return;
      }
      await route.fulfill({
        status: 200, headers, contentType: "application/json",
        body: JSON.stringify({ ok: true, provider_configured: true, model: "browser-test-model" })
      });
    });
    const generatedContents = [];
    await page.route("https://mehr-ai-studio.mehran-baharlo58.workers.dev/api/generate", async route => {
      const request = route.request();
      const origin = request.headers().origin || "";
      const headers = {
        "access-control-allow-origin": origin,
        "access-control-allow-methods": "GET, POST, OPTIONS",
        "access-control-allow-headers": "Authorization, Content-Type",
        "access-control-max-age": "86400",
        "vary": "Origin"
      };
      if (request.method() === "OPTIONS") {
        await route.fulfill({ status: 204, headers });
        return;
      }
      const authorization = request.headers()["authorization"];
      assert.ok(["Bearer signed-guest-session", "Bearer " + "t".repeat(40)].includes(authorization));
      generatedContents.push(request.postDataJSON().messages.at(-1).content);
      await route.fulfill({ status: 200, headers, contentType: "application/json", body: JSON.stringify({ ok: true, generated: { text: "پاسخ آزمایشی مدل", model: "browser-test-model" } }) });
    });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(`http://127.0.0.1:${address.port}/`, { waitUntil: "domcontentloaded" });
    const visualSystem = await page.evaluate(() => ({
      direction: getComputedStyle(document.documentElement).direction,
      background: getComputedStyle(document.documentElement).getPropertyValue("--bg").trim(),
      neuralMark: Boolean(document.querySelector(".brand .logo svg"))
    }));
    assert.deepEqual(visualSystem, { direction: "rtl", background: "#070910", neuralMark: true });
    await page.locator("#vaultGate").waitFor({ state: "visible" });
    await page.locator("#vaultConfirmField").waitFor({ state: "visible", timeout: 12000 }).catch(async error => { throw new Error("Vault storage initialization failed: " + await page.locator("#storageStatus").innerText() + "; vault error: " + await page.locator("#vaultError").innerText() + "; page errors: " + errors.join(" | ") + "; " + error.message); });
    await page.locator("#vaultPassphrase").fill("browser test vault passphrase");
    await page.locator("#vaultConfirm").fill("browser test vault passphrase");
    await page.locator("#vaultForm button[type=submit]").click();
    await page.locator("#vaultGate").waitFor({ state: "hidden", timeout: 12000 }).catch(async error => { throw new Error("Vault unlock failed: " + await page.locator("#vaultError").innerText() + "; page errors: " + errors.join(" | ") + "; " + error.message); });
    await page.locator("#storageStatus").filter({ hasText: "خزانه رمزنگاری‌شده باز است" }).waitFor();

    assert.equal(await page.locator("#chatModelToken").count(), 0);
    await page.locator(".connect-first-run").waitFor({ state: "visible" });
    await page.locator("#chatConnectButton").click();
    await page.locator(".connect-first-run").waitFor({ state: "detached" });
    await page.getByText("اتصال برقرار شد. گفتگو آماده است.", { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => Object.values(localStorage).some(value => value.includes("t".repeat(40)))), false);
    await page.locator('.nav button[data-page="گفتگو"]').click();
    await page.locator("#fullMessage").fill("پیام آزمایشی IAI");
    await page.locator("#fullChatForm button.send").click();
    await page.getByText("پاسخ آزمایشی مدل", { exact: true }).waitFor();
    assert.ok(generatedContents[0]?.includes("Legacy encrypted migration"), "Migrated skill missing from initial model context");
    assert.ok(generatedContents[0]?.endsWith("پیام آزمایشی IAI"), "Initial user prompt was not preserved");

    await page.locator('.nav button[data-page="حافظه"]').click();
    await page.locator("#memoryTitle").fill("Browser smoke test");
    await page.locator("#memoryText").fill("Persisted memory requires explicit approval.");
    await page.locator("#memoryForm button").click();
    await page.getByText("در انتظار تأیید", { exact: true }).waitFor();

    await page.locator("[data-am]").click();
    await page.getByText("تأییدشده", { exact: true }).waitFor();
    await page.locator("#memorySearch").fill("Persisted memory");
    assert.equal(await page.locator("#memoryRows .itemrow:visible").count(), 1, "Memory search did not find the matching record");
    await page.locator("#memorySearch").fill("no-such-memory-token");
    assert.equal(await page.locator("#memoryRows .itemrow:visible").count(), 0, "Memory search returned a non-matching record");
    await page.locator("#memorySearch").fill("");
    assert.equal(await page.locator("#memoryRows .itemrow:visible").count(), 1, "Clearing memory search did not restore the list");

    await page.locator('.nav button[data-page="مهارت‌ها"]').click();
    await page.getByText("Legacy encrypted migration", { exact: true }).waitFor();
    await page.locator("#skillName").fill("Encrypted skill");
    await page.locator("#skillDesc").fill("This skill record is encrypted at rest.");
    await page.locator("#skillForm button").click();
    await page.getByText("Encrypted skill", { exact: true }).waitFor();

    await page.locator('.nav button[data-page="دانش و فایل‌ها"]').click();
    await page.locator("#fileUpload").setInputFiles({ name: "engineering-notes.txt", mimeType: "text/plain", buffer: Buffer.from("IAI knowledge file sentinel: concrete mix ratio and site inspection checklist.") });
    await page.locator("#fileNote").fill("This file content is encrypted at rest and available to chat context.");
    await page.locator("#fileForm button").click();
    await page.waitForFunction(() => {
      const text = document.querySelector("#pageView")?.innerText || "";
      return text.includes("engineering-notes.txt") || Boolean(document.querySelector("#pageView .action-error"));
    }, { timeout: 7000 });
    const filePageText = await page.locator("#pageView").innerText();
    assert.ok(filePageText.includes("engineering-notes.txt"), "Encrypted knowledge file was not saved: " + filePageText + " | errors: " + errors.join(" | "));
    const rawFileRecord = await page.evaluate(async () => {
      const db = await new Promise((resolve, reject) => {
        const request = indexedDB.open("iai-encrypted-memory", 3);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      const tx = db.transaction("appData", "readonly");
      const row = await new Promise((resolve, reject) => {
        const request = tx.objectStore("appData").get(["local-preview-user", "files"]);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      db.close();
      return row ? { key: row.key, hasCiphertext: Boolean(row.payload?.ciphertext), hasPlaintext: JSON.stringify(row).includes("IAI knowledge file sentinel") } : null;
    });
    assert.deepEqual(rawFileRecord, { key: "files", hasCiphertext: true, hasPlaintext: false });

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#vaultGate").waitFor({ state: "visible" });
    await page.locator("#vaultPassphrase").fill("wrong browser passphrase");
    await page.locator("#vaultForm button[type=submit]").click();
    await page.getByText(/Unable to decrypt/).waitFor();
    await page.locator("#vaultGate").waitFor({ state: "visible" });
    await page.locator("#vaultPassphrase").fill("browser test vault passphrase");
    await page.locator("#vaultForm button[type=submit]").click();
    await page.locator("#vaultGate").waitFor({ state: "hidden" });
    await page.locator("#storageStatus").filter({ hasText: "خزانه رمزنگاری‌شده باز است" }).waitFor();
    await page.locator('.nav button[data-page="شخصیت"]').click();
    await page.locator("#styleTone").selectOption("آموزشی و مرحله‌ای");
    await page.locator("#styleForm button").click();
    await page.getByText("پروفایل ارتباطی با رضایت صریح ذخیره و رمزنگاری شد.").waitFor();
    await page.locator('.nav button[data-page="اتصال‌ها"]').click();
    await page.locator("#chatConnectButton").click();
    await page.getByText("نشست امن فعال شد؛ گفتگو آماده است.", { exact: true }).waitFor();
    await page.locator("#pageView details summary").click();
    await page.locator("#modelApiToken").fill("t".repeat(40));
    await page.locator("#testModelConnection").click();
    await page.locator("#fullChat").waitFor({ state: "visible" });
    await page.getByText("اتصال برقرار شد. گفتگو آماده است.", { exact: true }).waitFor();
    await page.locator('.nav button[data-page="گفتگو"]').click();
    await page.locator("#fullMessage").fill("concrete mix ratio");
    await page.locator("#fullChatForm button.send").click();
    await page.getByText("پاسخ آزمایشی مدل", { exact: true }).waitFor();
    assert.ok(generatedContents[1]?.includes("حافظه‌های تأییدشده کاربر"), "Approved memory missing from model context");
    assert.ok(generatedContents[1]?.includes("Persisted memory requires explicit approval."), "Approved memory content missing from model context");
    assert.ok(generatedContents[1]?.includes("آموزشی و مرحله‌ای"), "Approved communication profile missing from model context");
    assert.ok(generatedContents[1]?.includes("Encrypted skill"), "Saved skill missing from model context");
    assert.ok(generatedContents[1]?.includes("IAI knowledge file sentinel"), "Uploaded knowledge file content missing from model context");

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#vaultGate").waitFor({ state: "visible" });
    await page.locator("#vaultPassphrase").fill("browser test vault passphrase");
    await page.locator("#vaultForm button[type=submit]").click();
    await page.locator("#vaultGate").waitFor({ state: "hidden" });
    await page.locator('.nav button[data-page="شخصیت"]').click();
    await page.locator("#styleTone").waitFor();
    assert.equal(await page.locator("#styleTone").inputValue(), "آموزشی و مرحله‌ای");
    await page.locator('.nav button[data-page="مهارت‌ها"]').click();
    await page.getByText("Encrypted skill", { exact: true }).waitFor();
    await page.locator('.nav button[data-page="دانش و فایل‌ها"]').click();
    await page.locator("#fileForm").waitFor();
    const reloadedFileText = await page.locator("#pageView").innerText();
    assert.ok(reloadedFileText.includes("engineering-notes.txt"), "Encrypted knowledge file missing after reload: " + reloadedFileText + " | errors: " + errors.join(" | "));

    await page.locator('.nav button[data-page="حافظه"]').click();
    await page.getByText("Browser smoke test", { exact: true }).waitFor();
    await page.getByText("تأییدشده", { exact: true }).waitFor();

    await page.locator("[data-dm]").click();
    await page.getByText("هنوز حافظه‌ای ثبت نشده است.", { exact: true }).waitFor();

    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#vaultGate").waitFor({ state: "visible" });
    await page.locator("#vaultPassphrase").fill("browser test vault passphrase");
    await page.locator("#vaultForm button[type=submit]").click();
    await page.locator("#vaultGate").waitFor({ state: "hidden" });
    await page.locator("#menuBtn").click();
    await page.locator('.nav button[data-page="حافظه"]').click();
    await page.locator("#memoryTitle").fill("Mobile viewport test");
    await page.locator("#memoryText").fill("Mobile browser layout keeps the consent flow usable.");
    await page.locator("#memoryForm button").click();
    await page.getByText("در انتظار تأیید", { exact: true }).waitFor();
    await page.locator("[data-am]").click();
    await page.getByText("تأییدشده", { exact: true }).waitFor();
    await page.locator("[data-dm]").click();
    await page.getByText("هنوز حافظه‌ای ثبت نشده است.", { exact: true }).waitFor();

    assert.deepEqual(errors, []);
  } finally {
    await context.close();
    await browser.close();
    await new Promise(resolveClose => server.close(resolveClose));
  }
});
