# MEHRAN-DWG Rust Writer — Independent Audit

Audit date: 2026-12-05

## Scope and source evidence

Reviewed the project-owned repository `mehranbaharlo58-rgb/MEHRAN-DWG-Android` on its `main` branch:

- `dwg-engine/Cargo.toml` (blob `fc5af75daa7bd97923f2c96880fc83bff986d352`)
- `dwg-engine/src/lib.rs` (blob `3b83f7edfdeebd2fe3c02bbb151f0e37994da3fd`)
- `dwg-engine/tests/roundtrip.rs` (blob `4362a6ac2d22892ecf05687e316be7fa8d6e2b63`)
- `mehran-dwg/src/dwg-export.js` (blob `d030f2345cf380b81fe09bb5c88febfa74549e0a`)
- `mehran-dwg/src/engine/contract.js` (blob `e84e1d471ecd7f3d7a8b9dbfb21bfe0f1d425596`)
- `mehran-dwg/THIRD_PARTY_NOTICES.md` (blob `e40bdb3afb6cbc5a249493097081ae7b07846b34`)
- `.github/workflows/mehran-dwg-android.yml` (blob `a55848185ad3395f3d787bfcf47bb96d98bdd20f`)

This is a source review, not a local execution or an independent CAD validation.

## What exists

The Rust/WASM bridge uses `acadrust = { version = "0.6.8", default-features = false }`. It exports:

- `dxf_to_dwg`: parses DXF, writes DWG with `DwgWriter::write_to_vec`, reopens the bytes with `DwgReader`, and compares total entity counts.
- `validate_dwg`: checks the AC10 prefix and minimum length, then parses the file with the same library and returns validity plus entity count/version/byte length.

The MEHRAN-DWG test fixture contains exactly one LINE. It verifies the AC10 prefix, a minimum output length, and that the same acadrust reader can reopen the output with one entity. The exact upstream `v0.6.8` tag also contains broader same-library regression tests (including dynamic-block/class preservation, table structure and cell text, and deterministic output across several DWG versions). These are useful writer regression tests, but the inspected tests still use acadrust to read its own output; they do not establish independent CAD interoperability.

## Critical validation boundary

The current test is an internal writer-reader round-trip within acadrust. It does **not** establish that AutoCAD, ODA Drawings Explorer, or another independent CAD implementation opens the output correctly. It also does not compare coordinates, entity types, layers, units, styles, linetypes, text, dimensions, blocks, layouts, XDATA, or unsupported-object preservation.

The current test name `dxf_edits_export_to_real_reopenable_dwg` overstates what its assertions prove. The safe claim is: “the current acadrust build writes a DWG-like binary with an AC10 header that its own reader reopens for a one-LINE fixture.”

## Exporter loss boundaries

The JavaScript DXF generator is a deliberately narrow entity mapper, not a lossless document serializer:

- Supported output cases are LINE, CIRCLE, ARC, ELLIPSE, POINT, LWPOLYLINE/POLYLINE, and TEXT. Other types throw.
- LWPOLYLINE/POLYLINE output writes only XY vertices and closed state. It does not serialize bulges, elevation, vertex widths, or other polyline properties.
- Layer records are rebuilt with default color 7 and CONTINUOUS linetype; source layer state is not preserved.
- TEXT output omits rotation, style, alignment, width factor, oblique angle, and other text properties.
- ELLIPSE output writes a simplified XY major axis and full parameter range; arbitrary plane orientation and partial-ellipse parameters are not represented.
- The current validation compares only the total entity count. Equal counts do not prove semantic or geometric equality.

Therefore this export route must not be used for engineering deliverables, quantity takeoff, or overwriting source DWG files.

## Dependency and licensing gate

The Cargo manifest uses a caret-compatible version requirement (`0.6.8`) and the reviewed tree did not contain `dwg-engine/Cargo.lock`. CI may therefore resolve a later compatible 0.6.x release over time. Pin the exact tested version and commit a lockfile before reproducible release builds.

The exact upstream tag `v0.6.8` was inspected, matching the version requirement in the MEHRAN-DWG Cargo manifest. Its `Cargo.toml` declares MPL-2.0. Its `THIRD_PARTY_NOTICES.md` explicitly states that DWG reader/writer code includes code ported and adapted from ACadSharp and supplies the ACadSharp MIT notice. Therefore the dependency's relevant license picture is not MPL-only: the crate declares MPL-2.0 and carries an explicit MIT attribution obligation for the identified ACadSharp-derived portions. The current MEHRAN-DWG `mehran-dwg/THIRD_PARTY_NOTICES.md` lists LibreDWG / `@mlightcad/libredwg-web` as GPL-3.0 but does not separately list the acadrust dependency or its ACadSharp-derived code notice. If the Rust/WASM bridge is distributed, include the acadrust MPL license and preserve the ACadSharp MIT copyright/permission notice, alongside a complete transitive dependency review. This is an engineering audit, not a legal opinion.

## Integration decision for MEHR AI STUDIO

Status: **NOT APPROVED for production DWG write/save or engineering output.**

Safe reuse now:
1. Treat the Rust bridge as an isolated experimental DXF-to-DWG candidate.
2. Keep the existing read-only capability contract truthful; do not enable `nativeDwgWrite` or `losslessRoundTrip`.
3. Reuse its entity support list and loss-boundary findings as test requirements for the Python intake/normalization layer.
4. Do not copy or vendor the Rust crate into the commercial Python backend until dependency licensing and distribution obligations are reviewed.

Required acceptance gate:
1. Pin dependency and lockfile; record exact Rust/toolchain/WASM build versions.
2. Expand fixtures to cover every advertised entity and important properties, including bulges, Z/elevation, OCS, layers, text, dimensions, INSERT/block references, and unsupported/proxy entities.
3. Reuse/extend upstream v0.6.8 regression cases for dynamic blocks, tables, classes and deterministic output; add fixtures for the entity types and engineering properties the product claims to support.
4. Compare source DXF -> generated DWG -> reopened document semantically, not only by count.
5. Open generated DWG files in at least one independent CAD implementation and compare geometry/properties against the source.
6. Preserve source files; write only to a new output path and report unsupported/lossy fields explicitly.
7. Re-run the suite on representative real-world drawings and record hashes, versions, diagnostics, and independent-reader results.

Until all gates pass, native DWG write and engineering quantity features remain disabled.
