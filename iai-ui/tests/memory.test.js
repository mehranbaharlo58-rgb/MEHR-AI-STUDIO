import test from "node:test";
import assert from "node:assert/strict";
import { indexedDB } from "fake-indexeddb";

globalThis.indexedDB = indexedDB;

const { IaiMemoryStore } = await import("../iai-memory.js");

test("memory lifecycle is approval-gated, user-scoped and tombstone-aware", async () => {
  await new Promise((resolve, reject) => {
    const request = indexedDB.deleteDatabase("iai-local-core");
    request.onsuccess = resolve;
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Database deletion blocked"));
  });

  await new Promise((resolve, reject) => {
    const request = indexedDB.deleteDatabase("iai-encrypted-memory");
    request.onsuccess = resolve;
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Encrypted database deletion blocked"));
  });
  const store = await IaiMemoryStore.open("user-a");
  const otherUserStore = await IaiMemoryStore.open("user-b");
  try {
    await store.createVault("user a test vault passphrase");
    await otherUserStore.createVault("user b test vault passphrase");
    const created = await store.add("عنوان آزمون", "محتوای حافظه برای آزمون");
    assert.equal(created.status, "pending");
    assert.equal(created.title, "عنوان آزمون");

    const pending = await store.list();
    assert.equal(pending.length, 1);
    assert.equal((await otherUserStore.list()).length, 0);
    await assert.rejects(otherUserStore.approve(created.id), /Memory not found/);
    const otherRecord = await otherUserStore.add("حافظه کاربر دوم", "محتوای مستقل کاربر دوم");
    assert.equal(otherRecord.status, "pending");
    assert.equal((await store.list()).length, 1);
    assert.equal((await otherUserStore.list()).length, 1);
    assert.equal(pending[0].status, "pending");
    assert.equal((await store.search("محتوای")).length, 0);

    await assert.rejects(
      store.add("عنوان تکراری", "محتوای حافظه برای آزمون"),
      /قبلاً ثبت شده/
    );

    const approved = await store.approve(created.id);
    assert.equal(approved.status, "approved");
    assert.equal((await store.list())[0].status, "approved");
    assert.equal((await store.search("محتوای")).length, 1);
    assert.match(await store.activeProjection(), /محتوای حافظه/);

    await store.remove(created.id);
    assert.equal((await store.list()).length, 0);

    const exportedAfterDelete = await store.export();
    assert.equal(exportedAfterDelete.length, 1);
    assert.ok(exportedAfterDelete[0].deletedAt);

    const recreated = await store.add("عنوان دوباره", "محتوای حافظه برای آزمون");
    assert.equal(recreated.id, created.id);
    assert.equal(recreated.status, "pending");
    assert.equal((await store.list()).length, 1);

    const db = await new Promise((resolve, reject) => { const request = indexedDB.open("iai-encrypted-memory", 3); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); });
    const tx = db.transaction("tombstones", "readonly");
    const txDone = new Promise((resolve, reject) => {
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
    const tombstoneRequest = tx.objectStore("tombstones").get(created.id);
    const tombstone = await new Promise((resolve, reject) => {
      tombstoneRequest.onsuccess = () => resolve(tombstoneRequest.result);
      tombstoneRequest.onerror = () => reject(tombstoneRequest.error);
    });
    await txDone;
    assert.equal(tombstone, undefined);
    db.close();

    await store.clear();
    assert.equal(await store.hasVault(), false);
    await assert.rejects(store.list(), /Vault is locked/);
    const clearedDb = await new Promise((resolve, reject) => {
      const request = indexedDB.open("iai-encrypted-memory", 3);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const clearedTx = clearedDb.transaction("memory", "readonly");
    const remaining = await new Promise((resolve, reject) => {
      const request = clearedTx.objectStore("memory").index("by-user").getAll("user-a");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    assert.equal(remaining.length, 0);
    clearedDb.close();
    assert.equal((await otherUserStore.list()).length, 1);
  } finally {
    store.close();
    otherUserStore.close();
  }
});
