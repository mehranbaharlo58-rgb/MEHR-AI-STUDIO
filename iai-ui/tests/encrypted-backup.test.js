import test from "node:test";
import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { indexedDB, IDBFactory } from "fake-indexeddb";
const originalIndexedDB = indexedDB;
globalThis.indexedDB = originalIndexedDB;
globalThis.crypto ??= webcrypto;

const { IaiEncryptedBackupCodec } = await import("../vendor/iai-core/encrypted-backup.js");
const { IaiEncryptedMemoryStore } = await import("../vendor/iai-core/encrypted-memory-store.js");

function deleteDb(name) {
  return new Promise((resolve, reject) => {
    const request = globalThis.indexedDB.deleteDatabase(name);
    request.onsuccess = resolve;
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Database deletion blocked: " + name));
  });
}

test("encrypted backup round-trips structured data without exposing plaintext", async () => {
  const payload = {
    schema: "iai-user-data-v1",
    memories: [{ id: "m-1", content: "confidential engineering note", tags: ["private"] }],
    preferences: { language: "Persian", tone: "direct" }
  };
  const backup = await IaiEncryptedBackupCodec.create(payload, "backup passphrase 2026");
  assert.equal(backup.includes("confidential engineering note"), false);
  assert.equal(backup.includes("private"), false);
  assert.deepEqual(await IaiEncryptedBackupCodec.restore(backup, "backup passphrase 2026"), payload);
});

test("backup rejects wrong passphrase and authenticated-data tampering", async () => {
  const backup = await IaiEncryptedBackupCodec.create({ secret: "must remain private" }, "valid backup passphrase");
  await assert.rejects(
    IaiEncryptedBackupCodec.restore(backup, "incorrect backup passphrase"),
    /authentication failed/
  );
  const envelope = JSON.parse(backup);
  const ciphertext = envelope.ciphertext;
  envelope.ciphertext = (ciphertext[0] === "A" ? "B" : "A") + ciphertext.slice(1);
  await assert.rejects(
    IaiEncryptedBackupCodec.restore(JSON.stringify(envelope), "valid backup passphrase"),
    /authentication failed/
  );
});

test("backup validates format, KDF bounds, salt, IV, and passphrase length", async () => {
  await assert.rejects(IaiEncryptedBackupCodec.create({}, "short"), /at least 12/);
  await assert.rejects(IaiEncryptedBackupCodec.restore("not json", "valid backup passphrase"), /not valid JSON/);
  const backup = await IaiEncryptedBackupCodec.create({ ok: true }, "valid backup passphrase");
  const envelope = JSON.parse(backup);
  envelope.iterations = 1;
  await assert.rejects(
    IaiEncryptedBackupCodec.restore(JSON.stringify(envelope), "valid backup passphrase"),
    /malformed backup envelope/
  );
  envelope.iterations = 310000;
  envelope.iv = "AA==";
  await assert.rejects(
    IaiEncryptedBackupCodec.restore(JSON.stringify(envelope), "valid backup passphrase"),
    /cryptographic parameter/
  );
});

test("encrypted snapshot restores into an empty vault and preserves user data", async () => {
  await deleteDb("iai-encrypted-memory");
  const source = await IaiEncryptedMemoryStore.open("backup-user");
  let target;
  try {
    await source.createVault("source vault passphrase");
    const memory = await source.put({
      userId: "backup-user", kind: "project", source: "user_explicit",
      content: "verified project record", tags: ["engineering"]
    });
    await source.setConsent(memory.id, "approved");
    const removed = await source.put({
      userId: "backup-user", kind: "fact", source: "user_explicit",
      content: "deleted test record"
    });
    await source.delete(removed.id);
    await source.saveCommunicationProfile({
      userId: "backup-user", language: "Persian", accentFeatures: [],
      vocabulary: ["technical"], preferredPhrases: ["direct"], formality: 0.6,
      responseLength: "balanced", tonePreferences: ["concise"], confidence: 1,
      updatedAt: Date.now(), consentStatus: "approved"
    });
    await source.saveAppData("skills", [{ name: "DWG review" }]);
    const snapshot = await source.createBackupSnapshot();
    const backup = await IaiEncryptedBackupCodec.create(snapshot, "portable backup passphrase");
    assert.equal(backup.includes("verified project record"), false);

    globalThis.indexedDB = new IDBFactory();
    target = await IaiEncryptedMemoryStore.open("backup-user");
    await target.createVault("new local vault passphrase");
    const decoded = await IaiEncryptedBackupCodec.restore(backup, "portable backup passphrase");
    const restored = await target.restoreBackupSnapshot(decoded);
    assert.deepEqual(restored, { memories: 2, tombstones: 1, appData: 1, profile: true });
    const records = await target.exportUser();
    assert.equal(records.find(item => item.id === memory.id).content, "verified project record");
    assert.equal(records.find(item => item.id === removed.id).deletedAt > 0, true);
    assert.equal((await target.getCommunicationProfile()).vocabulary[0], "technical");
    assert.equal((await target.getAppData("skills"))[0].name, "DWG review");
  } finally {
    source.close();
    target?.close();
    globalThis.indexedDB = originalIndexedDB;
  }
});

test("restore refuses a non-empty destination without modifying existing data", async () => {
  await deleteDb("iai-encrypted-memory");
  const store = await IaiEncryptedMemoryStore.open("occupied-user");
  try {
    await store.createVault("occupied vault passphrase");
    await store.put({ userId: "occupied-user", kind: "fact", source: "user_explicit", content: "keep this" });
    const snapshot = {
      format: "iai-user-data", version: 1, userId: "occupied-user",
      createdAt: new Date().toISOString(), memories: [], tombstones: [], appData: []
    };
    await assert.rejects(store.restoreBackupSnapshot(snapshot), /empty user data space/);
    assert.equal((await store.list())[0].content, "keep this");
  } finally {
    store.close();
  }
});
