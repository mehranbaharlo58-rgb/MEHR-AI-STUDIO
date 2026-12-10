import test from "node:test";
import assert from "node:assert/strict";
import { indexedDB } from "fake-indexeddb";
import { IaiEncryptedMemoryStore } from "../src/encrypted-memory-store.ts";

globalThis.indexedDB = indexedDB;

function deleteDb(name: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.deleteDatabase(name);
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Database deletion blocked"));
  });
}

test("encrypted memory persists ciphertext only, requires unlock, and enforces consent", async () => {
  await deleteDb("iai-encrypted-memory");
  const store = await IaiEncryptedMemoryStore.open("encrypted-user-a");
  try {
    await assert.rejects(store.put({
      userId: "encrypted-user-a", kind: "fact", content: "Private project coordinates",
      source: "user_explicit"
    }), /Vault is locked/);

    await store.createVault("correct horse battery staple");
    const created = await store.put({
      userId: "encrypted-user-a", kind: "fact", content: "Private project coordinates",
      source: "user_explicit", tags: ["confidential-title"], sourceRef: "private-source-ref"
    });
    assert.equal(created.consentStatus, "pending");
    assert.equal((await store.search("coordinates")).length, 0);

    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 2);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    try {
      const tx = db.transaction("memory", "readonly");
      const txDone = new Promise<void>((resolve, reject) => {
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
      const rows = await new Promise<any[]>((resolve, reject) => {
        const request = tx.objectStore("memory").getAll();
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      await txDone;
      const raw = JSON.stringify(rows);
      assert.equal(raw.includes("Private project coordinates"), false);
      assert.equal(raw.includes("confidential-title"), false);
      assert.equal(raw.includes("private-source-ref"), false);
      assert.ok(rows[0].payload.ciphertext);
      assert.equal(rows[0].content, undefined);
      assert.equal(rows[0].tags, undefined);
      assert.equal(rows[0].contentHash, undefined);
    } finally { db.close(); }

    await store.setConsent(created.id, "approved");
    assert.equal((await store.search("coordinates")).length, 1);
    assert.match(await store.activeProjection(), /Private project coordinates/);
    store.close();

    const reopened = await IaiEncryptedMemoryStore.open("encrypted-user-a");
    try {
      await assert.rejects(reopened.list(), /Vault is locked/);
      await assert.rejects(reopened.unlock("incorrect passphrase value"), /Unable to decrypt|OperationError/);
      await reopened.unlock("correct horse battery staple");
      const restored = await reopened.list();
      assert.equal(restored.length, 1);
      assert.equal(restored[0].content, "Private project coordinates");
      assert.deepEqual(restored[0].tags, ["confidential-title"]);
      reopened.lock();
      await assert.rejects(reopened.list(), /Vault is locked/);
    } finally { reopened.close(); }
  } finally { store.close(); }
});

test("legacy migration encrypts records, is idempotent, and leaves source intact", async () => {
  await deleteDb("iai-encrypted-memory");
  await deleteDb("iai-local-core");
  const legacy = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("iai-local-core", 1);
    request.onupgradeneeded = () => {
      const memory = request.result.createObjectStore("memory", { keyPath: "id" });
      memory.createIndex("by-user", "userId");
      request.result.createObjectStore("tombstones", { keyPath: "id" }).createIndex("by-user", "userId");
      request.result.createObjectStore("communicationProfiles", { keyPath: "userId" });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  const legacyRecord = {
    id: "legacy-memory-1", userId: "migration-user", kind: "fact", content: "Legacy private note",
    contentHash: "legacy-hash", source: "user_explicit", confidence: 1, createdAt: 10, updatedAt: 20,
    revision: 1, consentStatus: "approved", tags: ["legacy-title"]
  };
  const legacyWrite = legacy.transaction("memory", "readwrite");
  legacyWrite.objectStore("memory").put(legacyRecord);
  legacyWrite.objectStore("memory").put({
    id: "legacy-deleted-2", userId: "migration-user", kind: "fact", content: "Deleted legacy note",
    contentHash: "deleted-hash", source: "conversation", confidence: 0.8, createdAt: 5, updatedAt: 30,
    revision: 3, consentStatus: "rejected", deletedAt: 30, tags: ["old-private-tag"]
  });
  await new Promise<void>((resolve, reject) => {
    legacyWrite.oncomplete = () => resolve();
    legacyWrite.onerror = () => reject(legacyWrite.error);
    legacyWrite.onabort = () => reject(legacyWrite.error);
  });
    const profileWrite = legacy.transaction("communicationProfiles", "readwrite");
    profileWrite.objectStore("communicationProfiles").put({
      userId: "migration-user", language: "fa", dialect: "Persian",
      accentFeatures: ["precise"], vocabulary: ["surveying"],
      preferredPhrases: ["مختصر و فنی"], formality: 0.8, humorStyle: "none",
      responseLength: "short", tonePreferences: ["direct"],
      confidence: 0.9, updatedAt: 50, consentStatus: "approved"
    });
    await new Promise<void>((resolve, reject) => {
      profileWrite.oncomplete = () => resolve();
      profileWrite.onerror = () => reject(profileWrite.error);
      profileWrite.onabort = () => reject(profileWrite.error);
    });
  legacy.close();

  const encrypted = await IaiEncryptedMemoryStore.open("migration-user");
  try {
    await encrypted.createVault("migration passphrase is secure");
    const first = await encrypted.migrateLegacy();
    assert.deepEqual(first, { migrated: 2, migratedProfiles: 1, alreadyComplete: false });
    const migrated = await encrypted.list();
    const migratedProfile = await encrypted.getCommunicationProfile();
    assert.equal(migratedProfile?.language, "fa");
    assert.equal(migratedProfile?.vocabulary[0], "surveying");
    assert.equal(migrated.length, 1);
    assert.equal(migrated[0].id, "legacy-memory-1");
    assert.equal(migrated[0].content, "Legacy private note");
    assert.equal(migrated[0].consentStatus, "approved");
    assert.deepEqual(migrated[0].tags, ["legacy-title"]);
    assert.deepEqual(await encrypted.migrateLegacy(), { migrated: 2, migratedProfiles: 1, alreadyComplete: true });
    const deletedRows = await encrypted.list();
    assert.equal(deletedRows.some(row => row.id === "legacy-deleted-2"), false);
    const destinationDb = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 2);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    try {
      const read = destinationDb.transaction(["memory", "tombstones"], "readonly");
      const [deleted, tombstone] = await Promise.all([
        new Promise<any>((resolve, reject) => {
          const request = read.objectStore("memory").get("legacy-deleted-2");
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        }),
        new Promise<any>((resolve, reject) => {
          const request = read.objectStore("tombstones").get("legacy-deleted-2");
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        })
      ]);
      assert.equal(deleted.deletedAt, 30);
      assert.equal(tombstone.revision, 3);
    } finally { destinationDb.close(); }

    const source = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("iai-local-core", 1);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    try {
      const tx = source.transaction("memory", "readonly");
      const request = tx.objectStore("memory").get("legacy-memory-1");
      const original = await new Promise<any>((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      assert.equal(original.content, "Legacy private note");
    } finally { source.close(); }
  } finally { encrypted.close(); }
});



test("communication profiles are encrypted and require explicit approval", async () => {
  await deleteDb("iai-encrypted-memory");
  const store = await IaiEncryptedMemoryStore.open("profile-user");
  try {
    await store.createVault("profile encryption test passphrase");
    const profile = {
      userId: "profile-user", language: "fa", dialect: "Persian",
      accentFeatures: ["precise"], vocabulary: ["private-vocabulary"],
      preferredPhrases: ["private-phrase"], formality: 0.8,
      responseLength: "short" as const, tonePreferences: ["direct"],
      confidence: 0.9, updatedAt: 10, consentStatus: "approved" as const
    };
    await assert.rejects(
      store.saveCommunicationProfile({ ...profile, consentStatus: "pending" }),
      /Explicit approval required/
    );
    await assert.rejects(
      store.saveCommunicationProfile({ ...profile, userId: "another-user" }),
      /User scope mismatch/
    );
    await store.saveCommunicationProfile(profile);
    const restored = await store.getCommunicationProfile();
    assert.equal(restored?.vocabulary[0], "private-vocabulary");
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 2);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    try {
      const tx = db.transaction("communicationProfiles", "readonly");
      const row = await new Promise<any>((resolve, reject) => {
        const request = tx.objectStore("communicationProfiles").get("profile-user");
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      const raw = JSON.stringify(row);
      assert.equal(raw.includes("private-vocabulary"), false);
      assert.equal(raw.includes("private-phrase"), false);
      assert.ok(row.payload.ciphertext);
    } finally { db.close(); }
    store.lock();
    await assert.rejects(store.getCommunicationProfile(), /Vault is locked/);
  } finally { store.close(); }
});

test("locked vault cannot change consent or create deletion tombstones", async () => {
  await deleteDb("iai-encrypted-memory");
  const store = await IaiEncryptedMemoryStore.open("locked-mutation-user");
  try {
    await store.createVault("locked mutation test passphrase");
    const record = await store.put({
      userId: "locked-mutation-user", kind: "fact", content: "Must remain pending",
      source: "user_explicit"
    });
    store.lock();
    await assert.rejects(store.setConsent(record.id, "approved"), /Vault is locked/);
    await assert.rejects(store.delete(record.id), /Vault is locked/);
    await store.unlock("locked mutation test passphrase");
    const unchanged = await store.list();
    assert.equal(unchanged.length, 1);
    assert.equal(unchanged[0].consentStatus, "pending");
    assert.equal(unchanged[0].deletedAt, undefined);
  } finally { store.close(); }
});
