import test from "node:test";
import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
globalThis.crypto ??= webcrypto;

const { IaiEncryptedBackupCodec } = await import("../vendor/iai-core/encrypted-backup.js");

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
