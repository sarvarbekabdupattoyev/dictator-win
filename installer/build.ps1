# Builds dist\Dictator-Setup-<version>.exe (and dist\SHA256SUMS.txt).
#
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1 [-Version 0.2.0]
#
# Needs: uv (https://docs.astral.sh/uv/) and Inno Setup 6.7+ (winget install JRSoftware.InnoSetup).
# Optional code signing: set SIGNTOOL to a full sign command with $f where the file goes, e.g.
#   $env:SIGNTOOL = 'signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /f cert.pfx /p **** $f'
[CmdletBinding()]
param(
    [string]$Version,
    # The Rust helper to ship (default: native\target\release\dictator-native.exe, built here when cargo exists).
    [string]$NativeExe,
    # Fail instead of building a setup without the helper (the release workflow sets DICTATOR_REQUIRE_NATIVE=1).
    [switch]$RequireNative
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$dist = Join-Path $root 'dist'
$env:UV_SYSTEM_CERTS = '1'      # corporate TLS inspection: trust the Windows certificate store

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

if (-not $Version) {
    $Version = (Select-String -Path (Join-Path $root 'pyproject.toml') -Pattern '^version = "([^"]+)"').Matches[0].Groups[1].Value
}
Write-Host "Dictator $Version"

Step 'Wheel'
New-Item -ItemType Directory -Force $dist | Out-Null
Get-ChildItem $dist -Filter 'dictator_win-*.whl' -ErrorAction SilentlyContinue | Remove-Item -Force
uv build --wheel --out-dir $dist $root
if ($LASTEXITCODE -ne 0) { throw 'uv build failed' }
$wheel = Get-ChildItem $dist -Filter "dictator_win-$Version-*.whl" | Select-Object -First 1
if (-not $wheel) { throw "no wheel for version $Version in $dist (does pyproject.toml say $Version?)" }

# The wheel must never carry this PC's certificate exports or caches.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::OpenRead($wheel.FullName)
try {
    $bad = $zip.Entries | Where-Object { $_.FullName -match '\.(crt|pem|pfx|key)$|__pycache__|\.env$' }
    if ($bad) { throw "wheel contains files that must not ship: $($bad.FullName -join ', ')" }
    Write-Host "$($wheel.Name): $($zip.Entries.Count) files"
} finally { $zip.Dispose() }

Step 'Native helper'
if (-not $RequireNative -and $env:DICTATOR_REQUIRE_NATIVE -eq '1') { $RequireNative = $true }
if (-not $NativeExe) {
    $NativeExe = Join-Path $root 'native\target\release\dictator-native.exe'
    if (-not (Test-Path $NativeExe) -and (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Push-Location (Join-Path $root 'native')
        try {
            cargo build --locked --release          # CPU build; the toolchain is pinned in native/rust-toolchain.toml
            if ($LASTEXITCODE -ne 0) { throw 'cargo build failed' }
        } finally { Pop-Location }
    }
}
if (Test-Path $NativeExe) {
    $NativeExe = (Resolve-Path $NativeExe).Path
    Write-Host "dictator-native.exe: $NativeExe ($([math]::Round((Get-Item $NativeExe).Length / 1MB, 1)) MB)"
} elseif ($RequireNative) {
    throw "dictator-native.exe not found ($NativeExe): build it with 'cargo build --locked --release' in native\"
} else {
    Write-Warning 'no dictator-native.exe: this setup ships without the native helper (Python fallbacks only)'
    $NativeExe = ''
}

Step 'Inno Setup'
$iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
    $iscc = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) { throw 'ISCC.exe not found: winget install JRSoftware.InnoSetup' }

$repoUrl = ''
if ($env:GITHUB_REPOSITORY) {
    $repoUrl = "https://github.com/$env:GITHUB_REPOSITORY"
} else {
    $ErrorActionPreference = 'Continue'      # no remote yet is fine: the .iss has a default
    $remote = git -C $root remote get-url origin 2>$null
    $ErrorActionPreference = 'Stop'
    if ($LASTEXITCODE -eq 0 -and $remote) {
        $repoUrl = "$remote".Trim() -replace '^git@github\.com:', 'https://github.com/' -replace '\.git$', ''
    }
}

$isccArgs = @("/DAppVersion=$Version", "/DWheelFile=$($wheel.Name)", "/DWheelDir=$dist", '/Q')
if ($repoUrl) { $isccArgs += "/DRepoUrl=$repoUrl" }
if ($NativeExe) { $isccArgs += "/DNativeExe=$NativeExe" }
if ($env:SIGNTOOL) { $isccArgs += @('/DSign', "/Ssigntool=$env:SIGNTOOL") }
& $iscc @isccArgs (Join-Path $PSScriptRoot 'dictator.iss')
if ($LASTEXITCODE -ne 0) { throw "ISCC failed ($LASTEXITCODE)" }

$setup = Join-Path $dist "Dictator-Setup-$Version.exe"
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
Set-Content -Path (Join-Path $dist 'SHA256SUMS.txt') -Value "$hash  Dictator-Setup-$Version.exe" -Encoding ascii
Step 'Done'
Write-Host "$setup  ($([math]::Round((Get-Item $setup).Length / 1MB, 1)) MB)"
Write-Host "SHA-256 $hash"
