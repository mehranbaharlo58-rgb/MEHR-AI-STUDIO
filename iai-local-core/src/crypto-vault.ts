export interface VaultMetadata {
  version: 1;
  kdf: "PBKDF2-SHA256";
  iterations: number;
  salt: string;
}

export interface EncryptedPayload {
  version: 1;
  algorithm: "AES-256-GCM";
  iv: string;
  ciphertext: string;
}

const DEFAULT_ITERATIONS = 310_000;
const MIN_ITERATIONS = 100_000;
const MAX_ITERATIONS = 1_000_000;

function toBase64(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function fromBase64(value: string): Uint8Array {
  return Uint8Array.from(atob(value), character => character.charCodeAt(0));
}

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}

export class IaiCryptoVault {
  private key: CryptoKey | null = null;
  private metadata: VaultMetadata | null = null;

  get isUnlocked(): boolean {
    return this.key !== null;
  }

  async create(passphrase: string): Promise<VaultMetadata> {
    this.validatePassphrase(passphrase);
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const metadata: VaultMetadata = {
      version: 1,
      kdf: "PBKDF2-SHA256",
      iterations: DEFAULT_ITERATIONS,
      salt: toBase64(salt)
    };
    this.key = await this.deriveKey(passphrase, metadata);
    this.metadata = metadata;
    return metadata;
  }

  async unlock(passphrase: string, metadata: VaultMetadata): Promise<void> {
    this.validatePassphrase(passphrase);
    if (metadata.version !== 1 || metadata.kdf !== "PBKDF2-SHA256" ||
        !Number.isInteger(metadata.iterations) ||
        metadata.iterations < MIN_ITERATIONS || metadata.iterations > MAX_ITERATIONS) {
      throw new Error("Unsupported or unsafe vault metadata");
    }
    const salt = fromBase64(metadata.salt);
    if (salt.length !== 16) throw new Error("Invalid vault salt");
    this.key = await this.deriveKey(passphrase, metadata);
    this.metadata = metadata;
  }

  async encrypt(plaintext: string, associatedData = ""): Promise<EncryptedPayload> {
    const key = this.requireKey();
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ciphertext = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: toArrayBuffer(iv), additionalData: toArrayBuffer(new TextEncoder().encode(associatedData)) },
      key,
      toArrayBuffer(new TextEncoder().encode(plaintext))
    );
    return {
      version: 1,
      algorithm: "AES-256-GCM",
      iv: toBase64(iv),
      ciphertext: toBase64(new Uint8Array(ciphertext))
    };
  }

  async decrypt(payload: EncryptedPayload, associatedData = ""): Promise<string> {
    const key = this.requireKey();
    if (payload.version !== 1 || payload.algorithm !== "AES-256-GCM") {
      throw new Error("Unsupported encrypted payload");
    }
    try {
      const plaintext = await crypto.subtle.decrypt(
        {
          name: "AES-GCM",
          iv: toArrayBuffer(fromBase64(payload.iv)),
          additionalData: toArrayBuffer(new TextEncoder().encode(associatedData))
        },
        key,
        toArrayBuffer(fromBase64(payload.ciphertext))
      );
      return new TextDecoder().decode(plaintext);
    } catch {
      throw new Error("Unable to decrypt: wrong passphrase, context, or corrupted data");
    }
  }

  lock(): void {
    this.key = null;
    this.metadata = null;
  }

  getMetadata(): VaultMetadata | null {
    return this.metadata ? { ...this.metadata } : null;
  }

  private validatePassphrase(passphrase: string): void {
    if (typeof passphrase !== "string" || passphrase.length < 12) {
      throw new Error("Vault passphrase must contain at least 12 characters");
    }
  }

  private requireKey(): CryptoKey {
    if (!this.key) throw new Error("Vault is locked");
    return this.key;
  }

  private async deriveKey(passphrase: string, metadata: VaultMetadata): Promise<CryptoKey> {
    const material = await crypto.subtle.importKey(
      "raw",
      new TextEncoder().encode(passphrase),
      "PBKDF2",
      false,
      ["deriveKey"]
    );
    return crypto.subtle.deriveKey(
      {
        name: "PBKDF2",
        salt: toArrayBuffer(fromBase64(metadata.salt)),
        iterations: metadata.iterations,
        hash: "SHA-256"
      },
      material,
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt", "decrypt"]
    );
  }
}
