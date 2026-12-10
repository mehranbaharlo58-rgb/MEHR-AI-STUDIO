import test from "node:test";
import assert from "node:assert/strict";
import { indexedDB } from "fake-indexeddb";
globalThis.indexedDB = indexedDB;

const { IaiEncryptedMemoryStore } = await import("../vendor/iai-core/encrypted-memory-store.js");

function deleteDb(name) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.deleteDatabase(name);
    request.onsuccess = resolve;
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Database deletion blocked: " + name));
  });
}

async function seedLegacy(userId) {
  const db = await new Promise((resolve, reject) => {
    const request = indexedDB.open("iai-local-core", 1);
    request.onupgradeneeded = () => {
      const memory = request.result.createObjectStore("memory", { keyPath: "id" });
      memory.createIndex("by-user", "userId");
      const tombstones = request.result.createObjectStore("tombstones", { keyPath: "id" });
      tombstones.createIndex("by-user", "userId");
      request.result.createObjectStore("communicationProfiles", { keyPath: "userId" });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  const now = Date.now();
  const record = {
    id: "legacy-record-1", userId, kind: "preference", content: "legacy confidential phrase",
    contentHash: "legacy-hash", source: "user_explicit", confidence: 1, createdAt: now,
    updatedAt: now, revision: 2, consentStatus: "approved", tags: ["legacy-tag"]
  };
  const profile = {
    userId, language: "Persian", accentFeatures: [], vocabulary: ["private vocabulary"],
    preferredPhrases: ["private phrase"], formality: 0.7, responseLength: "balanced",
    tonePreferences: ["direct"], confidence: 1, updatedAt: now, consentStatus: "approved"
  };
  const tx = db.transaction(["memory", "communicationProfiles"], "readwrite");
  tx.objectStore("memory").put(record);
  tx.objectStore("communicationProfiles").put(profile);
  await new Promise((resolve, reject) => {
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
  db.close();
}

test("encrypted vault locks, authenticates, and stores no memory plaintext", async () => {
  await deleteDb("iai-encrypted-memory");
  const store = await IaiEncryptedMemoryStore.open("vault-user");
  try {
    assert.equal(await store.hasVault(), false);
    await assert.rejects(store.list(), /Vault is locked/);
    await store.createVault("correct horse battery staple");
    assert.equal(await store.hasVault(), true);
    const created = await store.put({
      userId: "vault-user", kind: "fact", source: "user_explicit",
      content: "private memory payload", tags: ["private label"]
    });
    assert.equal(created.consentStatus, "pending");

    const rawDb = await new Promise((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 3);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const tx = rawDb.transaction("memory", "readonly");
    const rows = await new Promise((resolve, reject) => {
      const request = tx.objectStore("memory").getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    assert.equal(rows.length, 1);
    assert.equal(JSON.stringify(rows[0]).includes("private memory payload"), false);
    assert.equal(JSON.stringify(rows[0]).includes("private label"), false);
    assert.ok(rows[0].payload.ciphertext);
    rawDb.close();

    store.lock();
    assert.equal(store.isUnlocked, false);
    await assert.rejects(store.list(), /Vault is locked/);
    await assert.rejects(store.unlock("incorrect horse battery staple"), /Unable to decrypt/);
    assert.equal(store.isUnlocked, false);
    await store.unlock("correct horse battery staple");
    const records = await store.list();
    assert.equal(records[0].content, "private memory payload");
    await store.setConsent(created.id, "approved");
    assert.equal((await store.search("private")).length, 1);
    assert.match(await store.activeProjection(), /private memory payload/);
    await assert.rejects(store.saveCommunicationProfile({
      userId: "another-user", language: "Persian", accentFeatures: [], vocabulary: [],
      preferredPhrases: [], formality: 0.5, responseLength: "balanced",
      tonePreferences: [], confidence: 1, updatedAt: Date.now(), consentStatus: "approved"
    }), /User scope mismatch/);
    await store.saveCommunicationProfile({
      userId: "vault-user", language: "Persian", accentFeatures: [],
      vocabulary: ["private profile vocabulary"], preferredPhrases: ["private profile phrase"],
      formality: 0.65, responseLength: "balanced", tonePreferences: ["direct"],
      confidence: 1, updatedAt: Date.now(), consentStatus: "approved"
    });
    assert.equal((await store.getCommunicationProfile()).vocabulary[0], "private profile vocabulary");
    await store.saveAppData("skills", [{ name: "private skill title", desc: "private skill notes" }]);
    assert.equal((await store.getAppData("skills"))[0].name, "private skill title");
    store.lock();
    const profileDb = await new Promise((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 3);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const profileTx = profileDb.transaction(["communicationProfiles", "appData"], "readonly");
    const rawProfile = await new Promise((resolve, reject) => {
      const request = profileTx.objectStore("communicationProfiles").get("vault-user");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    assert.equal(JSON.stringify(rawProfile).includes("private profile vocabulary"), false);
    assert.ok(rawProfile.payload.ciphertext);
    const rawAppData = await new Promise((resolve, reject) => {
      const request = profileTx.objectStore("appData").get(["vault-user", "skills"]);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    assert.equal(JSON.stringify(rawAppData).includes("private skill title"), false);
    assert.equal(JSON.stringify(rawAppData).includes("private skill notes"), false);
    assert.ok(rawAppData.payload.ciphertext);
    profileDb.close();
    await store.unlock("correct horse battery staple");
    assert.equal((await store.getAppData("skills"))[0].desc, "private skill notes");
  } finally {
    store.close();
  }
});

test("legacy memory and approved profile migrate, verify, and preserve plaintext source", async () => {
  await deleteDb("iai-encrypted-memory");
  await deleteDb("iai-local-core");
  await seedLegacy("migration-user");
  const store = await IaiEncryptedMemoryStore.open("migration-user");
  try {
    await store.createVault("migration test passphrase");
    const result = await store.migrateLegacy();
    assert.deepEqual(result, { migrated: 1, migratedProfiles: 1, alreadyComplete: false });
    const records = await store.list();
    assert.equal(records.length, 1);
    assert.equal(records[0].content, "legacy confidential phrase");
    assert.equal(records[0].consentStatus, "approved");
    const profile = await store.getCommunicationProfile();
    assert.equal(profile.vocabulary[0], "private vocabulary");
    const repeated = await store.migrateLegacy();
    assert.equal(repeated.alreadyComplete, true);
    assert.equal(repeated.migratedProfiles, 1);

    const rawDb = await new Promise((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 3);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const rawTx = rawDb.transaction(["memory", "communicationProfiles"], "readonly");
    const rawRows = await new Promise((resolve, reject) => {
      const request = rawTx.objectStore("memory").getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const rawProfile = await new Promise((resolve, reject) => {
      const request = rawTx.objectStore("communicationProfiles").get("migration-user");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    assert.equal(JSON.stringify(rawRows).includes("legacy confidential phrase"), false);
    assert.equal(JSON.stringify(rawProfile).includes("private vocabulary"), false);
    rawDb.close();

    const legacy = await new Promise((resolve, reject) => {
      const request = indexedDB.open("iai-local-core", 1);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const legacyTx = legacy.transaction("memory", "readonly");
    const original = await new Promise((resolve, reject) => {
      const request = legacyTx.objectStore("memory").get("legacy-record-1");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    assert.equal(original.content, "legacy confidential phrase");
    legacy.close();
  } finally {
    store.close();
  }
});
