const DB_NAME = "iai-local-core";
const DB_VERSION = 1;
const RECORDS = "memory";
const TOMBSTONES = "tombstones";
const USER_ID = "local-preview-user";

function requestResult(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error("IndexedDB request failed"));
  });
}
function transactionDone(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error || new Error("IndexedDB transaction failed"));
    tx.onabort = () => reject(tx.error || new Error("IndexedDB transaction aborted"));
  });
}
async function contentHash(value) {
  const bytes = new TextEncoder().encode(value.normalize("NFC").trim());
  if (globalThis.crypto?.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
  }
  // Non-cryptographic fallback for local-file previews; this is only a deduplication key.
  let h1 = 0x811c9dc5;
  for (const byte of bytes) { h1 ^= byte; h1 = Math.imul(h1, 0x01000193); }
  return "fnv1a-" + (h1 >>> 0).toString(16).padStart(8, "0");
}
function toView(record) {
  const titleTag = (record.tags || []).find(tag => tag.startsWith("iai-title:"));
  return {
    id: record.id,
    title: titleTag ? titleTag.slice(10) : "بدون عنوان",
    text: record.content,
    status: record.consentStatus,
    createdAt: new Date(record.createdAt).toISOString(),
    approvedAt: record.consentStatus === "approved" ? new Date(record.updatedAt).toISOString() : null
  };
}
export class IaiMemoryStore {
  constructor(db, userId = USER_ID) { this.db = db; this.userId = userId; }
  static async open(userId = USER_ID) {
    if (!globalThis.indexedDB) throw new Error("مرورگر از IndexedDB پشتیبانی نمی‌کند.");
    const opening = indexedDB.open(DB_NAME, DB_VERSION);
    opening.onupgradeneeded = () => {
      const db = opening.result;
      if (!db.objectStoreNames.contains(RECORDS)) {
        const store = db.createObjectStore(RECORDS, { keyPath: "id" });
        store.createIndex("by-user", "userId");
        store.createIndex("by-user-hash", ["userId", "contentHash"], { unique: true });
      }
      if (!db.objectStoreNames.contains(TOMBSTONES)) {
        const store = db.createObjectStore(TOMBSTONES, { keyPath: "id" });
        store.createIndex("by-user", "userId");
      }
      if (!db.objectStoreNames.contains("communicationProfiles")) {
        db.createObjectStore("communicationProfiles", { keyPath: "userId" });
      }
    };
    return new IaiMemoryStore(await requestResult(opening), userId);
  }
  async list() {
    const tx = this.db.transaction(RECORDS, "readonly");
    const done = transactionDone(tx);
    const rows = await requestResult(tx.objectStore(RECORDS).index("by-user").getAll(this.userId));
    await done;
    return rows.filter(row => !row.deletedAt).sort((a,b) => b.updatedAt-a.updatedAt).map(toView);
  }
  async add(title, content) {
    const cleanTitle = title.trim();
    const cleanContent = content.normalize("NFC").trim();
    if (!cleanTitle || !cleanContent) throw new Error("عنوان و محتوای حافظه الزامی است.");
    const hash = await contentHash(cleanContent);
    const tx = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const done = transactionDone(tx);
    const store = tx.objectStore(RECORDS);
    const existing = await requestResult(store.index("by-user-hash").get([this.userId, hash]));
    if (existing && !existing.deletedAt) {
      await done;
      throw new Error("این محتوا قبلاً ثبت شده است.");
    }
    const now = Date.now();
    const record = {
      id: existing?.id || (globalThis.crypto?.randomUUID?.() || "mem-" + now + "-" + Math.random().toString(16).slice(2)),
      userId: this.userId, kind: "fact", content: cleanContent, contentHash: hash,
      source: "user_explicit", confidence: 1, createdAt: existing?.createdAt || now,
      updatedAt: now, revision: (existing?.revision || 0) + 1,
      consentStatus: "pending", tags: ["iai-title:" + cleanTitle]
    };
    store.put(record);
    tx.objectStore(TOMBSTONES).delete(record.id);
    await done;
    return toView(record);
  }
  async approve(id) {
    const tx = this.db.transaction(RECORDS, "readwrite");
    const done = transactionDone(tx);
    const store = tx.objectStore(RECORDS);
    const record = await requestResult(store.get(id));
    if (!record || record.userId !== this.userId || record.deletedAt) {
      tx.abort();
      try { await done; } catch {}
      throw new Error("حافظه پیدا نشد.");
    }
    record.consentStatus = "approved";
    record.updatedAt = Date.now();
    record.revision += 1;
    store.put(record);
    await done;
    return toView(record);
  }
  async remove(id) {
    const tx = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const done = transactionDone(tx);
    const store = tx.objectStore(RECORDS);
    const record = await requestResult(store.get(id));
    if (!record || record.userId !== this.userId || record.deletedAt) {
      tx.abort();
      try { await done; } catch {}
      throw new Error("حافظه پیدا نشد.");
    }
    const deletedAt = Date.now();
    record.deletedAt = deletedAt;
    record.updatedAt = deletedAt;
    record.revision += 1;
    store.put(record);
    tx.objectStore(TOMBSTONES).put({ id, userId: this.userId, deletedAt, revision: record.revision });
    await done;
  }
  async export() {
    const tx = this.db.transaction(RECORDS, "readonly");
    const done = transactionDone(tx);
    const rows = await requestResult(tx.objectStore(RECORDS).index("by-user").getAll(this.userId));
    await done;
    return rows;
  }
  async clear() {
    const tx = this.db.transaction([RECORDS, TOMBSTONES, "communicationProfiles"], "readwrite");
    const done = transactionDone(tx);
    const records = tx.objectStore(RECORDS);
    const tombstones = tx.objectStore(TOMBSTONES);
    const profiles = tx.objectStore("communicationProfiles");
    const [recordKeys, tombstoneKeys] = await Promise.all([
      requestResult(records.index("by-user").getAllKeys(this.userId)),
      requestResult(tombstones.index("by-user").getAllKeys(this.userId))
    ]);
    for (const key of recordKeys) records.delete(key);
    for (const key of tombstoneKeys) tombstones.delete(key);
    profiles.delete(this.userId);
    await done;
  }
  close() { this.db.close(); }
}
