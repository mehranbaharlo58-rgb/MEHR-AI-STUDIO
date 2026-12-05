# Independent DXF structural probe

MEHR includes an optional read-only DXF probe backed by
[ezdxf](https://github.com/mozman/ezdxf), an MIT-licensed Python library.

Install the optional dependency with:

```bash
pip install -e ".[cad-dxf]"
```

Run:

```bash
mehr-ai-studio-dxf-probe drawing.dxf
```

The probe accepts ASCII and binary DXF files supported by ezdxf. It records
the input SHA-256, parser version, DXF version, declared `$INSUNITS`, modelspace
entity type counts, layer names, and block definition names. Previews are
bounded.

This adapter is a separate DXF QA path; it does not convert DWG, compare
geometry against a DWG parser, normalize OCS/WCS coordinates, expand INSERT
geometry, verify engineering units, or calculate quantities. A declared
`$INSUNITS` value is reported as unverified metadata. The probe does not run
ezdxf's document auditor or modify/save the source file.

The package is optional so installations that only need native DWG intake do
not acquire an additional dependency. ezdxf is MIT licensed; no ezdxf source
code is copied into this repository.
