# ACadSharp DWG cross-parser probe

This optional .NET 10 command-line probe reads a DWG through the MIT-licensed
ACadSharp library and emits a deterministic JSON inventory of block records
and entity-type occurrence counts. It is intended as an independent comparison
source for MEHR's LibreDWG JSON intake; it is not the production parser.

## Run

```bash
dotnet run --project tools/acadsharp-probe -- path/to/drawing.dwg
```

The report includes the input SHA-256 and ACadSharp assembly version so that
two parser results can be tied to the same source file and parser build.

## Interpretation limits

- Block entity occurrences are grouped by block definition; they are not a
  count of unique source objects and do not represent fully expanded INSERT
  instances.
- This probe does not calculate coordinates, lengths, areas, volumes, units,
  quantities, or BOQ.
- Matching entity counts do not prove that geometry, OCS/WCS transforms,
  visibility, attributes, or source completeness are correct.
- A successful read is parser evidence only. Compare the same file against a
  trusted CAD application before enabling engineering calculations.

## License and reuse

ACadSharp is a separate dependency under the MIT license. Its copyright and
license notices must be retained when redistributing the dependency. The probe
is MEHR integration code and does not copy ACadSharp source files.
