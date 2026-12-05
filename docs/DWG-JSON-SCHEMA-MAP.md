# DWG JSON Schema Map — Engineering IR groundwork

## Scope and evidence

This is a source-derived map for the next DWG geometry milestone. It is based on LibreDWG upstream serializer/specification sources inspected on 2026-12-04:

- [src/out_json.c](https://github.com/LibreDWG/libredwg/blob/master/src/out_json.c)
- [src/dwg.spec](https://github.com/LibreDWG/libredwg/blob/master/src/dwg.spec)
- [src/insert.spec](https://github.com/LibreDWG/libredwg/blob/master/src/insert.spec)
- [src/common_entity_handle_data.spec](https://github.com/LibreDWG/libredwg/blob/master/src/common_entity_handle_data.spec)

The links point to upstream `master`, not an immutable release commit. The installed `dwgread --version` and matching source revision must be recorded before this map is treated as an executable parser contract. LibreDWG output is version-dependent.

## Confirmed serialization behavior

1. `dwg_write_json_dat` writes `FILEHEADER`, `HEADER`, optional `CLASSES` (R13b1+), and `OBJECTS`.
2. `json_objects_write` iterates the in-memory object array and calls `dwg_json_object` for each record.
3. `dwg_json_object` dispatches many fixed entity/object types to type-specific serializers. Its switch includes LINE, CIRCLE, ARC, POINT, INSERT, MINSERT, LWPOLYLINE, HATCH, SPLINE, DIMENSION variants, BLOCK_HEADER, LAYER, PROXY_ENTITY and PROXY_OBJECT; unknown/custom classes have a separate fallback path. This dispatch inventory is not proof that every source object is successfully decoded.
4. Entity common-handle serialization includes layer and owner references, with version/entmode-specific behavior. Treat references as handles to resolve, not as already-resolved names.
5. The JSON serializer's `FIELD_HANDLE` macro emits a handle reference as a four-element array `[code, size, value, absolute_ref]` for current versions; object handle serialization uses the three-element `[code, size, value]` form. Version gates apply, including a different pre-R13b1 reference encoding.

## Confirmed geometry field map

| Entity | Source fields in LibreDWG specs | Engineering interpretation |
|---|---|---|
| LINE | `start`, `end`, optional `thickness`, `extrusion` | Endpoints; version-dependent 2D/3D representation |
| CIRCLE | `center`, `radius`, `thickness`, `extrusion` | Center/radius; OCS/extrusion handling required |
| ARC | `center`, `radius`, `start_angle`, `end_angle`, `thickness`, `extrusion` | Arc parameters; angle convention and OCS handling required |
| POINT | `x`, `y`, `z`, optional `thickness`, `extrusion`, `x_ang` | Point coordinates; legacy versions differ |
| INSERT | `ins_pt`, `scale`, `rotation`, `extrusion`, `block_header`, `has_attribs`, attribute references | Block reference; requires referenced block resolution and transform composition |

The specs use version gates and compact encodings. In particular, LINE endpoints are represented differently across releases, and INSERT scale may be encoded using `scale_flag` plus scale components. A parser must not assume a single flat JSON shape across all DWG versions.

## Layer and ownership model

- Entity layer membership is represented by a layer handle/reference in common entity handle data.
- The LAYER table record carries a name, color, linetype reference and state flags. Frozen/off/locked/plot/lineweight behavior is version-sensitive.
- Owner handles encode containment/ownership relationships. They must be resolved against the object handle index; do not infer modelspace/paperspace or block membership from array order.
- INSERT references BLOCK_HEADER. The target IR must resolve the referenced block definition, its base point and member entities, then recursively compose insertion transforms. Preserve unresolved references and cycles as explicit diagnostics.

## Required normalized IR (proposed; not yet implemented)

Each source record should retain:
- source DWG hash, parser name/version, source object handle and raw fixed/symbolic type;
- source section/index and original raw record for traceability;
- resolved layer name/handle and owner/block context, including unresolved-reference state;
- geometry in source coordinates plus explicit coordinate-system/OCS metadata;
- unit declaration and unit-confidence state, never silently defaulted;
- INSERT transform components and composed transform provenance;
- parse status: decoded, partial, unsupported, proxy, malformed, or unresolved.

Unknown/proxy/custom records must remain visible in the completeness report. Do not silently drop them or interpret missing fields as zero.

## Geometry implementation sequence

1. Pin the LibreDWG version and capture a real JSON export from a representative DWG.
2. Build fixtures from that export (not hand-written approximations) for LINE, LWPOLYLINE, ARC, CIRCLE, INSERT, BLOCK_HEADER, LAYER, DIMENSION, HATCH and SPLINE.
3. Resolve handles and layer/owner relationships before geometry normalization.
4. Implement coordinate transforms (OCS/WCS) and nested block insertion transforms with explicit tests.
5. Compare entity counts, extents, layers, units and selected coordinates against a trusted CAD viewer.
6. Only after reconciliation, expose normalized geometry to quantity takeoff. Geometry counts alone are not BOQ quantities.

## Explicit non-claims

This document does not establish that the current MEHR intake implementation extracts geometry, resolves handles, expands blocks, verifies units, proves source completeness, or calculates engineering quantities. No representative real DWG has yet been parsed and reconciled.

## Intake anomaly inventory added in MEHR

The current intake implementation now also reports, without claiming full source completeness:

- entity records vs non-entity object records vs unclassified records;
- records with missing symbolic type names;
- proxy entity/object and explicitly unknown record counts;
- duplicate record-handle count;
- raw declared `$INSUNITS` value when that header key is present.

These are diagnostic counts only. A nonzero count is a review signal; a zero count is not proof that LibreDWG decoded every source object. The raw `$INSUNITS` value is not converted into a trusted engineering unit until the header schema/version is confirmed and the drawing is reconciled against CAD.


## Handle serialization and intake diagnostics

The intake duplicate-handle diagnostic now reads the third element (`value`) from LibreDWG's serialized three-element object-handle array, while retaining scalar fallback for alternate/legacy exports. This is only duplicate detection; it does not yet resolve references. The four-element reference arrays, including their absolute-reference field, still require version-aware parsing and object-index reconciliation before layer, owner, or block relationships can be trusted.


## Handle reference audit and first-pass relationship resolution (2026-12-04)

The intake includes a version-aware reference audit in
`src/mehr_ai_studio/dwg_handles.py`:

- Normalizes serialized object handles to hexadecimal identifiers before
  indexing, so they compare consistently with absolute reference values.
- Reads pre-R13b1 references as `[size, r11_idx, absolute_ref]` and
  R13b1+ references as `[code, size, value, absolute_ref]`.
- Recognizes the pre-R13b1 version family AC1001–AC1009; AC1010 and later
  use the four-element form. Unknown version strings fail closed.
- Audits known reference fields only, including `ownerhandle`, `layer`,
  `ltype`, `block_header`, and selected style/material references.
- Emits typed reference edges with source object index, target handle,
  target object index, target kind, and target name when available.
- Marks references to duplicate target handles as ambiguous rather than
  resolving them to an arbitrary record. Unresolved and ambiguous references
  are reported separately, with bounded diagnostic lists.

This is a first-pass relationship index, not a complete DWG resolver. It
does not yet establish all field names and encodings against real DWG
exports, resolve every owner/modelspace/paperspace relationship, expand
nested INSERT blocks, apply OCS/WCS transforms, normalize units, or produce
engineering quantities. A representative real DWG fixture and reconciliation
against a trusted CAD viewer remain mandatory.

## LibreDWG pre-R13b1 reference gate correction (2026-12-04)

The upstream JSON writer in `src/out_json.c` uses `FORMAT_HREF11` and
`ARGS_HREF11` inside `PRE (R_13b1)`, and the four-element
`FORMAT_HREF` / `ARGS_HREF` representation in `LATER_VERSIONS`.
The legacy tuple is `[size, r11_idx, absolute_ref]`; the newer tuple is
`[code, size, value, absolute_ref]`. The upstream `include/dwg.h` version
enum maps AC1007 and AC1008 to R11 beta releases, AC1009 to R11/R12, and
AC1010 to R13 beta 1. Therefore AC1009 alone is not a sufficient legacy gate.

MEHR commit `ec3921299db6796d46f138888bef64f20a83a238` now treats the known
AC1001–AC1009 header codes as pre-R13b1 and recognizes AC1010+ as the newer
four-element mode. Unknown version strings fail closed: references are not
interpreted rather than guessed. Tests were added for AC1007 and unknown
versions in commit `d5850837de8467f0a71d1d8ca0c2c97a1a158ad1`.

This is source-backed version-gate correction, not proof of end-to-end
reference resolution. The implementation still needs real DWG fixtures and
validation of all reference fields against actual serializer output.


## Additional version-gated geometry and INSERT findings (2026-12-04)

A follow-up inspection of the current upstream `src/dwg.spec` and
`src/insert.spec` confirms several implementation constraints:

- LINE before R10 uses 2D start/end points. R10–R12 may encode 2D points
  with a shared elevation or 3D points depending on the R11 elevation flag.
  R13b1–R14 uses 3D bit-double points. R2000b+ JSON emits a
  `z_is_zero` flag and 3D point fields; the DWG binary encoder uses
  compact per-coordinate delta/default encodings that must not be mistaken
  for the JSON representation.
- CIRCLE and ARC before R13b1 use a 2D center plus radius, with legacy
  elevation/extrusion behavior. Later versions serialize a 3D center,
  radius, thickness and extrusion; ARC additionally serializes start/end
  angles.
- POINT uses scalar `x`, `y`, and version-dependent `z`, plus
  extrusion and `x_ang` fields where applicable. It is not guaranteed to
  use a single `center` or `point` vector field.
- INSERT before R13b1 has version-dependent insertion point and scale
  layouts. R13b1+ serializes `ins_pt` as a 3D point and references
  `block_header`; R2000b+ JSON includes `scale_flag` and the scale
  components. The scale flag represents equal-to-one, uniform, X=1
  non-uniform, or fully non-uniform scale cases. A normalizer must retain
  the raw flag and verify how the JSON writer materializes scale values.
- INSERT rotation and extrusion are separately serialized, and the block
  reference's base point is required for a correct transform. Multiplying
  insertion point by scale or applying rotation around the world origin is
  not a valid general block transform.

These details were read from the upstream `master` branch on 2026-12-04.
They remain provisional until the exact LibreDWG binary/parser revision is
pinned and fixtures are captured from actual DWG files. No OCS/WCS conversion,
nested block transform, unit conversion, or BOQ calculation is claimed.

## Real-DWG nested INSERT investigation — evidence and implementation gate (2026-12-05)

A real AC1027 drawing export supplied for the MEHR review produced the following trace:

- INSERT handle `11182` is in Model_Space (the JSON record omits `ownerhandle`; membership evidence is the Model_Space `entities` collection).
- INSERT `11182` references BLOCK_HEADER handle `1386` (`qwerttt-flat-2`), whose base point is the origin and whose member collection contains 53 records, including nested INSERT `1388`.
- INSERT `11182` has insertion point approximately `[3072.8680440852709, 1118.5854186027759, 0]`, uniform scale approximately `0.92134899159896122`, rotation `pi`, and extrusion `[0,0,1]`.
- The target BLOCK_HEADER referenced by INSERT `1388`, its base point, and its complete member list were not included in the captured audit. Therefore the full nested world transform and final child geometry cannot yet be calculated or verified.

A previous real record (INSERT `6796`) referenced block `1352` with scale `[-0.92134899159896122, 0.92134899159896122, 0.92134899159896122]`, rotation `pi/2`, and extrusion +Z. A planar candidate transform preserved tested LINE lengths to floating-point tolerance and the corresponding LWPOLYLINE bulge-derived arc center/radius calculations were internally consistent. These are algebraic checks on one planar case, not an independent AutoCAD comparison and not proof of general OCS/WCS correctness.

### Transform contract to implement and test

Use one explicit matrix convention throughout. With column vectors, each block-reference local transform must account for all of the following, without silently dropping any term:

1. referenced BLOCK_HEADER base point;
2. INSERT X/Y/Z scale, including negative and non-uniform values;
3. INSERT rotation;
4. extrusion-derived OCS basis and coordinate conversion;
5. insertion point in the correct coordinate system.

For a nested reference, compose transforms in parent-to-child order: the child's local transform is applied first to its block-local point, then the accumulated parent transform maps that result outward. Under the column-vector convention this is expressed as `M_world_child = M_world_parent * M_parent_child`. The precise construction/order of the INSERT-local matrix must be pinned against the installed LibreDWG source revision and checked against a trusted CAD result before it is treated as authoritative.

### Required regression cases before enabling block rendering

- identity INSERT with zero base point;
- non-zero block base point;
- rotation with uniform scale;
- non-uniform scale;
- one negative scale axis (reflection);
- extrusion +Z and at least one non-default extrusion requiring an arbitrary OCS basis;
- two-level and three-level nested INSERT composition;
- nested INSERT with different base points at each level;
- missing BLOCK_HEADER target, duplicate target handle, and cyclic block reference;
- MINSERT row/column spacing if the parser exposes MINSERT records;
- independent comparison of transformed control points/extents against a trusted CAD viewer.

The resolver must emit provenance for every transform edge (INSERT handle, target block handle, base point, scale, rotation, extrusion, matrix), and explicit diagnostics for unresolved targets, cycles, unsupported cases, and recursion limits. It must not substitute identity transforms for missing data.

**Gate status:** nested INSERT expansion, general OCS/WCS conversion, and trusted-CAD reconciliation remain NOT VERIFIED. The evidence above narrows the next data-collection step but does not close the gate.

