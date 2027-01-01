# Build the Windows installer with Inno Setup 7.
# This replaces the NSIS bundling step: NSIS installers cannot run on machines
# that block unsigned setups from writing to %TEMP%.
#
# Prerequisite: run scripts/build-windows.ps1, or at least
#   npm run tauri -- build        (produces src-tauri/target/release/studyflow.exe)
#   scripts/build-sidecar.ps1     (produces packaging/sidecar/studyflow-bridge/)
# This script stages the runtime resources the installer needs and then compiles
# packaging/inno/studyflow.iss.
param(
    [string]$Compiler = 'D:\Program Files\Inno Setup 7\ISCC.exe',
    [string]$Script = 'packaging\inno\studyflow.iss'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path -LiteralPath $Compiler)) {
    throw "Inno Setup compiler not found: $Compiler (pass -Compiler <path to ISCC.exe>)"
}

$release = Join-Path $root 'src-tauri\target\release'
$exe = Join-Path $release 'studyflow.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    throw "Missing release build: $exe - run 'npm run tauri -- build' first"
}

# Stage the same resources that tauri.conf.json declares (bundle.resources),
# because the Tauri bundler is disabled and only the Inno script copies files.
$configPath = Join-Path $root 'src-tauri\tauri.conf.json'
$config = [IO.File]::ReadAllText($configPath) | ConvertFrom-Json
# bundle.resources paths are written relative to src-tauri (the directory that
# holds tauri.conf.json), not relative to the repository root.
$srcTauri = Join-Path $root 'src-tauri'
function Resolve-RepoPath([string]$relative) {
    return [IO.Path]::GetFullPath((Join-Path $srcTauri $relative))
}

$copied = 0
foreach ($entry in $config.bundle.resources.PSObject.Properties) {
    $source = Resolve-RepoPath $entry.Name
    $target = Join-Path $release $entry.Value
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Missing resource: $source"
    }
    $targetDirectory = Split-Path -Parent $target
    if (-not (Test-Path -LiteralPath $targetDirectory)) {
        New-Item -ItemType Directory -Force -Path $targetDirectory | Out-Null
    }
    if (Test-Path -LiteralPath $source -PathType Container) {
        # A PyInstaller directory ships its own _internal tree; keep it a directory
        # so the sidecar never has to unpack itself at run time.
        if (Test-Path -LiteralPath $target) {
            Remove-Item -LiteralPath $target -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        Copy-Item -Path (Join-Path $source '*') -Destination $target -Recurse -Force
    } else {
        Copy-Item -LiteralPath $source -Destination $target -Force
    }
    $copied++
}
# A leftover one-file sidecar from an older build must never ship: that build
# unpacks itself into %TEMP% and dies where unsigned binaries may not write there.
foreach ($stale in @((Join-Path $release 'bin\studyflow-bridge.exe'), (Join-Path $root 'packaging\sidecar\studyflow-bridge.exe'))) {
    if (Test-Path -LiteralPath $stale) {
        Remove-Item -LiteralPath $stale -Force
    }
}
Write-Host "Staged $copied resource file(s) into $release"

# The legacy scripts ship next to the executable and are listed by the .iss.
$legacySource = Join-Path $root 'legacy\zhidao'
$legacyTarget = Join-Path $release 'legacy\zhidao'
if (Test-Path -LiteralPath $legacySource) {
    New-Item -ItemType Directory -Force -Path $legacyTarget | Out-Null
    Copy-Item -Path (Join-Path $legacySource '*') -Destination $legacyTarget -Force -Recurse
    Write-Host "Staged legacy assets into $legacyTarget"
}

$required = @(
    (Join-Path $release 'studyflow.exe'),
    (Join-Path $release 'bin\studyflow-bridge\studyflow-bridge.exe'),
    (Join-Path $release 'legal'),
    (Join-Path $release 'legacy\zhidao')
)
foreach ($item in $required) {
    if (-not (Test-Path -LiteralPath $item)) {
        throw "Missing release artifact: $item"
    }
}

$outputDirectory = Join-Path $release 'bundle\inno'
if (Test-Path -LiteralPath $outputDirectory) {
    Get-ChildItem -LiteralPath $outputDirectory -Filter 'prismxxt-*-x64-setup.exe' |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
}

$issPath = Join-Path $root $Script
$issText = [IO.File]::ReadAllText($issPath)
$issVersionMatch = [regex]::Match($issText, '#define\s+AppVersion\s+"([^"]+)"')
if (-not $issVersionMatch.Success) {
    throw "Could not read #define AppVersion from $issPath"
}
$configuredVersion = [string]$config.version
if ($issVersionMatch.Groups[1].Value -cne $configuredVersion) {
    throw "Version mismatch: tauri.conf.json says $configuredVersion but $Script says $($issVersionMatch.Groups[1].Value). Update both before packaging."
}

& $Compiler (Join-Path $root $Script)
if ($LASTEXITCODE -ne 0) {
    throw "ISCC failed with exit code $LASTEXITCODE"
}

$setup = Get-ChildItem (Join-Path $release 'bundle\inno') -Filter 'prismxxt-*-x64-setup.exe' |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($null -eq $setup) {
    throw 'Compilation succeeded but no installer was produced'
}
& (Join-Path $PSScriptRoot 'update-desktop-shortcut.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Desktop shortcut refresh failed' }

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $setup.FullName).Hash.ToLowerInvariant()
Write-Host ('Installer: ' + $setup.FullName)
Write-Host ('Size: ' + [math]::Round($setup.Length / 1MB, 2) + ' MiB (' + $setup.Length + ' bytes)')
Write-Host ('SHA-256: ' + $hash)
