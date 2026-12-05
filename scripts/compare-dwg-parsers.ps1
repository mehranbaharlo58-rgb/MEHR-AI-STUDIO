[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$DwgPath,

    [string]$OutputDirectory = (Join-Path $PSScriptRoot "..\artifacts\dwg-cross-parser")
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$dwg = (Resolve-Path -LiteralPath $DwgPath).Path
if ([System.IO.Path]::GetExtension($dwg).ToLowerInvariant() -ne ".dwg") {
    throw "Input must be a .dwg file."
}

$dwgreadCommand = Get-Command "dwgread" -ErrorAction Stop
$dotnetCommand = Get-Command "dotnet" -ErrorAction Stop

$pythonCandidates = @(
    (Join-Path $repoRoot ".venv\Scripts\python.exe"),
    (Join-Path $repoRoot ".venv311\Scripts\python.exe")
)
$pythonExecutable = $pythonCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $pythonExecutable) {
    $pythonCommand = Get-Command "python" -ErrorAction Stop
    $pythonExecutable = $pythonCommand.Source
}

$outputPath = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $outputPath -Force | Out-Null

$libreJson = Join-Path $outputPath "libredwg-export.json"
$libreAudit = Join-Path $outputPath "libredwg-audit.json"
$acadReport = Join-Path $outputPath "acadsharp-report.json"
$comparison = Join-Path $outputPath "cross-parser-comparison.json"

foreach ($candidate in @($libreJson, $libreAudit, $acadReport, $comparison)) {
    if (Test-Path -LiteralPath $candidate) {
        throw "Refusing to overwrite an existing output file: $candidate. Choose a clean output directory."
    }
}

$previousPythonPath = $env:PYTHONPATH
$sourcePath = Join-Path $repoRoot "src"
if ([string]::IsNullOrWhiteSpace($previousPythonPath)) {
    $env:PYTHONPATH = $sourcePath
}
else {
    $env:PYTHONPATH = $sourcePath + [System.IO.Path]::PathSeparator + $previousPythonPath
}

try {
    Write-Output "1/4 Exporting the supplied DWG through LibreDWG..."
    & $dwgreadCommand.Source --format JSON -o $libreJson $dwg
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $libreJson -PathType Leaf)) {
        throw "LibreDWG export failed (exit code: $LASTEXITCODE)."
    }

    Write-Output "2/4 Auditing the LibreDWG JSON and recording the original DWG SHA-256..."
    & $pythonExecutable -m mehr_ai_studio.dwg_json_audit $libreJson --source-dwg $dwg --output $libreAudit
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $libreAudit -PathType Leaf)) {
        throw "LibreDWG JSON audit failed (exit code: $LASTEXITCODE)."
    }

    Write-Output "3/4 Reading the same DWG through ACadSharp..."
    $probeProject = Join-Path $repoRoot "tools\acadsharp-probe\AcadSharpProbe.csproj"
    $acadOutput = & $dotnetCommand.Source run --project $probeProject --configuration Release -- $dwg
    if ($LASTEXITCODE -ne 0) {
        throw "ACadSharp probe failed (exit code: $LASTEXITCODE)."
    }
    $acadText = [string]::Join([Environment]::NewLine, $acadOutput)
    $utf8NoBom = New-Object -TypeName System.Text.UTF8Encoding -ArgumentList $false
    [System.IO.File]::WriteAllText($acadReport, $acadText + [Environment]::NewLine, $utf8NoBom)

    Write-Output "4/4 Comparing entity counts with source-DWG hash verification..."
    & $pythonExecutable -m mehr_ai_studio.dwg_cross_parser $libreAudit $acadReport --output $comparison
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $comparison -PathType Leaf)) {
        throw "Cross-parser comparison failed (exit code: $LASTEXITCODE)."
    }

    Write-Output "Completed. Reports:"
    Write-Output $libreAudit
    Write-Output $acadReport
    Write-Output $comparison
}
finally {
    $env:PYTHONPATH = $previousPythonPath
}
