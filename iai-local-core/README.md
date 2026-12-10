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

## Encryption foundation (not yet wired into IndexedDB records)\n\n`src/crypto-vault.ts` provides an in-memory, non-extractable AES-256-GCM key derived with PBKDF2-SHA256, authenticated context binding, and explicit lock/unlock. The vault primitive is tested independently. Existing memory records are still plaintext until the storage schema and UI unlock flow are migrated; do not treat this increment as encryption-at-rest.\n\n## Deliberately not claimed
This package does not yet include Gmail OAuth/sync, local LLM inference, speech recognition/synthesis, voice cloning, or cross-device sync. Those require platform-specific integration and verification on target devices.

## Integration
Import `IaiMemoryStore` from `src/memory-store.ts`. The host app must supply a stable local user identifier and request consent before promoting inferred memories.

## Verification

Run `npm install`, `npm run typecheck`, and `npm test` from this directory. The tests exercise consent gating, user isolation, approved-only retrieval, tombstone deletion, and restoration.
