# IAI — Neural Space UI

Standalone Persian-first RTL prototype for IAI. The browser memory adapter uses the encrypted TypeScript vault, not the legacy plaintext memory store.

## Run locally

Requires Node.js 22+ and Python 3.11+.

```powershell
cd iai-ui
npm install
npm run build:core
cd ..
py -m http.server 8000
```

Open `http://localhost:8000/iai-ui/`. Serve through localhost; do not open the page with `file://`.

## Implemented

- Responsive Neural Space × Luxury Minimal dashboard, Persian RTL.
- Encrypted IndexedDB memory and communication-profile storage.
- AES-256-GCM authenticated encryption; PBKDF2-SHA256 key derivation (310,000 iterations).
- First-run vault creation, passphrase unlock, manual lock, five-minute inactivity lock, and lock when the page becomes hidden.
- Passphrase is not persisted or transmitted. Reload requires unlock again.
- New memories remain pending until explicit approval; retrieval is approved-only.
- User-scoped records, duplicate rejection, soft deletion and tombstones.
- Non-destructive, idempotent migration from the prior `iai-local-core` IndexedDB store. Migration verifies memory and approved communication profiles before writing its completion marker; the plaintext source remains untouched.
- Communication preferences are stored in the encrypted profile only after explicit user action.
- Local knowledge ingestion for TXT, MD, CSV, and JSON files (maximum 1 MB and 100,000 characters per file); file contents and metadata are encrypted in IndexedDB.
- Chat context selects up to three relevant stored documents and extracts matching text blocks; document contents are treated as untrusted reference data.
- Authenticated IAI chat client for the Cloudflare Worker API; bearer token remains in page memory only and is not written to browser storage.
- Portable encrypted backup/restore for memories, tombstones, approved communication profile, skills, file metadata and encrypted document contents.
- Backups use an independent passphrase, AES-256-GCM authentication and PBKDF2-SHA256 (310,000 iterations); restore re-encrypts data under the destination device vault.
- Restore is atomic and refuses non-empty user data spaces; existing records are never overwritten.
- Decrypted JSON export and user-scoped data erasure.

## Validation

```bash
npm test
npm run test:browser
```

CI verifies strict TypeScript compilation, IndexedDB lifecycle tests, encrypted-at-rest behavior, wrong-passphrase rejection, migration, profile persistence, Chromium browser flows, JavaScript module syntax, and desktop/mobile navigation.

## Security boundaries and limitations

- This is a local preview using the fixed identity `local-preview-user`; it is not production authentication or multi-account security.
- Memory, communication profiles, skills, file metadata, and ingested text content are encrypted at rest. On first unlock, legacy skills/file metadata in localStorage is copied into the encrypted store and verified; the old plaintext copies are deliberately retained until the user chooses to clear the preview data.
- A lost passphrase cannot be recovered. Keep an independent secure backup of the passphrase.
- The legacy JSON export is decrypted plaintext; protect the exported file. Prefer the encrypted backup action for portability.
- Backup passphrases are independent of the local vault passphrase. A lost backup passphrase cannot be recovered. Restore requires an initialized, unlocked destination vault with an empty user data space.
- The legacy plaintext database is deliberately retained after migration. Delete it only after independently verifying the encrypted copy and deciding to remove the old data.
- The chat UI now calls the authenticated Worker API, but live model operation remains dependent on a successfully deployed Worker, an active Workers AI binding, and the `MEHR_API_TOKEN` Worker secret. The endpoint and token flow have not yet been verified against the live production Worker.
- PDF/DWG binary parsing, OCR, cloud sync, OAuth, voice input/output, and physical Android/iOS validation are not implemented or verified.
- The owner bearer token must be entered again after page reload; it is held only in JavaScript memory and is never persisted. Do not share it or enter it on untrusted devices.
