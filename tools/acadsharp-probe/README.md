# ACadSharp DWG cross-parser probe

This optional .NET 10 command-line probe reads a DWG through the MIT-licensed
ACadSharp library and emits a deterministic JSON inventory of block records
and entity-type occurrence counts. It is intended as an independent comparison
source for MEHR's LibreDWG JSON intake; it is not the production parser.

## Run

```bash
dotnet run --project tools/acadsharp-probe -- path/to/drawing.dwg > acadsharp-report.json
mehr-ai-studio-dwg-json-audit path/to/libredwg-export.json --source-dwg path/to/drawing.dwg --output libredwg-audit.json
mehr-ai-studio-dwg-cross-parser libredwg-audit.json acadsharp-report.json
```

The ACadSharp report includes the input DWG SHA-256 and parser assembly
version. Schema v2 also emits bounded (10,000 maximum) raw parser-native geometry
samples for LINE, ARC, and CIRCLE entities, with block, handle, and layer metadata.
These coordinates are explicitly marked OCS/WCS and drawing-unit unverified; they
are not normalized engineering coordinates. Non-finite geometry is excluded and
counted. The LibreDWG audit report separately records the JSON export SHA-256
and, when `--source-dwg` is supplied, the original DWG SHA-256. The comparison
command requires that original-DWG fingerprint and rejects reports whose
source-DWG SHA-256 values differ. The JSON export hash is never compared to the
binary DWG hash. The comparison checks LibreDWG's entity-record count
against ACadSharp's summed block entity occurrence count and reports the delta. It
also includes a diagnostic inventory of raw type labels and counts from each parser,
showing exact-label overlap and parser-only labels. Type counts are deliberately not
compared: the parsers' record domains and type-name conventions have not been proven
equivalent, and no aliases are guessed. Raw entity handle inventories are also compared
as diagnostics (up to 100,000 unique handles per parser), with exact overlap and a bounded
difference preview; truncated inventories are never reported as a full match. The ACadSharp
per-block inventory additionally emits each block's raw handle and a bounded list of its
unique member entity handles (up to 100,000 per block), with count and truncation metadata.
The LibreDWG audit now emits a similarly bounded inventory from each BLOCK_HEADER's
`entities` references. The comparator joins blocks only by exact, unique raw block name,
then reports member-handle overlap and bounded parser-only differences. Duplicate block
names are excluded; no case folding or aliases are applied. Truncated or unavailable
inventories never produce a full-set match. This remains a diagnostic only: matching names
and handles do not prove equivalent ownership, geometry, coordinates, or entity semantics.
The original DWG path is an operator-supplied association; the recommended
workflow is to generate the LibreDWG JSON export from that same DWG immediately
before running the audit.

## One-command Windows validation

From the repository root, run:

```powershell
.\scripts\compare-dwg-parsers.ps1 -DwgPath "C:\drawings\sample.dwg"
```

The wrapper first creates a bounded (100 MiB) snapshot while holding a
read-only file handle that denies concurrent writers on Windows. Both LibreDWG
and ACadSharp then read that exact staged byte sequence; the audit records its
SHA-256. The temporary snapshot is removed after the run. It requires
LibreDWG's `dwgread` on
PATH, .NET 10, and the project's Python dependencies installed (or Python on
PATH). It refuses to overwrite existing report files in the selected output
directory. The wrapper has not yet been executed on the operator's Windows
machine.

## Interpretation limits

- Block entity occurrences are grouped by block definition; they are not a
  count of unique source objects and do not represent fully expanded INSERT
  instances.
- The comparison is a coarse structural cross-parser check only. Raw entity-type
  distributions are diagnostic; exact labels are not treated as semantic aliases and
  per-type counts are not compared. Raw entity handles and per-block member handles are
  compared diagnostically. Block membership matching uses exact unique block names only;
  duplicate names, unavailable inventories, and truncated inventories are not treated as
  matches. No semantic ownership or geometry equivalence is inferred.
- Matching entity counts do not prove that geometry, OCS/WCS transforms,
  visibility, attributes, or source completeness are correct.
- This probe does not calculate lengths, areas, volumes, units, quantities,
  or BOQ.
- A successful read is parser evidence only. Compare the same file against a
  trusted CAD application before enabling engineering calculations.

## License and reuse

ACadSharp is a separate dependency under the MIT license. Its copyright and
license notices must be retained when redistributing the dependency. The probe
is MEHR integration code and does not copy ACadSharp source files.
