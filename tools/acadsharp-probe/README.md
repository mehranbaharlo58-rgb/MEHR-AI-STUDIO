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
version. The LibreDWG audit report separately records the JSON export SHA-256
and, when `--source-dwg` is supplied, the original DWG SHA-256. The comparison
command requires that original-DWG fingerprint and rejects reports whose
source-DWG SHA-256 values differ. The JSON export hash is never compared to the
binary DWG hash. The comparison checks only LibreDWG's entity-record count
against ACadSharp's summed block entity occurrence count and reports the delta.
The original DWG path is an operator-supplied association; the recommended
workflow is to generate the LibreDWG JSON export from that same DWG immediately
before running the audit.

## Interpretation limits

- Block entity occurrences are grouped by block definition; they are not a
  count of unique source objects and do not represent fully expanded INSERT
  instances.
- The comparison is a coarse structural cross-parser check only. It does not
  compare entity types, handles, block membership, coordinates, or properties.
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
