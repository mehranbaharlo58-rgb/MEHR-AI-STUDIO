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
- Decrypted JSON export and user-scoped data erasure.

## Validation

```bash
npm test
npm run test:browser
```

CI verifies strict TypeScript compilation, IndexedDB lifecycle tests, encrypted-at-rest behavior, wrong-passphrase rejection, migration, profile persistence, Chromium browser flows, JavaScript module syntax, and desktop/mobile navigation.

## Security boundaries and limitations

- This is a local preview using the fixed identity `local-preview-user`; it is not production authentication or multi-account security.
- Memory content, tags, source references, and communication profiles are encrypted at rest. Skills and file-reference metadata still use localStorage and are not covered by vault encryption.
- A lost passphrase cannot be recovered. Keep an independent secure backup of the passphrase.
- JSON export is decrypted plaintext; protect the exported file.
- The legacy plaintext database is deliberately retained after migration. Delete it only after independently verifying the encrypted copy and deciding to remove the old data.
- Chat model connection, OAuth, cloud sync, file upload/parsing, voice input/output, and physical Android/iOS validation are not implemented or verified.
