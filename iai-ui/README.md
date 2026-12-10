# IAI — Neural Space UI

Standalone Persian-first, RTL interface prototype for IAI.

## Preview

The UI imports the canonical TypeScript memory engine from `iai-local-core` (compiled to browser ES modules) and uses IndexedDB. The small UI adapter only maps screen fields and local preview user scope onto the shared core API. Build the canonical TypeScript memory core, install test dependencies, then serve the repository from localhost (do not open the HTML with `file://`):

```powershell
cd iai-ui
npm install
npm run build:core
cd ..
py -m http.server 8000
```

Then open `http://localhost:8000/iai-ui/`.

## Implemented in this prototype

- Responsive dark dashboard with the Neural Space × Luxury Minimal visual direction.
- Navigation across dashboard, chat, memory, skills, knowledge/files, personality, voice, connections, and settings.
- Memory records stored in IndexedDB using the `iai-local-core` database schema.
- New memory records default to `pending`; only explicit approval changes them to `approved`.
- User-scoped reads, duplicate-content detection, approved-only retrieval, bounded active-memory projection, soft deletion with tombstones, user-scoped hard reset, and JSON export.
- Skills, file metadata, and communication preferences remain in localStorage.
- JSON export and local preview-data reset.\n- Automated IndexedDB lifecycle test using fake-indexeddb (pending, approval, duplicate rejection, soft delete, tombstone cleanup, user isolation, approved-only retrieval, projection, and hard reset).

## Not implemented / not verified

- Chat model/API connection.
- Encryption at rest, account authentication, cross-device sync, Gmail OAuth.
- Actual file upload, document parsing, voice capture, speech recognition, or speech synthesis.
- Offline LLM inference.
- Real Chromium smoke test covers desktop and 390px mobile viewport: adding, approving, reloading, and deleting a memory. Physical Android/iOS device validation remains outstanding.

## Data and security

This is a prototype, not a production application. The browser UI now delegates persistence and consent operations to the same TypeScript `IaiMemoryStore` implementation used by the local-core package; the browser build compiles that source before launch. IndexedDB data is not encrypted at rest. Do not enter confidential or sensitive information. Legacy memory entries from the earlier localStorage prototype are not migrated automatically; export them separately before clearing browser data. The local preview uses a fixed local user scope and is not an authentication boundary.
