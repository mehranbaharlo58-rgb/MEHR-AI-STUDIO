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

This document does not establish that the current MEHR intake implementation extracts or normalizes engineering geometry, expands blocks, verifies units, proves source-entity completeness, or calculates engineering quantities. A representative real DWG has been parsed by the installed LibreDWG executable and its JSON structure and selected handle relationships have been audited; it has **not** been reconciled against an independent trusted CAD viewer. Therefore parser execution and structural/relationship observations are evidenced, while engineering geometry, completeness, units, and BOQ remain unverified.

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



## Real drawing intake baseline — observed local evidence (2026-12-05)

The user ran the native parser on a real drawing on a Windows workstation. This is a captured operator result, not a CI fixture:

- Source file: `1401-04-09.dwg`; size **945,741 bytes**; SHA-256 `3ebf3f528c3b24b28cdc437d061be5f1705e75f3fbbd4950215cabffa535b8bd`.
- Parser package used: LibreDWG Windows archive `0.15.9511`; executable `dwgread.exe`. The archive name identifies the package build; an exact executable `--version` transcript and matching source commit were not captured in this evidence set.
- Native JSON export completed successfully. `FILEHEADER.version = AC1027`; output size **23,872,755 bytes**; `OBJECTS` contains **20,854** records.
- Symbolic entity records: **19,964**. Non-entity structural object records: **890**. Those 890 are not to be classified as missing graphical entities: they include BLOCK/LAYER/style/control/dictionary and other DWG database objects. The JSON `type` field is numeric; symbolic names are carried by `entity` or `object`.
- The local handle audit reported **34,905** known references, **34,905** resolved against the indexed handles, **0** unresolved, **0** ambiguous, and **0** duplicate handles for the audited reference-field set and this export.
- The observed entity inventory included LINE 8,186; ARC 4,430; LWPOLYLINE 2,541; INSERT 1,177; POINT 1,024; MTEXT 569; TEXT 516; BLOCK 401; ENDBLK 401; CIRCLE 241; DIMENSION_LINEAR 213; HATCH 149; VERTEX_2D 68; POLYLINE_2D 9, plus other entity types.
- LWPOLYLINE audit: 2,541 records, no empty point arrays, 93 records with non-zero bulges, and no observed bulge/vertex cardinality mismatch. POLYLINE_2D is composite and requires ordered VERTEX_2D/SEQEND handling; flattening it to a straight polyline would lose curve data.

### Interpretation boundary

The successful JSON export proves that this particular file was accepted by this installed LibreDWG build and produced a parseable JSON document. The handle figures prove only that the audited references point to an indexed handle under the current version-aware parser rules. They do **not** prove that every source entity was decoded, that each reference resolves to the semantically correct target, that owner/modelspace relationships are complete, or that coordinates are correctly transformed.

The following acceptance flags remain false: normalized geometry, verified units, expanded nested blocks, source entity completeness, and BOQ availability. The next local validation is to load this exact JSON into the updated workspace, inspect layer-name resolution and entity rendering, then reconcile selected counts/extents/control points against a trusted CAD application. OCS/WCS, nested INSERT, MINSERT, dimensions, HATCH, text fidelity, and engineering quantities remain gated.


## Primitive geometry extraction scaffold (2026-12-05)

The first conservative extraction module is
`src/mehr_ai_studio/dwg_geometry.py`. It recognizes only LINE, CIRCLE, ARC,
POINT, and LWPOLYLINE records. It reads serialized coordinate fields and
returns typed source records with the original object index, handle, entity
type, and layer reference. LWPOLYLINE vertices and bulges are retained as
separate arrays; a missing bulge array is explicitly marked as partial curve
metadata, while a cardinality mismatch is rejected as malformed.

This is deliberately **not** a normalized Engineering IR yet:

- Coordinates are labelled `source_serialized_coordinates_unverified`.
- No OCS/WCS conversion, elevation projection, unit conversion, INSERT
  expansion, or transform composition is applied.
- No lengths, areas, angles, volumes, or quantities are calculated.
- Unsupported entity types and malformed supported records are counted and
  surfaced through bounded diagnostics.
- The DWG intake receipt includes aggregate geometry counts and at most five
  preview records; it does not return the full drawing geometry payload.

The LWPOLYLINE closed flag currently uses the LibreDWG drawing utility's
observed `flag & 512` convention. This flag mapping and the JSON field
shapes must be checked against the exact installed LibreDWG revision and
representative real-DWG fixtures before being treated as a stable parser
contract. See the upstream [dwg2SVG LWPOLYLINE implementation](https://github.com/LibreDWG/libredwg/blob/master/programs/dwg2SVG.c).

**Gate status:** synthetic contract tests cover the supported shapes and
fail-closed behavior. The updated extraction path has not yet been executed
against the operator's 1401-04-09 real JSON export, and no independent CAD
comparison has been performed.


### Lossless source-metadata preservation refinement

The primitive extractor now retains the raw serialized handle representation
rather than guessing a canonical value from one member of a handle vector.
For all supported primitive entities it also retains raw thickness and
extrusion fields when present. LWPOLYLINE additionally retains raw constant
width, per-vertex widths, vertex IDs, point/bulge counts, flag, elevation,
and extrusion metadata.

A missing or empty bulge array is interpreted as straight segments only
when the raw LibreDWG flag has `FLAG_LWPOLYLINE_HAS_NUM_BULGES` (bit 16)
clear and the raw `num_bulges` field is absent or exactly zero. The raw
`bulges` value remains preserved, while `effective_bulges` exposes the
derived zero values and `bulge_alignment_status = absent_by_flag_zero`
makes the rule explicit. This is a metadata-backed interpretation, not
padding or interpolation.

If bit 16 is set, the flag is unavailable, the declared count is nonzero,
or a present bulge array has a cardinality mismatch, the record remains
available with `geometry_status = partial_curve_metadata`; no segments are
derived. Planar segments are produced only when the vertex, effective-bulge,
and closed-flag metadata are complete. Consumers must not calculate segment
arcs from partial curve metadata.


## Planar LWPOLYLINE bulge-derived segment geometry (2026-12-05)

The primitive geometry extractor now derives segment geometry for an
LWPOLYLINE only when the vertex list, bulge list, and closed/open flag are
all present and internally aligned.

- A zero bulge produces a planar XY line segment; a non-zero bulge produces
  an arc segment.
- The signed included angle is `4 * atan(bulge)`; positive bulges are
  labelled counterclockwise and negative bulges clockwise.
- Arc output includes the XY center, radius, signed included angle, direction,
  and arc length. The closing segment is included only when the serialized
  closed flag is recognized.
- A zero-length chord with zero bulge is retained as a degenerate segment;
  a non-zero bulge on coincident vertices is rejected as malformed.
- Missing bulges, a bulge/vertex count mismatch, or an unavailable closed
  flag leaves segment derivation unavailable and marks the geometry partial.
  The extractor does not invent or align missing values.
- Numeric inputs and derived values must remain finite; invalid or overflowing
  geometry is reported through the malformed-record diagnostics.

This is a planar XY derivation from serialized LWPOLYLINE data only. It does
not apply elevation, extrusion/OCS, WCS conversion, non-planar geometry,
unit conversion, or block transforms. Segment lengths are geometric values
in unverified source units and must not be used as engineering quantities
until coordinate and unit semantics are independently validated.

The implementation is covered by synthetic tests for positive and negative
bulges, closed-polyline closure, partial metadata, coincident vertices, and
non-finite/invalid values. The new derived segment output has not yet been
run against the operator's real JSON export or reconciled against an
independent CAD viewer.




## Integrated BLOCK/INSERT topology audit (2026-12-05)

The existing JSON audit command now includes `block_insert_graph_audit`, produced by `audit_block_insert_graph()`. The section reports BLOCK_HEADER and INSERT counts, resolved INSERT-to-BLOCK_HEADER references, nested INSERT membership edges, unresolved or ambiguous targets, unresolved block members, detected directed cycles, and graph-depth-limit hits.

The topology audit is deliberately non-geometric. It does not expand block geometry, apply insertion matrices, resolve OCS/WCS coordinate systems, convert drawing units, or calculate quantities. Its output explicitly records `geometry_expansion_performed: false`, `transforms_applied: false`, and `coordinate_space: not_computed`.

The main JSON audit includes this section alongside the existing handle and geometry inventories. Integration tests exercise nested block membership and cycle reporting through the public `audit_dwg_json_file()` entry point. This is structural evidence only; it is not proof of correct transformed geometry or engineering takeoff.



## Entity-to-LAYER resolution audit (2026-12-05)

The JSON audit now includes `layer_audit`, implemented in
`src/mehr_ai_studio/dwg_layers.py`. It resolves each entity's serialized
`layer` reference against unique object handles and accepts a target only
when the target record is a `LAYER` object with a non-empty name.

The report includes entity counts by resolved layer and entity type, plus
bounded diagnostics for unresolved references, duplicate-handle ambiguity,
references to non-LAYER records, missing layer names, and unavailable or
malformed references. Unknown DWG versions fail closed. No default layer is
inferred, and visibility, lock/freeze state, plot behavior, and rendering are
not interpreted.

This is relationship metadata for a future renderer and engineering IR. It
does not prove that the source drawing's layer state is fully represented or
that geometry has been transformed into WCS.


## Serialized INSERT transform audit (2026-12-05)

The JSON audit now reports `insert_transform_audit` using the serialized
LibreDWG INSERT fields `ins_pt`, `scale`, `rotation`, optional
`extrusion`, and the target BLOCK_HEADER `base_pt`. The resulting
4x4 affine matrix maps block-local coordinates into the containing coordinate
system. Rotation is consumed as the LibreDWG internal radian value.

Missing references, duplicate handles, missing fields, and malformed numeric
values are reported; they are never replaced with an identity transform.
Nested transform composition and geometry expansion are not performed by this
audit. It does not infer entity-specific OCS/WCS semantics, convert units, or
calculate engineering quantities. Matrices are transform evidence only and
must be reconciled against an actual DWG and an independent CAD implementation
before being used for engineering output.


## INSERT and MINSERT transform audit extension (2026-12-05)

The block topology and transform audits include both `INSERT` and
`MINSERT` entity records. MINSERT base matrices use the same insertion
fields; `num_cols`, `num_rows`, `col_spacing`, and
`row_spacing` are retained as array metadata. Array-cell transforms and
geometry replication are not expanded. Duplicate INSERT handles are rejected
as ambiguous. These outputs remain bounded transform diagnostics, not
engineering geometry.


## Nested INSERT transform-path audit (2026-12-05)

The JSON audit now composes child-block-to-parent-block INSERT matrices along
bounded nested block paths. Each result includes the root block, ordered block
and INSERT handles, and the composed 4x4 matrix mapping the leaf block's local
coordinates into the root block's coordinate frame. Cycles, ambiguous handles,
missing transform fields, and unresolved targets are reported. Cyclic
components without a root are also traversed from a deterministic component
root for cycle diagnostics.

MINSERT base transforms are included, but array-cell replication is not
performed in this nested-path audit. Primitive entities are not transformed or
expanded. These matrices still require reconciliation against an actual DWG
and independent CAD output before engineering use; coordinate semantics and
drawing units remain unverified.



## Primitive coordinate-semantics source audit — 2026-12-05

A targeted second pass inspected the current LibreDWG upstream `src/dwg.spec`
and `src/insert.spec` serializers on 2026-12-05. The source URLs are:

- https://github.com/LibreDWG/libredwg/blob/master/src/dwg.spec
- https://github.com/LibreDWG/libredwg/blob/master/src/insert.spec
- https://github.com/LibreDWG/libredwg/blob/master/src/out_json.c

The inspected source is upstream `master`, not a pinned commit or necessarily
the exact revision used by the local `dwgread` executable. These findings are
therefore source-level evidence, not a version-independent parser contract.

Confirmed source-layout details:

- LINE has explicit version branches: pre-R10 2D endpoints; R10–R12 either
  3D endpoints or 2D endpoints with a shared R11 elevation flag; R13b1–R14
  3D endpoints; R2000b+ JSON writes 3D start/end points and a `z_is_zero`
  flag. Extrusion is serialized separately from endpoints in later versions.
- CIRCLE and ARC use a 2D center before R13b1, with legacy elevation/extrusion
  branches; later versions serialize a 3D center, radius, thickness and
  extrusion. ARC additionally serializes start/end angles.
- POINT uses scalar x/y and version-dependent z, with extrusion and x_ang
  fields in applicable branches.
- LWPOLYLINE serializes 2D vertices; elevation, thickness and extrusion are
  conditional on flag bits. Bulge and width arrays are also conditional and
  their serialized counts must be respected.
- INSERT/MINSERT layouts are version-dependent. The INSERT spec contains
  legacy insertion/scale layouts and later block-header references, insertion
  point, scale, rotation and extrusion. The actual JSON shape must be checked
  against the installed parser revision and real export before mapping fields.

Implementation gate:

1. Do not apply a blanket OCS transform to all primitive types. LINE endpoint
   semantics and the circle/arc/point/polyline elevation/extrusion paths differ.
2. Do not infer a 3D coordinate from a missing z value or infer an elevation
   from unrelated fields.
3. Before enabling any transformed primitive output, record the installed
   LibreDWG version, capture representative records from the real AC1027 JSON,
   and reconcile selected coordinates with an independent CAD reference.
4. Until that evidence exists, keep primitive coordinates explicitly marked
   unverified and keep nested INSERT matrix output as transform-path audit
   data only. No block geometry expansion or engineering quantities are
   authorized by this source inspection alone.

This source audit narrows the next implementation work, but it does not change
the project's completion status or remove the real-file/CAD reconciliation
gate.


## Guarded LINE block-geometry transform adapter — 2026-12-05

Added `dwg_geometry_transform.transform_primitive_record` as a deliberately
narrow first adapter. It accepts LINE only, requires a supported post-R13
file-version label and an explicit caller assertion
`coordinate_semantics="block_local_wcs"`, and transforms both 3D endpoints
through a supplied 4x4 affine matrix. It rejects 2D endpoints, non-finite
coordinates, unsupported entity types, unknown versions and unverified
coordinate semantics. The source record is not mutated.

This is a tested mathematical adapter, not yet connected to block membership
or the nested-instance traversal. It does not prove that a particular JSON
record satisfies the semantic precondition. Circle, arc, point and LWPOLYLINE
remain unsupported. No production geometry expansion, MINSERT cell expansion,
units, lengths, areas, volumes or BOQ are enabled. Actual AC1027 export and
independent CAD reconciliation remain mandatory before the caller may assert
the coordinate-semantic gate.


## Opt-in nested LINE geometry audit — 2026-12-05

Added `audit_nested_line_geometry` and exposed its default-disabled report in
the offline JSON audit. It resolves block membership, follows the already
bounded nested INSERT instance paths, and can transform LINE endpoints into
the containing root-block frame. The operation requires an explicit
`coordinate_semantics="block_local_wcs"` assertion and is limited by
`max_lines`. Unsupported or ambiguous member references are diagnosed.
The default audit does not transform geometry and reports
`disabled_pending_coordinate_validation`.

The opt-in path is a controlled capability, not evidence that the current
real-world DWG meets its semantic precondition. Do not enable it for production
until the installed LibreDWG version, representative real JSON records and
independent CAD coordinates have been reconciled. Only LINE is supported;
other primitives, top-level model-space geometry, MINSERT array replication,
units and quantities remain out of scope.


## LibreDWG raw LWPOLYLINE closed-flag semantics (2026-12-05)

The native JSON geometry adapter reads LibreDWG's internal raw DWG flag,
not DXF group code 70 after DXF translation. LibreDWG defines
`FLAG_LWPOLYLINE_CLOSED = 512` (0x200); its own discussion and decoder
examples confirm that bit for raw DWG LWPOLYLINE records:
[LibreDWG issue #658](https://github.com/LibreDWG/libredwg/issues/658).
The DXF interchange representation instead documents group-code 70 bit 1
as Closed:
[Autodesk LWPOLYLINE DXF reference](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-748FC305-F3F2-4F74-825A-61F04D757A50.htm).
These values must not be interchanged. Synthetic tests now cover raw flags
0, 1, 128, 512 and 528. This validates the adapter's flag interpretation;
it does not replace checking the installed LibreDWG serializer and a real
DWG export.


## Unsupported-entity schema discovery

The offline JSON audit's field-shape inventory now includes records for every
string-valued entity type, not only the currently supported geometry types.
It tracks a bounded curated set of serializer fields relevant to common
unsupported geometry such as SPLINE and HATCH (control/fit points, knots,
weights, degree, boundary paths, normals and related metadata). These fields
are schema evidence only; they do not enable geometry extraction or quantity
calculations. This allows real JSON exports to guide the next entity adapters
without guessing their serialized layouts.


The field-shape inventory also distinguishes homogeneous arrays from mixed
arrays. For example, a serializer field containing both nested coordinate
arrays and strings is reported as `array:mixed[nested,str]`, rather than being
classified only from its first element. This is diagnostic schema evidence;
it does not coerce, repair, or accept malformed geometry values.


The audit discovers serializer field names dynamically from all records with a
string-valued `entity` field and from `BLOCK_HEADER` records, in addition to
its curated field catalogue. This avoids silently missing version- or
entity-specific fields. The output catalogue is capped at 512 names; the
report's `omitted_field_shape_name_occurrences` counts excluded field-name occurrences. The
catalogue is filled in deterministic source order and does not retain an
unbounded set of omitted names.
Field-shape discovery is diagnostic only and does not imply semantic support.
