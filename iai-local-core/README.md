# IAI Local Core — Created by Mehran

Offline-first foundation for IAI, isolated from the Floot app so implementation can proceed independently.

## Scope in this increment
- IndexedDB persistence (no personal memory in localStorage)
- User-scoped records and approved-only retrieval
- SHA-256 deduplication
- Full-text keyword retrieval
- Revisioned deletion tombstones
- Compact active-memory projection
- Communication profile persisted in IndexedDB with explicit approval

## Deliberately not claimed
This package does not yet include Gmail OAuth/sync, local LLM inference, speech recognition/synthesis, voice cloning, or cross-device sync. Those require platform-specific integration and verification on target devices.

## Integration
Import `IaiMemoryStore` from `src/memory-store.ts`. The host app must supply a stable local user identifier and request consent before promoting inferred memories.
