# DWG Native Intake v1

## Goal

Establish a native DWG parsing boundary for MEHR AI STUDIO. This milestone uses
an externally installed LibreDWG `dwgread` executable to export JSON. It is
not a geometry engine, BOQ engine, or engineering approval system.

## Runtime contract

- Input: one local `.dwg` path.
- Parser: LibreDWG `dwgread`, resolved from `PATH` or `MEHR_DWGREAD_BIN`.
- Invocation: argument array; `shell=False`; bounded input size and timeout.
- Output: temporary JSON file, parsed and summarized, then automatically removed.
- The original drawing is never modified.
- Parser errors fail closed; no partial success is reported as a successful analysis.

Install LibreDWG separately and verify `dwgread --version` before using the tool.
The upstream 0.15 release is marked beta. Its license is GPL-3.0-or-later; a
distribution/licensing review is required before bundling it with a proprietary
product. See the upstream [release notes](https://github.com/LibreDWG/libredwg/releases)
and [NEWS](https://github.com/LibreDWG/libredwg/blob/master/NEWS).

## Current capability boundary

The tool reports source SHA-256, parser exit status, JSON root type, JSON size,
and top-level JSON keys. It does **not** yet prove that all entities were read.
It does not normalize units, expand nested block inserts, map layers, interpret
dimensions, or calculate quantities.

## Acceptance gates

1. Parser installation and version are recorded on the target machine.
2. At least one representative DWG from the target workflow is parsed.
3. Entity counts and layer inventory are reconciled against a trusted CAD viewer.
4. Unknown, skipped, proxy, xref, and unsupported entities are explicitly surfaced.
5. Units and block transforms are validated before any geometric quantities are used.
6. Only after these gates pass may normalized geometry and quantity-takeoff work begin.

## Security notes

DWG files are untrusted binary inputs. Run the parser in a restricted OS account
or isolated worker with CPU, memory, filesystem, and time limits before exposing
this operation to remote uploads. The Python wrapper adds a size limit, timeout,
temporary output directory, and no-shell process invocation; it is not itself a
full OS sandbox.
