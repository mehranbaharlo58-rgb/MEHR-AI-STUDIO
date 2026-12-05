# DWG Native Intake v1

## Goal

Establish a native DWG parsing boundary for MEHR AI STUDIO. This milestone uses
an externally installed LibreDWG `dwgread` executable to export JSON. It is
not a geometry engine, BOQ engine, or engineering approval system.

## Runtime contract

- Input: one local `.dwg` path.
- Parser: LibreDWG `dwgread`, resolved from `PATH` or `MEHR_DWGREAD_BIN`.
- Invocation: argument array; `shell=False`; bounded input size and timeout.
- Input is copied into a private temporary directory; parsing and SHA-256 use that staged copy.
- The source file is checked for size/mtime changes during staging; the staged input and JSON output are removed automatically.
- The original drawing is never modified.
- Parser errors and invalid JSON envelopes fail closed.
- The parser's standard output/error streams are discarded rather than buffered; handle-reference traversal is iterative and retains only bounded diagnostic previews.
- JSON decoding rejects duplicate object keys, non-standard constants (`NaN`, `Infinity`, and `-Infinity`), and excessively nested documents; the original parse error remains available in the diagnostic.

Install LibreDWG separately and verify `dwgread --version` before using the tool.
The upstream 0.15 release is marked beta. Its license is GPL-3.0-or-later; a
distribution/licensing review is required before bundling it with a proprietary
product. See the upstream [release notes](https://github.com/LibreDWG/libredwg/releases)
and [NEWS](https://github.com/LibreDWG/libredwg/blob/master/NEWS).

## JSON contract and current inventory

The implementation follows the upstream JSON writer's envelope:
`FILEHEADER`, `HEADER`, and `OBJECTS` are required; `CLASSES` is optional
for older drawing versions. The intake validates these section types and
reports the DWG version string, number of object records, class record count,
header-variable count, malformed object-record count, and symbolic type counts
from LibreDWG's `entity` (entity records) and `object` (non-entity records)
fields. The numeric `type` field is not misinterpreted as a symbolic name.

This is a structural inventory only. It does **not** prove that every source
entity was decoded, nor does it normalize coordinates, units, nested block
inserts, layer semantics, dimensions, or geometric quantities. Entity counts
in the JSON export must be reconciled against a trusted CAD viewer before
engineering use.

## Acceptance gates

1. Parser installation and exact version are recorded on the target machine.
2. At least one representative DWG from the target workflow is parsed.
3. Entity counts and layer inventory are reconciled against a trusted CAD viewer.
4. Unknown, skipped, proxy, xref, and unsupported entities are explicitly surfaced.
5. Units and block transforms are validated before any geometric quantities are used.
6. Only after these gates pass may normalized geometry and quantity-takeoff work begin.

## Security notes

DWG files are untrusted binary inputs. Run the parser in a restricted OS account
or isolated worker with CPU, memory, filesystem, and time limits before exposing
this operation to remote uploads. The Python wrapper adds an input size limit, staged-copy consistency check,
timeout, temporary directory, and no-shell process invocation; it is not itself
a full OS sandbox. The JSON output size is checked after the process
returns, so OS-level disk quotas remain necessary for hostile or unusually
large drawings.


## Primitive geometry receipt

The intake receipt now includes a bounded `geometry_inventory` summary for
LINE, CIRCLE, ARC, POINT, and LWPOLYLINE. It reports extracted/malformed/
unsupported counts and up to five source-record previews. This is raw field
extraction only: coordinates remain unverified source-serialized values,
transforms and unit conversion are not applied, and no measurements or BOQ
quantities are calculated. The full geometry records are not included in the
intake receipt.


## Offline audit of an existing JSON export

The package exposes `mehr-ai-studio-dwg-json-audit` for inspecting an existing
LibreDWG JSON export on the target Windows machine. It reads the JSON file
without modifying it or invoking `dwgread`, enforces a 100 MiB input cap, and
uses strict UTF-8 JSON decoding (rejecting duplicate keys, non-standard numeric constants, and excessive nesting), and writes a bounded report containing:
- source filename, byte size, and SHA-256;
- JSON inventory and known-handle reference audit;
- extracted/malformed/unsupported primitive counts;
- observed serialized field shapes for supported primitives;
- LWPOLYLINE vertex/bulge count status and bounded source previews.

This is the next local validation bridge for the previously exported
`1401-04-09.json`. Its report must be reviewed before claiming that the new
primitive extractor matches the actual LibreDWG 0.15.9511 JSON schema. The
command intentionally does not calculate lengths, areas, angles, volumes, or
BOQ quantities.


For the existing operator export on Windows, the repository includes
`scripts/audit-real-dwg-json.ps1`. From the repository root, run:

```powershell
.\scripts\audit-real-dwg-json.ps1
```

The wrapper defaults to
`C:\MEHR-DWG-AI-PREVIEW\1401-04-09.json`, temporarily sets
`PYTHONPATH` to this repository's `src` directory, invokes the standard-library
audit module, and restores the prior environment variable in a `finally`
block. It writes the report beside the source JSON and prints the key counts.


## Native DWG intake command

The package exposes `mehr-ai-studio-dwg-intake` for direct, read-only
processing of a local `.dwg` file through the installed LibreDWG executable.
It emits the intake receipt as JSON to stdout, or writes it to a separate path
with `--output`. The output path is checked so it cannot overwrite the source
DWG. This command requires LibreDWG on the local machine and does not upload
the drawing to Cloudflare.

Example:

```powershell
mehr-ai-studio-dwg-intake "C:\MEHR-DWG-AI-PREVIEW\1401-04-09.dwg" --output "C:\MEHR-DWG-AI-PREVIEW\1401-04-09.intake.json"
```

This command is a local parser receipt, not the full offline JSON audit. Use
`mehr-ai-studio-dwg-json-audit` on the JSON export when the full handle,
layer, block graph, nested transform, and primitive field-shape report is
required.


## Bounded geometry previews

Primitive extraction keeps complete aggregate counts and LWPOLYLINE bulge-status
counts, but retains only a bounded preview of extracted geometry records. The
native DWG intake keeps at most five records; the offline JSON audit follows its
explicit `--preview-limit` (0–20). The report marks when the preview is
truncated. This prevents a large drawing from duplicating every extracted
primitive in the audit result while preserving whole-file counts.
