import test from "node:test";
import assert from "node:assert/strict";
import { IaiCryptoVault } from "../src/crypto-vault.ts";

test("vault encrypts with AES-GCM, binds record context and locks keys", async () => {
  const vault = new IaiCryptoVault();
  await assert.rejects(vault.create("short"), /12 characters/);

  const metadata = await vault.create("correct horse battery staple");
  assert.equal(vault.isUnlocked, true);
  const original = JSON.stringify({ title: "Project", content: "Private engineering notes" });
  const encrypted = await vault.encrypt(original, "user-7:memory-42");
  assert.notEqual(encrypted.ciphertext, original);
  assert.equal(await vault.decrypt(encrypted, "user-7:memory-42"), original);
  await assert.rejects(vault.decrypt(encrypted, "user-8:memory-42"), /Unable to decrypt/);

  vault.lock();
  assert.equal(vault.isUnlocked, false);
  await assert.rejects(vault.decrypt(encrypted), /Vault is locked/);

  const restored = new IaiCryptoVault();
  await restored.unlock("correct horse battery staple", metadata);
  assert.equal(await restored.decrypt(encrypted, "user-7:memory-42"), original);

  const wrong = new IaiCryptoVault();
  await wrong.unlock("different passphrase value", metadata);
  await assert.rejects(wrong.decrypt(encrypted, "user-7:memory-42"), /Unable to decrypt/);
});
