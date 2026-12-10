import { IaiMemoryStore as CoreMemoryStore } from "./vendor/iai-core/memory-store.js";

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
    const core = await CoreMemoryStore.open();
    return new IaiMemoryStore(core, userId);
  }
  async list() {
    const rows = await this.core.exportUser(this.userId);
    return rows.filter(row => !row.deletedAt)
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .map(toView);
  }
  async add(title, content) {
    const cleanTitle = title.trim();
    const cleanContent = content.normalize("NFC").trim();
    if (!cleanTitle || !cleanContent) throw new Error("عنوان و محتوای حافظه الزامی است.");
    const existing = await this.core.exportUser(this.userId);
    if (existing.some(row => !row.deletedAt && row.content === cleanContent)) {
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
    return toView(await this.core.setConsent(id, this.userId, "approved"));
  }
  async remove(id) {
    await this.core.delete(id, this.userId);
  }
  async search(query, limit = 20) {
    return (await this.core.search(query, this.userId, limit)).map(toView);
  }
  async activeProjection(maxChars = 6000) {
    return this.core.activeProjection(this.userId, maxChars);
  }
  async export() {
    return this.core.exportUser(this.userId);
  }
  async clear() {
    return this.core.clearUserData(this.userId);
  }
  close() {
    this.core.close();
  }
}
