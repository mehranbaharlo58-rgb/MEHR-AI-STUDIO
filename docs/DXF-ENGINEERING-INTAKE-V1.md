# DXF Engineering Intake v1

## Scope

This milestone adds a read-only DXF intake function to MEHR AI STUDIO and exposes it as the MCP tool `analyze_dxf_drawing(file_path)`.

The analyzer reports:
- Source filename, byte size, SHA-256 and DXF version.
- Declared drawing units and whether a unit code is present.
- Modelspace entity counts by type and layer.
- Modelspace extents when the library can calculate them.
- Geometric totals for LINE, CIRCLE, ARC, LWPOLYLINE and POLYLINE.
- Diagnostics and entity classes that were counted but not measured.

The intake limit is 50 MiB. The input file is never modified.

## Explicit non-goals

This is not DWG import, a CAD editor, a BOQ, a rebar schedule, or a certified quantity takeoff. It does not infer scale, material, structural role, reinforcement, or construction meaning. It does not expand INSERT blocks into repeated quantities. It does not convert drawing units or claim that declared units match the actual drawing.

A drawing with unknown units remains in raw drawing units. The API labels unsupported measurement classes instead of silently treating them as zero.

## Dependency and licensing

The DXF parser is `ezdxf`, documented as MIT licensed and supporting DXF read/write. This feature uses it for read-only DXF analysis. See https://ezdxf.readthedocs.io/en/stable/.

The separate MEHRAN-DWG-Android repository currently uses `@mlightcad/libredwg-web` / LibreDWG under GPL-3.0. That reader is explicitly read-only and has partial entity rendering. It must not be copied into or bundled with a proprietary MEHR AI STUDIO distribution until the product's licensing/distribution model is reviewed. A worker boundary alone does not remove GPL obligations.

## Acceptance gates

1. Synthetic DXF fixtures validate LINE, CIRCLE, ARC and polyline measurements.
2. Invalid extension, empty file, malformed file and over-limit file are rejected.
3. Results include source hash, units, entity counts, layer counts, extents and explicit limitations.
4. MCP tool registration is validated by package tests and CI.
5. A representative user drawing must be checked before this is used for project quantities.

## Next engineering milestone

Add a browser upload workflow for DXF, render a layer/entity inventory and diagnostics, and then define a separate engineering quantity model with explicit unit conversion, block handling, closed-boundary validation and human review. Do not label the output as BOQ until representative structural drawings pass independent quantity reconciliation.
