# MEHRAN-DWG-Android cross-project reuse

This adapter reuses the project-owned viewer-entity mapping contract from
`mehranbaharlo58-rgb/MEHRAN-DWG-Android` without copying its parser, WASM
runtime, UI, or third-party engine code.

## Reused source

- Repository: https://github.com/mehranbaharlo58-rgb/MEHRAN-DWG-Android
- Source file: `mehran-dwg/src/dwg.worker.js`
- Function: `toViewerEntity(entity)`
- Source revision: `main` at review time
- Source blob: `c8bffe8d39fd1712addc9a05a1e5955bb999fe32`
- MEHR adapter: `src/mehr_ai_studio/dwg_viewer_adapter.py`

The adapter accepts normalized viewer entities and maps LINE, CIRCLE, ARC,
POINT, and LWPOLYLINE into MEHR's existing conservative geometry inventory.
It preserves handles and layer names where supplied. ARC angles are converted
from degrees back to radians because the Android worker explicitly converts
LibreDWG ARC angles from radians to viewer degrees.

## Deliberate loss boundaries

The Android viewer mapping is not a lossless source-DWG representation:
- LWPOLYLINE bulges are not included in the viewer entity object. The adapter
  does not invent zero bulges; polyline curve segments remain unavailable.
- The worker maps MTEXT to TEXT, so original text entity identity is lost.
- POLYLINE2D and POLYLINE3D are both normalized to LWPOLYLINE.
- Nonzero or non-finite Z values on viewer polyline vertices are counted and
  reported; the current planar polyline geometry inventory receives XY only.
- ELLIPSE, TEXT, and other unsupported types remain counted as unsupported
  by the geometry inventory instead of being silently dropped.

The output labels coordinates as `viewer_normalized_coordinates_unverified`.
No OCS/WCS conversion, block expansion, unit verification, trusted-CAD
reconciliation, engineering quantity calculation, or native DWG write occurs.

## Runtime and licensing boundary

This adapter contains project-specific field mapping glue only. It does not
copy or bundle `@mlightcad/libredwg-web`, LibreDWG, Rust crates, or WASM
artifacts from MEHRAN-DWG-Android. The Android app's third-party licenses and
GPL obligations remain with that app's distribution and are not represented
as a permissive license for its parser dependencies.

## Validation

Tests cover entity mapping, ARC angle units, handle/layer retention, missing
polyline bulges, unsupported types, malformed rows, and bounded diagnostics.
The adapter is an interoperability/QA bridge, not an engineering geometry
approval gate.
