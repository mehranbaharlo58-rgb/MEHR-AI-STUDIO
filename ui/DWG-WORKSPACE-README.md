# DWG Engineering Workspace — Preview

This is an isolated UI preview, not yet the production DWG viewer.

## Run locally

Keep these files in the same folder:
- `index.html`
- `dwg-workspace.html`
- `dwg-workspace-demo.json` (optional synthetic fixture)

Open `index.html` in a browser. Use the DWG Engineering Workspace card to open the drawing view. In that view, choose **Open JSON drawing** and select a LibreDWG JSON export.

## Export JSON from a DWG on Windows

Run this with LibreDWG installed and replace the input path:

```powershell
$dwg = "D:\path\to\drawing.dwg"
$json = Join-Path $PWD "drawing.json"
dwgread --format JSON -o $json $dwg
```

If `dwgread` is not on PATH, call the full executable path, for example:

```powershell
& "C:\Tools\LibreDWG-0.15.9511\dwgread.exe" --format JSON -o $json $dwg
```

Then load `drawing.json` in the workspace. The browser reads the JSON locally; it does not upload the drawing to a server.

## Current rendering scope

- LINE, CIRCLE, ARC, POINT
- LWPOLYLINE with bulge-based circular segments
- Raw record counts and a count of records that were not rendered

## Explicit limitations

- This preview consumes LibreDWG JSON, not binary DWG directly.
- It is not a full CAD editor; pan, measurement, save, and editing are not implemented.
- INSERT/MINSERT expansion, nested block transforms, OCS/WCS normalization, dimensions, HATCH, SPLINE, text fidelity, layer resolution/visibility, and unit verification are not implemented.
- ARC angle interpretation and all geometry must be reconciled against a trusted CAD viewer before engineering use.
- The demo JSON is synthetic and is only for checking the interface. It is not evidence of parsing the user's real drawing.
- Do not use the preview for quantity takeoff, structural decisions, or construction execution.

## Status

Prototype branch: `feat/dwg-workspace-prototype`

No merge or deployment is implied by this preview.
