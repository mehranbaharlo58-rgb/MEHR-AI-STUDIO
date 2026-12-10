import type {
  CommunicationProfile, MemoryRecord, MemoryTombstone, NewMemoryRecord
} from "./types";

const DB_NAME = "iai-local-core";
const DB_VERSION = 1;
const RECORDS = "memory";
const TOMBSTONES = "tombstones";
const PROFILES = "communicationProfiles";

function req<T>(r: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error ?? new Error("IndexedDB request failed"));
  });
}
function done(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error ?? new Error("IndexedDB transaction failed"));
    tx.onabort = () => reject(tx.error ?? new Error("IndexedDB transaction aborted"));
  });
}
async function hashText(value: string): Promise<string> {
  const data = new TextEncoder().encode(value.normalize("NFC").trim());
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
}

export class IaiMemoryStore {
  private constructor(private readonly db: IDBDatabase) {}

  static async open(): Promise<IaiMemoryStore> {
    if (!globalThis.indexedDB) throw new Error("IndexedDB unavailable");
    const open = indexedDB.open(DB_NAME, DB_VERSION);
    open.onupgradeneeded = () => {
      const db = open.result;
      if (!db.objectStoreNames.contains(RECORDS)) {
        const s = db.createObjectStore(RECORDS, { keyPath: "id" });
        s.createIndex("by-user", "userId");
        s.createIndex("by-user-hash", ["userId", "contentHash"], { unique: true });
      }
      if (!db.objectStoreNames.contains(TOMBSTONES)) {
        const s = db.createObjectStore(TOMBSTONES, { keyPath: "id" });
        s.createIndex("by-user", "userId");
      }
      if (!db.objectStoreNames.contains(PROFILES)) db.createObjectStore(PROFILES, { keyPath: "userId" });
    };
    return new IaiMemoryStore(await req(open));
  }

  async put(input: NewMemoryRecord): Promise<MemoryRecord> {
    const content = input.content.normalize("NFC").trim();
    if (!input.userId.trim() || !content) throw new Error("userId and content are required");
    const contentHash = await hashText(content);
    const tx = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const completed = done(tx);
    const store = tx.objectStore(RECORDS);
    const previous = await req(store.index("by-user-hash").get([input.userId, contentHash])) as MemoryRecord | undefined;
    if (previous && !previous.deletedAt) {
      await completed;
      return previous;
    }
    const now = Date.now();
    const record: MemoryRecord = {
      id: previous?.id ?? crypto.randomUUID(),
      userId: input.userId, kind: input.kind, content, contentHash,
      source: input.source, confidence: Math.min(1, Math.max(0, input.confidence ?? 1)),
      createdAt: previous?.createdAt ?? now, updatedAt: now,
      revision: (previous?.revision ?? 0) + 1,
      consentStatus: "pending",
      sourceRef: input.sourceRef, tags: [...new Set(input.tags ?? [])]
    };
    store.put(record);
    tx.objectStore(TOMBSTONES).delete(record.id);
    await completed;
    return record;
  }

  async setConsent(id: string, userId: string, status: "approved" | "rejected"): Promise<MemoryRecord> {
    const tx = this.db.transaction(RECORDS, "readwrite");
    const completed = done(tx);
    const store = tx.objectStore(RECORDS);
    const record = await req(store.get(id)) as MemoryRecord | undefined;
    if (!record || record.userId !== userId || record.deletedAt) {
      tx.abort(); await completed.catch(() => undefined); throw new Error("Memory not found");
    }
    record.consentStatus = status;
    record.updatedAt = Date.now();
    record.revision += 1;
    store.put(record);
    await completed;
    return record;
  }

  async search(query: string, userId: string, limit = 20): Promise<MemoryRecord[]> {
    const tx = this.db.transaction(RECORDS, "readonly");
    const completed = done(tx);
    const rows = await req(tx.objectStore(RECORDS).index("by-user").getAll(userId)) as MemoryRecord[];
    await completed;
    const terms = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
    return rows.filter(r => !r.deletedAt && r.consentStatus === "approved")
      .map(r => ({ record: r, score: terms.reduce((n, term) =>
        n + (r.content.toLocaleLowerCase().includes(term) ? 1 : 0)
          + (r.tags.some(t => t.toLocaleLowerCase().includes(term)) ? 0.5 : 0), 0) }))
      .filter(x => terms.length === 0 || x.score > 0)
      .sort((a, b) => b.score - a.score || b.record.updatedAt - a.record.updatedAt)
      .slice(0, Math.max(1, limit)).map(x => x.record);
  }

  async delete(id: string, userId: string): Promise<MemoryTombstone> {
    const tx = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const completed = done(tx);
    const store = tx.objectStore(RECORDS);
    const record = await req(store.get(id)) as MemoryRecord | undefined;
    if (!record || record.userId !== userId) {
      tx.abort(); await completed.catch(() => undefined); throw new Error("Memory not found");
    }
    const tombstone = { id, userId, deletedAt: Date.now(), revision: record.revision + 1 };
    record.deletedAt = tombstone.deletedAt;
    record.updatedAt = tombstone.deletedAt;
    record.revision = tombstone.revision;
    store.put(record);
    tx.objectStore(TOMBSTONES).put(tombstone);
    await completed;
    return tombstone;
  }

  async activeProjection(userId: string, maxChars = 6000): Promise<string> {
    const tx = this.db.transaction(RECORDS, "readonly");
    const completed = done(tx);
    const rows = await req(tx.objectStore(RECORDS).index("by-user").getAll(userId)) as MemoryRecord[];
    await completed;
    const priority: Record<MemoryRecord["kind"], number> = {
      profile: 0, preference: 1, project: 2, skill: 3, workflow: 4,
      fact: 5, interaction_summary: 6, document_chunk: 7
    };
    const active = rows.filter(r => !r.deletedAt && r.consentStatus === "approved")
      .sort((a, b) => priority[a.kind] - priority[b.kind] || b.updatedAt - a.updatedAt);
    const lines: string[] = [];
    let size = 0;
    for (const r of active) {
      const line = `- [${r.kind}] ${r.content}`;
      if (size + line.length > maxChars) continue;
      lines.push(line); size += line.length;
    }
    return lines.join("\n");
  }

  async saveCommunicationProfile(profile: CommunicationProfile): Promise<void> {
    if (profile.consentStatus !== "approved") throw new Error("Explicit approval required");
    if (!profile.userId.trim() || !profile.language.trim()) throw new Error("Invalid profile");
    if (profile.formality < 0 || profile.formality > 1 || profile.confidence < 0 || profile.confidence > 1)
      throw new Error("Profile values out of range");
    const tx = this.db.transaction(PROFILES, "readwrite");
    const completed = done(tx);
    tx.objectStore(PROFILES).put({ ...profile, updatedAt: Date.now() });
    await completed;
  }

  async getCommunicationProfile(userId: string): Promise<CommunicationProfile | undefined> {
    const tx = this.db.transaction(PROFILES, "readonly");
    const completed = done(tx);
    const profile = await req(tx.objectStore(PROFILES).get(userId)) as CommunicationProfile | undefined;
    await completed;
    return profile;
  }

  async exportUser(userId: string): Promise<MemoryRecord[]> {
    const tx = this.db.transaction(RECORDS, "readonly");
    const completed = done(tx);
    const rows = await req(tx.objectStore(RECORDS).index("by-user").getAll(userId)) as MemoryRecord[];
    await completed;
    return rows;
  }

  async clearUserData(userId: string): Promise<void> {
    if (!userId.trim()) throw new Error("userId is required");
    const tx = this.db.transaction([RECORDS, TOMBSTONES, PROFILES], "readwrite");
    const completed = done(tx);
    const records = tx.objectStore(RECORDS);
    const tombstones = tx.objectStore(TOMBSTONES);
    const profiles = tx.objectStore(PROFILES);
    const recordKeys = await req(records.index("by-user").getAllKeys(userId)) as IDBValidKey[];
    const tombstoneKeys = await req(tombstones.index("by-user").getAllKeys(userId)) as IDBValidKey[];
    for (const key of recordKeys) records.delete(key);
    for (const key of tombstoneKeys) tombstones.delete(key);
    profiles.delete(userId);
    await completed;
  }

  close(): void { this.db.close(); }
}
