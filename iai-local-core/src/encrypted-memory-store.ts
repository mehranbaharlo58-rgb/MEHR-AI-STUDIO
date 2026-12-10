import { IaiCryptoVault, type VaultMetadata, type EncryptedPayload } from "./crypto-vault";
import type { MemoryKind, MemorySource, ConsentStatus, MemoryRecord, NewMemoryRecord, MemoryTombstone } from "./types";

const DB_NAME = "iai-encrypted-memory";
const DB_VERSION = 1;
const RECORDS = "memory";
const VAULTS = "vaults";
const TOMBSTONES = "tombstones";
const MIGRATIONS = "migrations";

interface StoredRecord {
  id: string; userId: string; kind: MemoryKind; source: MemorySource;
  confidence: number; createdAt: number; updatedAt: number; revision: number;
  consentStatus: ConsentStatus; deletedAt?: number;
  payload: EncryptedPayload;
}
interface PrivateFields { content: string; tags: string[]; sourceRef?: string }
interface VaultRow { userId: string; metadata: VaultMetadata; verifier: EncryptedPayload }
interface MigrationRow { userId: string; source: string; completedAt: number; recordCount: number }
interface LegacyRecord extends MemoryRecord {}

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
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value.normalize("NFC").trim()));
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
}
function aad(userId: string, id: string): string { return `iai-memory:v1:${userId}:${id}`; }

export class IaiEncryptedMemoryStore {
  private readonly vault = new IaiCryptoVault();
  private constructor(private readonly db: IDBDatabase, readonly userId: string) {}

  static async open(userId: string): Promise<IaiEncryptedMemoryStore> {
    if (!userId.trim()) throw new Error("userId is required");
    if (!globalThis.indexedDB) throw new Error("IndexedDB unavailable");
    const open = indexedDB.open(DB_NAME, DB_VERSION);
    open.onupgradeneeded = () => {
      const db = open.result;
      if (!db.objectStoreNames.contains(RECORDS)) {
        const s = db.createObjectStore(RECORDS, { keyPath: "id" });
        s.createIndex("by-user", "userId");
      }
      if (!db.objectStoreNames.contains(VAULTS)) db.createObjectStore(VAULTS, { keyPath: "userId" });
      if (!db.objectStoreNames.contains(TOMBSTONES)) {
        const s = db.createObjectStore(TOMBSTONES, { keyPath: "id" });
        s.createIndex("by-user", "userId");
      }
      if (!db.objectStoreNames.contains(MIGRATIONS)) db.createObjectStore(MIGRATIONS, { keyPath: "userId" });
    };
    return new IaiEncryptedMemoryStore(await req(open), userId);
  }

  get isUnlocked(): boolean { return this.vault.isUnlocked; }

  async createVault(passphrase: string): Promise<void> {
    const tx = this.db.transaction(VAULTS, "readonly");
    const completed = done(tx);
    const existing = await req(tx.objectStore(VAULTS).get(this.userId)) as VaultRow | undefined;
    await completed;
    if (existing) throw new Error("Vault already exists; unlock it instead");
    const metadata = await this.vault.create(passphrase);
    const verifier = await this.vault.encrypt("IAI_VAULT_OK", `iai-vault-check:${this.userId}`);
    const write = this.db.transaction(VAULTS, "readwrite");
    const writeDone = done(write);
    write.objectStore(VAULTS).add({ userId: this.userId, metadata, verifier } satisfies VaultRow);
    await writeDone;
  }

  async unlock(passphrase: string): Promise<void> {
    const tx = this.db.transaction(VAULTS, "readonly");
    const completed = done(tx);
    const row = await req(tx.objectStore(VAULTS).get(this.userId)) as VaultRow | undefined;
    await completed;
    if (!row) throw new Error("Vault not initialized");
    await this.vault.unlock(passphrase, row.metadata);
    try {
      const check = await this.vault.decrypt(row.verifier, `iai-vault-check:${this.userId}`);
      if (check !== "IAI_VAULT_OK") throw new Error("Vault verification failed");
    } catch (error) {
      this.vault.lock();
      throw error;
    }
  }

  lock(): void { this.vault.lock(); }

  async put(input: NewMemoryRecord): Promise<MemoryRecord> {
    this.assertUnlocked();
    if (input.userId !== this.userId) throw new Error("User scope mismatch");
    const content = input.content.normalize("NFC").trim();
    if (!content) throw new Error("content is required");

    const read = this.db.transaction(RECORDS, "readonly");
    const readDone = done(read);
    const userRows = await req(read.objectStore(RECORDS).index("by-user").getAll(this.userId)) as StoredRecord[];
    await readDone;
    let previous: StoredRecord | undefined;
    for (const candidate of userRows) {
      if ((await this.decode(candidate)).content === content) {
        if (!candidate.deletedAt) return this.decode(candidate);
        previous = candidate;
        break;
      }
    }

    const now = Date.now();
    const id = previous?.id ?? crypto.randomUUID();
    const privateFields: PrivateFields = { content, tags: [...new Set(input.tags ?? [])], sourceRef: input.sourceRef };
    const payload = await this.vault.encrypt(JSON.stringify(privateFields), aad(this.userId, id));
    const record: StoredRecord = {
      id, userId: this.userId, kind: input.kind, source: input.source,
      confidence: Math.min(1, Math.max(0, input.confidence ?? 1)),
      createdAt: previous?.createdAt ?? now, updatedAt: now,
      revision: (previous?.revision ?? 0) + 1, consentStatus: "pending",
      payload
    };
    const write = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const writeDone = done(write);
    write.objectStore(RECORDS).put(record);
    write.objectStore(TOMBSTONES).delete(id);
    await writeDone;
    return this.decode(record);
  }

