export interface EncryptedBackupEnvelope {
  format: "iai-encrypted-backup";
  version: 1;
  cipher: "AES-256-GCM";
  kdf: "PBKDF2-SHA256";
  iterations: number;
  createdAt: string;
  salt: string;
  iv: string;
  ciphertext: string;
}

const DEFAULT_ITERATIONS = 310_000;
const MIN_ITERATIONS = 100_000;
const MAX_ITERATIONS = 1_000_000;
const MAX_BACKUP_BYTES = 50 * 1024 * 1024;
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });

function encodeBase64(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function decodeBase64(value: string, expectedLength?: number): Uint8Array {
  if (!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value)) {
    throw new Error("Invalid backup encoding");
  }
  const bytes = Uint8Array.from(atob(value), character => character.charCodeAt(0));
  if (expectedLength !== undefined && bytes.length !== expectedLength) {
    throw new Error("Invalid backup cryptographic parameter");
  }
  return bytes;
}

function asBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}

function validatePassphrase(passphrase: string): void {
  if (typeof passphrase !== "string" || passphrase.length < 12) {
    throw new Error("Backup passphrase must contain at least 12 characters");
  }
}

function validateEnvelope(value: unknown): EncryptedBackupEnvelope {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Invalid backup envelope");
  }
  const item = value as Record<string, unknown>;
  if (item.format !== "iai-encrypted-backup" || item.version !== 1 ||
      item.cipher !== "AES-256-GCM" || item.kdf !== "PBKDF2-SHA256" ||
      !Number.isInteger(item.iterations) ||
      (item.iterations as number) < MIN_ITERATIONS ||
      (item.iterations as number) > MAX_ITERATIONS ||
      typeof item.createdAt !== "string" || !Number.isFinite(Date.parse(item.createdAt)) ||
      typeof item.salt !== "string" || typeof item.iv !== "string" ||
      typeof item.ciphertext !== "string") {
    throw new Error("Unsupported or malformed backup envelope");
  }
  decodeBase64(item.salt, 16);
  decodeBase64(item.iv, 12);
  const ciphertext = decodeBase64(item.ciphertext);
  if (ciphertext.length < 16 || ciphertext.length > MAX_BACKUP_BYTES) {
    throw new Error("Backup size is outside the supported range");
  }
  return item as unknown as EncryptedBackupEnvelope;
}

async function deriveKey(passphrase: string, salt: Uint8Array, iterations: number): Promise<CryptoKey> {
  const material = await crypto.subtle.importKey("raw", encoder.encode(passphrase), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt: asBuffer(salt), iterations, hash: "SHA-256" },
    material,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"]
  );
}

export class IaiEncryptedBackupCodec {
  static async create(payload: unknown, passphrase: string): Promise<string> {
    validatePassphrase(passphrase);
    let serialized: string;
    try {
      serialized = JSON.stringify(payload);
    } catch {
      throw new Error("Backup data must be JSON-serializable");
    }
    if (serialized === undefined) throw new Error("Backup data must be JSON-serializable");
    const plaintext = encoder.encode(serialized);
    if (plaintext.length > MAX_BACKUP_BYTES - 16) throw new Error("Backup exceeds the 50 MiB limit");

    const salt = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const key = await deriveKey(passphrase, salt, DEFAULT_ITERATIONS);
    const ciphertext = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: asBuffer(iv), additionalData: encoder.encode("iai-backup:v1") },
      key,
      asBuffer(plaintext)
    );
    const envelope: EncryptedBackupEnvelope = {
      format: "iai-encrypted-backup",
      version: 1,
      cipher: "AES-256-GCM",
      kdf: "PBKDF2-SHA256",
      iterations: DEFAULT_ITERATIONS,
      createdAt: new Date().toISOString(),
      salt: encodeBase64(salt),
      iv: encodeBase64(iv),
      ciphertext: encodeBase64(new Uint8Array(ciphertext))
    };
    return JSON.stringify(envelope, null, 2);
  }

  static async restore<T = unknown>(serializedEnvelope: string, passphrase: string): Promise<T> {
    validatePassphrase(passphrase);
    if (typeof serializedEnvelope !== "string" || encoder.encode(serializedEnvelope).length > MAX_BACKUP_BYTES + 16_384) {
      throw new Error("Backup file is invalid or too large");
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(serializedEnvelope);
    } catch {
      throw new Error("Backup file is not valid JSON");
    }
    const envelope = validateEnvelope(parsed);
    const salt = decodeBase64(envelope.salt, 16);
    const iv = decodeBase64(envelope.iv, 12);
    const ciphertext = decodeBase64(envelope.ciphertext);
    const key = await deriveKey(passphrase, salt, envelope.iterations);
    try {
      const plaintext = await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: asBuffer(iv), additionalData: encoder.encode("iai-backup:v1") },
        key,
        asBuffer(ciphertext)
      );
      return JSON.parse(decoder.decode(plaintext)) as T;
    } catch {
      throw new Error("Backup authentication failed: wrong passphrase or damaged data");
    }
  }
}
