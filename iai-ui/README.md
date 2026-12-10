# IAI — Neural Space UI

Standalone Persian-first, RTL interface prototype for IAI.

## Preview
Open `index.html` in a modern browser. No build step is required.

## Implemented in this prototype
- Responsive dark dashboard with the Neural Space × Luxury Minimal visual direction.
- Navigation across dashboard, chat, memory, skills, knowledge/files, personality, voice, connections, and settings.
- Local-browser storage for memory proposals, skills, file metadata, and communication preferences.
- Memory proposals remain pending until explicitly approved.
- JSON export and local preview-data reset.

## Not implemented / not verified
- Chat model/API connection.
- IndexedDB core integration (the separate `iai-local-core` package is not bundled here yet).
- Encryption at rest, account authentication, cross-device sync, Gmail OAuth.
- Actual file upload, document parsing, voice capture, speech recognition, or speech synthesis.
- Offline LLM inference.
- Automated browser/device testing.

## Data and security
This is a prototype, not a production application. Data is stored in browser localStorage without encryption. Do not enter confidential or sensitive information. Clearing browser site data may remove it. The reset action removes only keys prefixed with `iai_` used by this prototype.
