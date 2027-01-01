# Point the Windows desktop shortcut at the newest local release executable.
# This script never installs the package and never changes user data.
$ErrorActionPreference = 'Stop'

if ($env:OS -ne 'Windows_NT') {
    throw 'Desktop shortcut refresh is supported on Windows only.'
}

$root = Split-Path -Parent $PSScriptRoot
if ($args.Count -gt 0 -and $args[0]) {
    $target = [IO.Path]::GetFullPath($args[0])
} else {
    $candidates = @(
        (Join-Path $root 'src-tauri\target\release\studyflow.exe'),
        (Join-Path $root 'src-tauri\target\release\prismxxt.exe')
    )
    $target = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}

if (-not $target -or -not (Test-Path -LiteralPath $target -PathType Leaf)) {
    throw 'No Windows release executable was found. Build the release first.'
}

$desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $desktop) { $desktop = Join-Path $env:USERPROFILE 'Desktop' }
$shortcutPath = Join-Path $desktop 'prismxxt.lnk'
$iconPath = Join-Path $root 'src-tauri\icons\icon.ico'
if (-not (Test-Path -LiteralPath $iconPath -PathType Leaf)) { $iconPath = $target }

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = Split-Path -Parent $target
$shortcut.IconLocation = "$iconPath,0"
$shortcut.Description = 'prismxxt Windows desktop app'
$shortcut.Save()

$hash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
Write-Host "Desktop shortcut: $shortcutPath"
Write-Host "Target: $target"
Write-Host "Target SHA-256: $hash"
