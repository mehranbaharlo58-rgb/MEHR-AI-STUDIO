import test from "node:test";
import assert from "node:assert/strict";
import { indexedDB } from "fake-indexeddb";
import { IaiMemoryStore } from "../src/memory-store.ts";

globalThis.indexedDB = indexedDB;

test("TypeScript core enforces consent, user isolation and tombstone restoration", async () => {
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.deleteDatabase("iai-local-core");
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Database deletion blocked"));
  });

  const store = await IaiMemoryStore.open();
  const other = await IaiMemoryStore.open();
  const input = {
    userId: "core-user-a",
    kind: "fact" as const,
    content: "User-approved project context",
    source: "user_explicit" as const
  };

  try {
    const created = await store.put(input);
    assert.equal(created.consentStatus, "pending");
    assert.equal((await store.search("project", input.userId)).length, 0);

    await assert.rejects(
      store.setConsent(created.id, "core-user-b", "approved"),
      /Memory not found/
    );

    const approved = await store.setConsent(created.id, input.userId, "approved");
    assert.equal(approved.consentStatus, "approved");
    assert.equal((await store.search("project", input.userId)).length, 1);
    assert.match(await store.activeProjection(input.userId), /User-approved project context/);

    const tombstone = await store.delete(created.id, input.userId);
    assert.equal(tombstone.revision, approved.revision + 1);
    assert.equal((await store.search("project", input.userId)).length, 0);

    const restored = await store.put(input);
    assert.equal(restored.id, created.id);
    assert.equal(restored.consentStatus, "pending");
    assert.equal(restored.revision, tombstone.revision + 1);

    assert.equal((await store.search("", "core-user-b")).length, 0);
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("iai-local-core", 1);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    try {
      const tx = db.transaction("tombstones", "readonly");
      const done = new Promise<void>((resolve, reject) => {
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
      const request = tx.objectStore("tombstones").get(created.id);
      const currentTombstone = await new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      await done;
      assert.equal(currentTombstone, undefined);
      await store.clearUserData(input.userId);
      assert.equal((await store.exportUser(input.userId)).length, 0);
      assert.equal((await store.exportUser("core-user-b")).length, 0);
    } finally {
      db.close();
    }
  } finally {
    store.close();
    other.close();
  }
});
