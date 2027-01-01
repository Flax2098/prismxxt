$ErrorActionPreference = 'Stop'
Set-Location (Resolve-Path (Join-Path $PSScriptRoot '..'))
python -m pip install -e '.[desktop,dev]'
if ($LASTEXITCODE -ne 0) { throw 'Python dependencies failed' }
python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw 'Python tests failed' }
npm ci --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Root npm install failed' }
# frontend/package-lock.json is committed: install exactly the tested dependency tree.
npm ci --prefix frontend --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Frontend npm install failed' }
# Tauri's beforeBuildCommand compiles the frontend exactly once when packaging.
& (Join-Path $PSScriptRoot 'build-sidecar.ps1')
# Tauri's build script requires the bundled sidecar and generated icons to exist.
npm run tauri -- icon packaging/icon.svg
if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed' }
cargo test --locked --manifest-path src-tauri/Cargo.toml
if ($LASTEXITCODE -ne 0) { throw 'Tauri Rust unit tests failed' }
# The Tauri bundler stays off: the installer is produced by Inno Setup, because
# NSIS setups cannot run on machines that block unsigned installers from writing %TEMP%.
npm run tauri -- build
if ($LASTEXITCODE -ne 0) { throw 'Tauri release build failed' }
& (Join-Path $PSScriptRoot 'build-inno.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup packaging failed' }
# The portable ZIP needs no installer: fallback for machines where unsigned
# setups cannot extract to %TEMP%.
& (Join-Path $PSScriptRoot 'build-portable.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Portable ZIP packaging failed' }
& (Join-Path $PSScriptRoot 'update-desktop-shortcut.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Desktop shortcut refresh failed' }
Write-Host 'Installer: src-tauri/target/release/bundle/inno/  Portable: src-tauri/target/release/bundle/portable/'
