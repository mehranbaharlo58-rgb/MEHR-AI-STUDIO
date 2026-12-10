import { IaiEncryptedMemoryStore } from "./vendor/iai-core/encrypted-memory-store.js";

const DEFAULT_USER_ID = "local-preview-user";

function toView(record) {
  const titleTag = (record.tags || []).find(tag => tag.startsWith("iai-title:"));
  return {
    id: record.id,
    kind: record.kind,
    title: titleTag ? titleTag.slice(10) : "بدون عنوان",
    text: record.content,
    status: record.consentStatus,
    createdAt: new Date(record.createdAt).toISOString(),
    approvedAt: record.consentStatus === "approved" ? new Date(record.updatedAt).toISOString() : null
  };
}

export class IaiMemoryStore {
  constructor(core, userId) {
    this.core = core;
    this.userId = userId;
  }

  static async open(userId = DEFAULT_USER_ID) {
    const core = await IaiEncryptedMemoryStore.open(userId);
    return new IaiMemoryStore(core, userId);
  }

  async hasVault() { return this.core.hasVault(); }
  async createVault(passphrase) { return this.core.createVault(passphrase); }
  async unlock(passphrase) { return this.core.unlock(passphrase); }
  lock() { this.core.lock(); }
  get isUnlocked() { return this.core.isUnlocked; }

  async migrateLegacy() {
    return this.core.migrateLegacy("iai-local-core");
  }

  async getAppData(key) {
    return this.core.getAppData(key);
  }

  async saveAppData(key, value) {
    return this.core.saveAppData(key, value);
  }

  async getCommunicationProfile() {
    return this.core.getCommunicationProfile();
  }

  async saveCommunicationProfile(profile) {
    return this.core.saveCommunicationProfile({
      ...profile,
      userId: this.userId,
      consentStatus: "approved"
    });
  }

  async list() {
    return (await this.core.list()).map(toView);
  }

  async add(title, content) {
    const cleanTitle = title.trim();
    const cleanContent = content.normalize("NFC").trim();
    if (!cleanTitle || !cleanContent) throw new Error("عنوان و محتوای حافظه الزامی است.");
    const existing = await this.core.list();
    if (existing.some(record => record.content === cleanContent && !record.deletedAt)) {
      throw new Error("این محتوا قبلاً ثبت شده است.");
    }
    const record = await this.core.put({
      userId: this.userId,
      kind: "fact",
      content: cleanContent,
      source: "user_explicit",
      confidence: 1,
      tags: ["iai-title:" + cleanTitle]
    });
    return toView(record);
  }

  async approve(id) {
    return toView(await this.core.setConsent(id, "approved"));
  }

  async remove(id) {
    await this.core.delete(id);
  }

  async search(query, limit = 20) {
    return (await this.core.search(query, limit)).map(toView);
  }

  async activeProjection(maxChars = 6000) {
    return this.core.activeProjection(maxChars);
  }

  async export() {
    return this.core.exportUser();
  }

  async createBackupSnapshot() {
    return this.core.createBackupSnapshot();
  }

  async restoreBackupSnapshot(snapshot) {
    return this.core.restoreBackupSnapshot(snapshot);
  }

  async clear() {
    return this.core.clearUserData();
  }

  close() {
    this.core.close();
  }
}
