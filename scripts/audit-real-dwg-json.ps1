[CmdletBinding()]
param(
    [string]$JsonPath = "C:\MEHR-DWG-AI-PREVIEW\1401-04-09.json",
    [string]$OutputPath
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$sourcePath = (Resolve-Path $JsonPath).Path
if (-not $OutputPath) {
    $OutputPath = "$sourcePath.audit.json"
}
$outputDirectory = Split-Path -Parent $OutputPath
if ($outputDirectory -and -not (Test-Path -LiteralPath $outputDirectory)) {
    New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
}

$pythonPath = $null
$pythonCandidates = @(
    (Join-Path $repoRoot ".venv\Scripts\python.exe"),
    "C:\MEHR-DWG-AI-PREVIEW\.venv\Scripts\python.exe"
)
foreach ($candidate in $pythonCandidates) {
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $pythonPath = $candidate
        break
    }
}
if (-not $pythonPath) {
    $pythonCommand = Get-Command python -ErrorAction Stop
    $pythonPath = $pythonCommand.Source
}
$previousPythonPath = $env:PYTHONPATH
$sourceRoot = Join-Path $repoRoot "src"

try {
    if ([string]::IsNullOrWhiteSpace($previousPythonPath)) {
        $env:PYTHONPATH = $sourceRoot
    }
    else {
        $env:PYTHONPATH = "$sourceRoot;$previousPythonPath"
    }

    Write-Host "MEHR Native DWG JSON audit"
    Write-Host "Input : $sourcePath"
    Write-Host "Output: $OutputPath"
    Write-Host "Python: $pythonPath"

    & $pythonPath -m mehr_ai_studio.dwg_json_audit $sourcePath --output $OutputPath
    if ($LASTEXITCODE -ne 0) {
        throw "DWG JSON audit failed with exit code $LASTEXITCODE"
    }

    $report = Get-Content -LiteralPath $OutputPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $report.ok) {
        throw "Audit report did not return ok=true"
    }

    Write-Host ""
    Write-Host "===== AUDIT SUMMARY ====="
    Write-Host ("SHA256: {0}" -f $report.source.sha256)
    Write-Host ("JSON bytes: {0}" -f $report.source.size_bytes)
    Write-Host ("DWG version: {0}" -f $report.inventory.dwg_version)
    Write-Host ("OBJECTS: {0}" -f $report.inventory.object_record_count)
    Write-Host ("Entity records: {0}" -f $report.inventory.entity_record_count)
    Write-Host ("Indexed handles: {0}" -f $report.handle_audit.object_handle_index_count)
    Write-Host ("Handle references: {0}" -f $report.handle_audit.handle_reference_count)
    Write-Host ("Unresolved handles: {0}" -f $report.handle_audit.unresolved_handle_reference_count)
    Write-Host ("Extracted primitives: {0}" -f $report.geometry_inventory.extracted_record_count)
    Write-Host ("Malformed + unsupported diagnostics: {0}" -f $report.geometry_inventory.diagnostic_count)
    Write-Host "Malformed primitive types:"
    $report.geometry_inventory.malformed_type_counts | Format-List
    Write-Host ("LWPOLYLINE bulge status: {0}" -f ($report.lwpolyline_bulge_status_counts | ConvertTo-Json -Compress))
    Write-Host "Unsupported entity types:"
    $report.geometry_inventory.unsupported_type_counts | Format-List
    Write-Host "Report written. Source JSON was not modified."
}
finally {
    $env:PYTHONPATH = $previousPythonPath
}
