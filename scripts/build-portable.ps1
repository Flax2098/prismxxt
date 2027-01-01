# Build the no-install portable ZIP next to the Inno Setup installer.
# The ZIP exists because unsigned executables on this machine can only create
# directories inside the project workspace, so %TEMP% based installers fail.
# Keep this file ASCII-only: Windows PowerShell 5.1 misreads UTF-8 without BOM.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$config = [IO.File]::ReadAllText((Join-Path $root 'src-tauri\tauri.conf.json')) | ConvertFrom-Json
$version = [string]$config.version
$release = Join-Path $root 'src-tauri\target\release'
$exe = Join-Path $release 'studyflow.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    throw "Missing release build: $exe - run 'npm run tauri -- build' first"
}
$bridge = Join-Path $release 'bin\studyflow-bridge\studyflow-bridge.exe'
if (-not (Test-Path -LiteralPath $bridge)) {
    throw "Missing sidecar: $bridge - run scripts/build-inno.ps1 first (it stages resources)"
}
$readmeSource = Join-Path $root 'packaging\portable\README.txt'
if (-not (Test-Path -LiteralPath $readmeSource)) { throw "Missing $readmeSource" }

$stageRoot = Join-Path $root 'build\portable'
$stage = Join-Path $stageRoot 'prismxxt'
if (Test-Path -LiteralPath $stageRoot) { Remove-Item -LiteralPath $stageRoot -Recurse -Force }
New-Item -ItemType Directory -Force -Path $stage | Out-Null

Copy-Item -LiteralPath $exe -Destination $stage
foreach ($item in @('bin', 'legal', 'legacy')) {
    $source = Join-Path $release $item
    if (-not (Test-Path -LiteralPath $source)) { throw "Missing release artifact: $source" }
    Copy-Item -LiteralPath $source -Destination (Join-Path $stage $item) -Recurse
}
Copy-Item -LiteralPath (Join-Path $root 'src-tauri\icons\icon.ico') -Destination $stage
Copy-Item -LiteralPath $readmeSource -Destination (Join-Path $stage 'README.txt')

$outputDirectory = Join-Path $release 'bundle\portable'
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
$zipPath = Join-Path $outputDirectory "prismxxt-$version-portable-x64.zip"
if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }

$tar = Join-Path $env:SystemRoot 'System32\tar.exe'
if (-not (Test-Path -LiteralPath $tar)) { throw "Missing $tar (needed for a UTF-8 aware ZIP)" }
& $tar -a -c -f $zipPath -C $stageRoot 'prismxxt'
if ($LASTEXITCODE -ne 0) { throw "tar failed with exit code $LASTEXITCODE" }

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zipPath).Hash.ToLowerInvariant()
Write-Host ('Portable ZIP: ' + $zipPath)
Write-Host ('Size: ' + [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB, 2) + ' MiB')
Write-Host ('SHA-256: ' + $hash)
& (Join-Path $PSScriptRoot 'update-desktop-shortcut.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Desktop shortcut refresh failed' }
