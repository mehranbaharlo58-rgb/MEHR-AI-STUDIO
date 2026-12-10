# IAI Local Core — Created by Mehran

Offline-first foundation for IAI, isolated from the Floot app so implementation can proceed independently.

## Scope in this increment
- IndexedDB persistence (no personal memory in localStorage)
- User-scoped records; all new or restored records start pending and require explicit approval\n- Approved-only retrieval
- SHA-256 deduplication
- Full-text keyword retrieval
- Revisioned deletion tombstones
- Compact active-memory projection
- Communication profile persisted in IndexedDB with explicit approval

## Encrypted memory storage (new isolated store)\n\n`src/encrypted-memory-store.ts` adds an opt-in IndexedDB store. Memory content, tags, source references, and communication profiles are AES-256-GCM encrypted; only operational metadata (record/user IDs, kind, timestamps, revision, consent state) remains queryable in plaintext. No plaintext content digest is persisted. PBKDF2-SHA256 uses 310,000 iterations and a per-vault random salt. Keys are non-extractable and exist only while unlocked.\n\n`migrateLegacy()` copies the current `iai-local-core` memory records and explicitly approved communication profile into the encrypted database and verifies memory records without deleting or modifying the source. It is idempotent and records completion only after verification. Profiles without explicit approval are not migrated. Keep the original database backup until the migrated data has been independently checked. The existing `IaiMemoryStore` and UI remain on the plaintext database until a separate UI unlock/migration integration is completed.\n\n**Recovery constraint:** the passphrase is not stored or recoverable. Losing it makes encrypted records unreadable. Export and backup/recovery design must be completed before production use.\n\n## Deliberately not claimed
This package does not yet include Gmail OAuth/sync, local LLM inference, speech recognition/synthesis, voice cloning, or cross-device sync. Those require platform-specific integration and verification on target devices.

## Integration
Import `IaiMemoryStore` from `src/memory-store.ts`. The host app must supply a stable local user identifier and request consent before promoting inferred memories.

## Verification

Run `npm install`, `npm run typecheck`, and `npm test` from this directory. The tests exercise consent gating, user isolation, approved-only retrieval, tombstone deletion, restoration, encrypted profile persistence, and legacy profile migration.
