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

# Prefer the explicit executable path used by native DWG intake. Fall back to PATH.
$dwgreadPath = $env:MEHR_DWGREAD_BIN
if ([string]::IsNullOrWhiteSpace($dwgreadPath)) {
    $dwgreadCommand = Get-Command "dwgread" -ErrorAction Stop
    $dwgreadPath = $dwgreadCommand.Source
}
else {
    if (-not (Test-Path -LiteralPath $dwgreadPath -PathType Leaf)) {
        throw "MEHR_DWGREAD_BIN does not point to an existing executable: $dwgreadPath"
    }
    $dwgreadPath = (Resolve-Path -LiteralPath $dwgreadPath).Path
}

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

$snapshotDirectory = Join-Path $outputPath (".dwg-snapshot-" + [guid]::NewGuid().ToString("N"))
$snapshotDwg = Join-Path $snapshotDirectory "source.dwg"
$maxInputBytes = 100MB

$previousPythonPath = $env:PYTHONPATH
$sourcePath = Join-Path $repoRoot "src"
if ([string]::IsNullOrWhiteSpace($previousPythonPath)) {
    $env:PYTHONPATH = $sourcePath
}
else {
    $env:PYTHONPATH = $sourcePath + [System.IO.Path]::PathSeparator + $previousPythonPath
}

try {
    Write-Output "0/4 Creating one bounded, stable DWG snapshot for both parsers..."
    New-Item -ItemType Directory -Path $snapshotDirectory -ErrorAction Stop | Out-Null
    $sourceStream = $null
    $snapshotStream = $null
    try {
        $sourceStream = [System.IO.File]::Open(
            $dwg,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            [System.IO.FileShare]::Read
        )
        if ($sourceStream.Length -le 0 -or $sourceStream.Length -gt $maxInputBytes) {
            throw "Input DWG must be non-empty and no larger than 100 MiB."
        }
        $snapshotStream = [System.IO.File]::Open(
            $snapshotDwg,
            [System.IO.FileMode]::CreateNew,
            [System.IO.FileAccess]::Write,
            [System.IO.FileShare]::None
        )
        $buffer = New-Object byte[] (1MB)
        [long]$copiedBytes = 0
        while (($bytesRead = $sourceStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            $copiedBytes += $bytesRead
            if ($copiedBytes -gt $maxInputBytes) {
                throw "Input DWG grew beyond the 100 MiB snapshot limit."
            }
            $snapshotStream.Write($buffer, 0, $bytesRead)
        }
        $snapshotStream.Flush($true)
        if ($copiedBytes -ne $sourceStream.Length -or $copiedBytes -ne $snapshotStream.Length) {
            throw "Input DWG changed while the stable snapshot was being created."
        }
    }
    finally {
        if ($snapshotStream) { $snapshotStream.Dispose() }
        if ($sourceStream) { $sourceStream.Dispose() }
    }

    Write-Output "1/4 Exporting the stable DWG snapshot through LibreDWG..."
    Write-Output "LibreDWG executable: $dwgreadPath"
    & $dwgreadPath --format JSON -o $libreJson $snapshotDwg
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $libreJson -PathType Leaf)) {
        throw "LibreDWG export failed (exit code: $LASTEXITCODE)."
    }

    Write-Output "2/4 Auditing the LibreDWG JSON and recording the original DWG SHA-256..."
    & $pythonExecutable -m mehr_ai_studio.dwg_json_audit $libreJson --source-dwg $snapshotDwg --output $libreAudit
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $libreAudit -PathType Leaf)) {
        throw "LibreDWG JSON audit failed (exit code: $LASTEXITCODE)."
    }

    Write-Output "3/4 Building and running the ACadSharp probe against the same DWG..."
    $probeProject = Join-Path $repoRoot "tools\acadsharp-probe\AcadSharpProbe.csproj"
    & $dotnetCommand.Source build $probeProject --configuration Release --nologo --verbosity quiet
    if ($LASTEXITCODE -ne 0) {
        throw "ACadSharp probe build failed (exit code: $LASTEXITCODE)."
    }

    $probeAssembly = Join-Path $repoRoot "tools\acadsharp-probe\bin\Release\net10.0\AcadSharpProbe.dll"
    if (-not (Test-Path -LiteralPath $probeAssembly -PathType Leaf)) {
        throw "ACadSharp probe assembly was not produced: $probeAssembly"
    }

    $acadOutput = & $dotnetCommand.Source $probeAssembly $snapshotDwg
    if ($LASTEXITCODE -ne 0) {
        throw "ACadSharp probe failed (exit code: $LASTEXITCODE)."
    }
    $acadText = [string]::Join([Environment]::NewLine, $acadOutput)
    if ([string]::IsNullOrWhiteSpace($acadText)) {
        throw "ACadSharp probe produced an empty report."
    }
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
    if (Test-Path -LiteralPath $snapshotDirectory) {
        Remove-Item -LiteralPath $snapshotDirectory -Recurse -Force
    }
}
