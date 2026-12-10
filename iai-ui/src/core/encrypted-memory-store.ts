import { IaiCryptoVault, type VaultMetadata, type EncryptedPayload } from "./crypto-vault.js";
import type { MemoryKind, MemorySource, ConsentStatus, MemoryRecord, NewMemoryRecord, MemoryTombstone, CommunicationProfile } from "./types";

const DB_NAME = "iai-encrypted-memory";
const DB_VERSION = 3;
const RECORDS = "memory";
const VAULTS = "vaults";
const TOMBSTONES = "tombstones";
const MIGRATIONS = "migrations";
const PROFILES = "communicationProfiles";
const APP_DATA = "appData";

interface StoredRecord {
  id: string;
  userId: string;
  kind: MemoryKind;
  source: MemorySource;
  confidence: number;
  createdAt: number;
  updatedAt: number;
  revision: number;
  consentStatus: ConsentStatus;
  deletedAt?: number;
  payload: EncryptedPayload;
}
interface PrivateFields { content: string; tags: string[]; sourceRef?: string }
interface VaultRow { userId: string; metadata: VaultMetadata; verifier: EncryptedPayload }
interface MigrationRow { userId: string; source: string; completedAt: number; recordCount: number; migratedProfiles: number }
interface StoredProfile { userId: string; updatedAt: number; consentStatus: "approved"; payload: EncryptedPayload }
interface StoredAppData { userId: string; key: string; updatedAt: number; payload: EncryptedPayload }
interface LegacyRecord extends MemoryRecord {}
export interface IaiBackupSnapshot {
  format: "iai-user-data";
  version: 1;
  userId: string;
  createdAt: string;
  memories: MemoryRecord[];
  tombstones: MemoryTombstone[];
  profile?: CommunicationProfile;
  appData: Array<{ key: string; value: unknown }>;
}

function req<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("IndexedDB request failed"));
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
  const normalized = new TextEncoder().encode(value.normalize("NFC").trim());
  const digest = await crypto.subtle.digest("SHA-256", normalized);
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}
function aad(userId: string, id: string): string {
  return "iai-memory:v1:" + userId + ":" + id;
}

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
        const records = db.createObjectStore(RECORDS, { keyPath: "id" });
        records.createIndex("by-user", "userId");
      }
      if (!db.objectStoreNames.contains(VAULTS)) db.createObjectStore(VAULTS, { keyPath: "userId" });
      if (!db.objectStoreNames.contains(TOMBSTONES)) {
        const tombstones = db.createObjectStore(TOMBSTONES, { keyPath: "id" });
        tombstones.createIndex("by-user", "userId");
      }
      if (!db.objectStoreNames.contains(MIGRATIONS)) db.createObjectStore(MIGRATIONS, { keyPath: "userId" });
      if (!db.objectStoreNames.contains(PROFILES)) db.createObjectStore(PROFILES, { keyPath: "userId" });
      if (!db.objectStoreNames.contains(APP_DATA)) {
        const appData = db.createObjectStore(APP_DATA, { keyPath: ["userId", "key"] });
        appData.createIndex("by-user", "userId");
      }
    };
    return new IaiEncryptedMemoryStore(await req(open), userId);
  }

  get isUnlocked(): boolean { return this.vault.isUnlocked; }

  async hasVault(): Promise<boolean> {
    const tx = this.db.transaction(VAULTS, "readonly");
    const completed = done(tx);
    const row = await req(tx.objectStore(VAULTS).get(this.userId)) as VaultRow | undefined;
    await completed;
    return Boolean(row);
  }

  async createVault(passphrase: string): Promise<void> {
    const read = this.db.transaction(VAULTS, "readonly");
    const readDone = done(read);
    const existing = await req(read.objectStore(VAULTS).get(this.userId)) as VaultRow | undefined;
    await readDone;
    if (existing) throw new Error("Vault already exists; unlock it instead");

    const metadata = await this.vault.create(passphrase);
    const verifier = await this.vault.encrypt("IAI_VAULT_OK", "iai-vault-check:" + this.userId);
    const write = this.db.transaction(VAULTS, "readwrite");
    const writeDone = done(write);
    write.objectStore(VAULTS).add({ userId: this.userId, metadata, verifier } satisfies VaultRow);
    await writeDone;
  }

  async unlock(passphrase: string): Promise<void> {
    const read = this.db.transaction(VAULTS, "readonly");
    const readDone = done(read);
    const row = await req(read.objectStore(VAULTS).get(this.userId)) as VaultRow | undefined;
    await readDone;
    if (!row) throw new Error("Vault not initialized");
    await this.vault.unlock(passphrase, row.metadata);
    try {
      const check = await this.vault.decrypt(row.verifier, "iai-vault-check:" + this.userId);
      if (check !== "IAI_VAULT_OK") throw new Error("Vault verification failed");
    } catch (error) {
      this.vault.lock();
      throw error;
    }
  }

  lock(): void { this.vault.lock(); }


  async saveCommunicationProfile(profile: CommunicationProfile): Promise<void> {
    this.assertUnlocked();
    if (profile.userId !== this.userId) throw new Error("User scope mismatch");
    if (profile.consentStatus !== "approved") throw new Error("Explicit approval required");
    if (!profile.language.trim() || profile.formality < 0 || profile.formality > 1 ||
        profile.confidence < 0 || profile.confidence > 1) throw new Error("Invalid communication profile");
    const normalized: CommunicationProfile = {
      ...profile,
      language: profile.language.trim(),
      accentFeatures: [...profile.accentFeatures],
      vocabulary: [...profile.vocabulary],
      preferredPhrases: [...profile.preferredPhrases],
      tonePreferences: [...profile.tonePreferences],
      updatedAt: Date.now()
    };
    const payload = await this.vault.encrypt(JSON.stringify(normalized), "iai-profile:v1:" + this.userId);
    const tx = this.db.transaction(PROFILES, "readwrite");
    const completed = done(tx);
    tx.objectStore(PROFILES).put({
      userId: this.userId, updatedAt: normalized.updatedAt,
      consentStatus: "approved", payload
    } satisfies StoredProfile);
    await completed;
  }

  async getCommunicationProfile(): Promise<CommunicationProfile | undefined> {
    this.assertUnlocked();
    const tx = this.db.transaction(PROFILES, "readonly");
    const completed = done(tx);
    const row = await req(tx.objectStore(PROFILES).get(this.userId)) as StoredProfile | undefined;
    await completed;
    if (!row) return undefined;
    const decoded = await this.vault.decrypt(row.payload, "iai-profile:v1:" + this.userId);
    return JSON.parse(decoded) as CommunicationProfile;
  }

  async saveAppData(key: string, value: unknown): Promise<void> {
    this.assertUnlocked();
    if (!key.trim() || key.length > 120) throw new Error("Invalid app data key");
    const serialized = JSON.stringify(value);
    if (serialized === undefined) throw new Error("App data must be JSON-serializable");
    const payload = await this.vault.encrypt(serialized, "iai-app-data:v1:" + this.userId + ":" + key);
    const tx = this.db.transaction(APP_DATA, "readwrite");
    const completed = done(tx);
    tx.objectStore(APP_DATA).put({
      userId: this.userId, key, updatedAt: Date.now(), payload
    } satisfies StoredAppData);
    await completed;
  }

  async getAppData<T = unknown>(key: string): Promise<T | undefined> {
    this.assertUnlocked();
    const tx = this.db.transaction(APP_DATA, "readonly");
    const completed = done(tx);
    const row = await req(tx.objectStore(APP_DATA).get([this.userId, key])) as StoredAppData | undefined;
    await completed;
    if (!row) return undefined;
    const decoded = await this.vault.decrypt(row.payload, "iai-app-data:v1:" + this.userId + ":" + key);
    return JSON.parse(decoded) as T;
  }

  async deleteAppData(key: string): Promise<void> {
    this.assertUnlocked();
    const tx = this.db.transaction(APP_DATA, "readwrite");
    const completed = done(tx);
    tx.objectStore(APP_DATA).delete([this.userId, key]);
    await completed;
  }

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
        previous ??= candidate;
      }
    }

    const now = Date.now();
    const id = previous?.id ?? crypto.randomUUID();
    const privateFields: PrivateFields = {
      content,
      tags: [...new Set(input.tags ?? [])],
      sourceRef: input.sourceRef
    };
    const payload = await this.vault.encrypt(JSON.stringify(privateFields), aad(this.userId, id));
    const record: StoredRecord = {
      id,
      userId: this.userId,
      kind: input.kind,
      source: input.source,
      confidence: Math.min(1, Math.max(0, input.confidence ?? 1)),
      createdAt: previous?.createdAt ?? now,
      updatedAt: now,
      revision: (previous?.revision ?? 0) + 1,
      consentStatus: "pending",
      payload
    };

    const write = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const writeDone = done(write);
    write.objectStore(RECORDS).put(record);
    write.objectStore(TOMBSTONES).delete(id);
    await writeDone;
    return this.decode(record);
  }

  async list(): Promise<MemoryRecord[]> {
    this.assertUnlocked();
    const tx = this.db.transaction(RECORDS, "readonly");
    const completed = done(tx);
    const rows = await req(tx.objectStore(RECORDS).index("by-user").getAll(this.userId)) as StoredRecord[];
    await completed;
    const active = rows.filter(row => !row.deletedAt).sort((a, b) => b.updatedAt - a.updatedAt);
    return Promise.all(active.map(row => this.decode(row)));
  }

  async search(query: string, limit = 20): Promise<MemoryRecord[]> {
    const terms = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const rows = await this.list();
    return rows
      .filter(record => record.consentStatus === "approved")
      .map(record => ({
        record,
        score: terms.reduce((score, term) =>
          score
            + (record.content.toLocaleLowerCase().includes(term) ? 1 : 0)
            + (record.tags.some(tag => tag.toLocaleLowerCase().includes(term)) ? 0.5 : 0), 0)
      }))
      .filter(item => terms.length === 0 || item.score > 0)
      .sort((a, b) => b.score - a.score || b.record.updatedAt - a.record.updatedAt)
      .slice(0, Math.max(1, limit))
      .map(item => item.record);
  }

  async setConsent(id: string, status: "approved" | "rejected"): Promise<MemoryRecord> {
    this.assertUnlocked();
    const tx = this.db.transaction(RECORDS, "readwrite");
    const completed = done(tx);
    const store = tx.objectStore(RECORDS);
    const row = await req(store.get(id)) as StoredRecord | undefined;
    if (!row || row.userId !== this.userId || row.deletedAt) {
      tx.abort();
      await completed.catch(() => undefined);
      throw new Error("Memory not found");
    }
    row.consentStatus = status;
    row.updatedAt = Date.now();
    row.revision += 1;
    store.put(row);
    await completed;
    return this.decode(row);
  }

  async delete(id: string): Promise<MemoryTombstone> {
    this.assertUnlocked();
    const tx = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
    const completed = done(tx);
    const store = tx.objectStore(RECORDS);
    const row = await req(store.get(id)) as StoredRecord | undefined;
    if (!row || row.userId !== this.userId) {
      tx.abort();
      await completed.catch(() => undefined);
      throw new Error("Memory not found");
    }
    const tombstone: MemoryTombstone = {
      id,
      userId: this.userId,
      deletedAt: Date.now(),
      revision: row.revision + 1
    };
    row.deletedAt = tombstone.deletedAt;
    row.updatedAt = tombstone.deletedAt;
    row.revision = tombstone.revision;
    store.put(row);
    tx.objectStore(TOMBSTONES).put(tombstone);
    await completed;
    return tombstone;
  }

  async activeProjection(maxChars = 6000): Promise<string> {
    const priority: Record<MemoryKind, number> = {
      profile: 0, preference: 1, project: 2, skill: 3, workflow: 4,
      fact: 5, interaction_summary: 6, document_chunk: 7
    };
    const rows = (await this.list())
      .filter(record => record.consentStatus === "approved")
      .sort((a, b) => priority[a.kind] - priority[b.kind] || b.updatedAt - a.updatedAt);
    const lines: string[] = [];
    let size = 0;
    for (const record of rows) {
      const line = "- [" + record.kind + "] " + record.content;
      if (size + line.length > maxChars) continue;
      lines.push(line);
      size += line.length;
    }
    return lines.join("\n");
  }

  async exportUser(): Promise<MemoryRecord[]> {
    this.assertUnlocked();
    const tx = this.db.transaction(RECORDS, "readonly");
    const completed = done(tx);
    const rows = await req(tx.objectStore(RECORDS).index("by-user").getAll(this.userId)) as StoredRecord[];
    await completed;
    rows.sort((a, b) => b.updatedAt - a.updatedAt);
    return Promise.all(rows.map(row => this.decode(row)));
  }

  async createBackupSnapshot(): Promise<IaiBackupSnapshot> {
    this.assertUnlocked();
    const memories = await this.exportUser();
    const tombstoneTx = this.db.transaction(TOMBSTONES, "readonly");
    const tombstoneDone = done(tombstoneTx);
    const tombstones = await req(tombstoneTx.objectStore(TOMBSTONES).index("by-user").getAll(this.userId)) as MemoryTombstone[];
    await tombstoneDone;
    const profile = await this.getCommunicationProfile();
    const appTx = this.db.transaction(APP_DATA, "readonly");
    const appDone = done(appTx);
    const appRows = await req(appTx.objectStore(APP_DATA).index("by-user").getAll(this.userId)) as StoredAppData[];
    await appDone;
    const appData = await Promise.all(appRows.map(async row => ({
      key: row.key,
      value: JSON.parse(await this.vault.decrypt(row.payload, "iai-app-data:v1:" + this.userId + ":" + row.key)) as unknown
    })));
    return { format: "iai-user-data", version: 1, userId: this.userId, createdAt: new Date().toISOString(), memories, tombstones, profile, appData };
  }

  async restoreBackupSnapshot(snapshot: IaiBackupSnapshot): Promise<{ memories: number; tombstones: number; appData: number; profile: boolean }> {
    this.assertUnlocked();
    if (!snapshot || snapshot.format !== "iai-user-data" || snapshot.version !== 1 ||
        snapshot.userId !== this.userId || !Array.isArray(snapshot.memories) ||
        !Array.isArray(snapshot.tombstones) || !Array.isArray(snapshot.appData) ||
        !Number.isFinite(Date.parse(snapshot.createdAt))) throw new Error("Backup snapshot is invalid or belongs to another user");

    const check = this.db.transaction([RECORDS, TOMBSTONES, PROFILES, APP_DATA], "readonly");
    const checkDone = done(check);
    const [existingRecords, existingTombstones, existingProfile, existingAppData] = await Promise.all([
      req(check.objectStore(RECORDS).index("by-user").getAllKeys(this.userId)),
      req(check.objectStore(TOMBSTONES).index("by-user").getAllKeys(this.userId)),
      req(check.objectStore(PROFILES).get(this.userId)),
      req(check.objectStore(APP_DATA).index("by-user").getAllKeys(this.userId))
    ]);
    await checkDone;
    if ((existingRecords as IDBValidKey[]).length || (existingTombstones as IDBValidKey[]).length || existingProfile ||
        (existingAppData as IDBValidKey[]).length) throw new Error("Restore requires an empty user data space; existing data was not changed");

    const seenIds = new Set<string>();
    const preparedRecords: StoredRecord[] = [];
    for (const record of snapshot.memories) {
      if (!record || record.userId !== this.userId || !record.id || seenIds.has(record.id) ||
          typeof record.content !== "string" || !record.content.trim() || !Array.isArray(record.tags) ||
          !Number.isFinite(record.createdAt) || !Number.isFinite(record.updatedAt) || !Number.isInteger(record.revision) ||
          !["pending", "approved", "rejected"].includes(record.consentStatus)) throw new Error("Backup memory record failed validation");
      seenIds.add(record.id);
      const fields: PrivateFields = { content: record.content.normalize("NFC").trim(), tags: [...new Set(record.tags)], sourceRef: record.sourceRef };
      const payload = await this.vault.encrypt(JSON.stringify(fields), aad(this.userId, record.id));
      const verified = JSON.parse(await this.vault.decrypt(payload, aad(this.userId, record.id))) as PrivateFields;
      if (verified.content !== fields.content) throw new Error("Backup memory verification failed");
      preparedRecords.push({
        id: record.id, userId: this.userId, kind: record.kind, source: record.source, confidence: record.confidence,
        createdAt: record.createdAt, updatedAt: record.updatedAt, revision: record.revision,
        consentStatus: record.consentStatus, deletedAt: record.deletedAt, payload
      });
    }
    const preparedTombstones: MemoryTombstone[] = snapshot.tombstones.map(item => {
      if (!item || item.userId !== this.userId || !item.id || !Number.isFinite(item.deletedAt) || !Number.isInteger(item.revision)) {
        throw new Error("Backup tombstone failed validation");
      }
      return { id: item.id, userId: this.userId, deletedAt: item.deletedAt, revision: item.revision };
    });
    if (new Set(preparedTombstones.map(item => item.id)).size !== preparedTombstones.length) throw new Error("Backup contains duplicate tombstones");
    if (snapshot.profile && (snapshot.profile.userId !== this.userId || snapshot.profile.consentStatus !== "approved")) {
      throw new Error("Backup profile failed consent or identity validation");
    }
    const preparedProfile: StoredProfile | undefined = snapshot.profile ? {
      userId: this.userId, updatedAt: snapshot.profile.updatedAt, consentStatus: "approved",
      payload: await this.vault.encrypt(JSON.stringify(snapshot.profile), "iai-profile:v1:" + this.userId)
    } : undefined;
    const preparedAppData: StoredAppData[] = [];
    const seenKeys = new Set<string>();
    for (const item of snapshot.appData) {
      if (!item || typeof item.key !== "string" || !item.key.trim() || item.key.length > 120 || seenKeys.has(item.key)) {
        throw new Error("Backup app data failed validation");
      }
      seenKeys.add(item.key);
      const serialized = JSON.stringify(item.value);
      if (serialized === undefined) throw new Error("Backup app data is not JSON-serializable");
      preparedAppData.push({
        userId: this.userId, key: item.key, updatedAt: Date.now(),
        payload: await this.vault.encrypt(serialized, "iai-app-data:v1:" + this.userId + ":" + item.key)
      });
    }
    const tx = this.db.transaction([RECORDS, TOMBSTONES, PROFILES, APP_DATA], "readwrite");
    const completed = done(tx);
    preparedRecords.forEach(item => tx.objectStore(RECORDS).add(item));
    preparedTombstones.forEach(item => tx.objectStore(TOMBSTONES).add(item));
    if (preparedProfile) tx.objectStore(PROFILES).add(preparedProfile);
    preparedAppData.forEach(item => tx.objectStore(APP_DATA).add(item));
    await completed;
    return { memories: preparedRecords.length, tombstones: preparedTombstones.length, appData: preparedAppData.length, profile: Boolean(preparedProfile) };
  }

  async migrateLegacy(sourceDatabase = "iai-local-core"): Promise<{ migrated: number; migratedProfiles: number; alreadyComplete: boolean }> {
    this.assertUnlocked();
    if (sourceDatabase === DB_NAME) throw new Error("Source and destination databases must differ");

    const markerRead = this.db.transaction(MIGRATIONS, "readonly");
    const markerDone = done(markerRead);
    const marker = await req(markerRead.objectStore(MIGRATIONS).get(this.userId)) as MigrationRow | undefined;
    await markerDone;
    if (marker?.source === sourceDatabase) {
      return { migrated: marker.recordCount, migratedProfiles: marker.migratedProfiles ?? 0, alreadyComplete: true };
    }

    const legacyDb = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(sourceDatabase);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error("Legacy database open failed"));
      request.onupgradeneeded = () => { request.transaction?.abort(); };
    });

    let legacyRows: LegacyRecord[];
    let legacyProfile: CommunicationProfile | undefined;
    try {
      if (!legacyDb.objectStoreNames.contains("memory")) throw new Error("Legacy memory store not found");
      const read = legacyDb.transaction("memory", "readonly");
      const readDone = done(read);
      legacyRows = await req(read.objectStore("memory").index("by-user").getAll(this.userId)) as LegacyRecord[];
      await readDone;
      if (legacyDb.objectStoreNames.contains("communicationProfiles")) {
        const profileRead = legacyDb.transaction("communicationProfiles", "readonly");
        const profileDone = done(profileRead);
        legacyProfile = await req(profileRead.objectStore("communicationProfiles").get(this.userId)) as CommunicationProfile | undefined;
        await profileDone;
      }
    } finally {
      legacyDb.close();
    }

    let migrated = 0;
    for (const old of legacyRows) {
      if (old.userId !== this.userId || !old.id || typeof old.content !== "string" || !old.content.trim()) {
        throw new Error("Legacy record failed identity or content validation");
      }
      const privateFields: PrivateFields = {
        content: old.content.normalize("NFC").trim(),
        tags: Array.isArray(old.tags) ? [...new Set(old.tags)] : [],
        sourceRef: old.sourceRef
      };
      const payload = await this.vault.encrypt(JSON.stringify(privateFields), aad(this.userId, old.id));

      const existingRead = this.db.transaction(RECORDS, "readonly");
      const existingDone = done(existingRead);
      const existing = await req(existingRead.objectStore(RECORDS).get(old.id)) as StoredRecord | undefined;
      await existingDone;
      if (existing) {
        if (existing.userId !== this.userId ||
            (await this.decode(existing)).content !== privateFields.content) {
          throw new Error("Migration record ID conflict; legacy data was left untouched");
        }
      } else {
        const record: StoredRecord = {
          id: old.id,
          userId: this.userId,
          kind: old.kind,
          source: old.source,
          confidence: old.confidence,
          createdAt: old.createdAt,
          updatedAt: old.updatedAt,
          revision: old.revision,
          consentStatus: old.consentStatus,
          deletedAt: old.deletedAt,
          payload
        };
        const write = this.db.transaction([RECORDS, TOMBSTONES], "readwrite");
        const writeDone = done(write);
        write.objectStore(RECORDS).add(record);
        if (old.deletedAt) {
          write.objectStore(TOMBSTONES).put({
            id: old.id,
            userId: this.userId,
            deletedAt: old.deletedAt,
            revision: old.revision
          } satisfies MemoryTombstone);
        }
        await writeDone;
      }
      migrated += 1;
    }

    const verifyRead = this.db.transaction(RECORDS, "readonly");
    const verifyDone = done(verifyRead);
    const destinationRows = await req(
      verifyRead.objectStore(RECORDS).index("by-user").getAll(this.userId)
    ) as StoredRecord[];
    await verifyDone;
    const destinationById = new Map(destinationRows.map(row => [row.id, row]));
    for (const old of legacyRows) {
      const destination = destinationById.get(old.id);
      if (!destination) throw new Error("Migration verification failed; legacy data was left untouched");
      const decoded = await this.decode(destination);
      if (decoded.content !== old.content.normalize("NFC").trim() ||
          decoded.consentStatus !== old.consentStatus ||
          decoded.deletedAt !== old.deletedAt) {
        throw new Error("Migration verification mismatch; legacy data was left untouched");
      }
    }

    let migratedProfiles = 0;
    if (legacyProfile?.consentStatus === "approved") {
      await this.saveCommunicationProfile(legacyProfile);
      const verifiedProfile = await this.getCommunicationProfile();
      if (!verifiedProfile ||
          verifiedProfile.userId !== legacyProfile.userId ||
          verifiedProfile.language !== legacyProfile.language ||
          verifiedProfile.consentStatus !== "approved" ||
          JSON.stringify(verifiedProfile.vocabulary) !== JSON.stringify(legacyProfile.vocabulary) ||
          JSON.stringify(verifiedProfile.preferredPhrases) !== JSON.stringify(legacyProfile.preferredPhrases)) {
        throw new Error("Profile migration verification failed; legacy data was left untouched");
      }
      migratedProfiles = 1;
    }

    const write = this.db.transaction(MIGRATIONS, "readwrite");
    const writeDone = done(write);
    write.objectStore(MIGRATIONS).put({
      userId: this.userId,
      source: sourceDatabase,
      completedAt: Date.now(),
      recordCount: migrated,
      migratedProfiles
    } satisfies MigrationRow);
    await writeDone;
    return { migrated, migratedProfiles, alreadyComplete: false };
  }

  async clearUserData(): Promise<void> {
    const tx = this.db.transaction([RECORDS, TOMBSTONES, VAULTS, MIGRATIONS, PROFILES, APP_DATA], "readwrite");
    const completed = done(tx);
    const records = tx.objectStore(RECORDS);
    const tombstones = tx.objectStore(TOMBSTONES);
    const recordKeys = await req(records.index("by-user").getAllKeys(this.userId)) as IDBValidKey[];
    const tombstoneKeys = await req(tombstones.index("by-user").getAllKeys(this.userId)) as IDBValidKey[];
    recordKeys.forEach(key => records.delete(key));
    tombstoneKeys.forEach(key => tombstones.delete(key));
    tx.objectStore(VAULTS).delete(this.userId);
    tx.objectStore(PROFILES).delete(this.userId);
    const appData = tx.objectStore(APP_DATA);
    const appDataKeys = await req(appData.index("by-user").getAllKeys(this.userId)) as IDBValidKey[];
    appDataKeys.forEach(key => appData.delete(key));
    tx.objectStore(MIGRATIONS).delete(this.userId);
    await completed;
    this.lock();
  }

  close(): void {
    this.lock();
    this.db.close();
  }

  private assertUnlocked(): void {
    if (!this.vault.isUnlocked) throw new Error("Vault is locked");
  }

  private async decode(row: StoredRecord): Promise<MemoryRecord> {
    this.assertUnlocked();
    const plaintext = await this.vault.decrypt(row.payload, aad(row.userId, row.id));
    const fields = JSON.parse(plaintext) as PrivateFields;
    return {
      id: row.id,
      userId: row.userId,
      kind: row.kind,
      content: fields.content,
      contentHash: await hashText(fields.content),
      source: row.source,
      confidence: row.confidence,
      createdAt: row.createdAt,
      updatedAt: row.updatedAt,
      revision: row.revision,
      consentStatus: row.consentStatus,
      deletedAt: row.deletedAt,
      sourceRef: fields.sourceRef,
      tags: fields.tags
    };
  }
}
