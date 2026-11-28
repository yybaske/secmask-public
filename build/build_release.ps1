<#
  SecMask release build (Windows). Used both locally and by GitHub Actions.

  Usage (repository root):
    powershell -ExecutionPolicy Bypass -File build\build_release.ps1            # full build
    powershell -ExecutionPolicy Bypass -File build\build_release.ps1 -SkipTests

  Outputs (dist\release):
    SecMask-Setup-<ver>.exe         installer (per-user, no admin rights)
    SecMask-<ver>-portable.zip      portable version (settings are stored in .\data next to SecMask.exe)
    SHA256SUMS.txt                  SHA-256 checksums

  Code signing (optional; the build works without a certificate):
    Set ONE of the following environment variables before running. Never commit certificates or passwords.
      SIGN_PFX_PATH + SIGN_PFX_PASSWORD   path to a .pfx file and its password
      SIGN_CERT_THUMBPRINT                thumbprint of a certificate in the current user's store
    Optional: SIGN_TIMESTAMP_URL (default http://timestamp.digicert.com), SIGNTOOL (path to signtool.exe)
#>
param(
    [switch]$SkipTests,
    [string]$Python = ""
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$Root = (Get-Location).Path

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "[FAILED] $msg" -ForegroundColor Red; exit 1 }
function Invoke-Checked {
    param([string]$Exe, [string[]]$ArgList)
    & $Exe @ArgList
    if ($LASTEXITCODE -ne 0) { Fail "$Exe $($ArgList -join ' ') (exit $LASTEXITCODE)" }
}

if (-not $Python) {
    if (Test-Path ".venv\Scripts\python.exe") { $Python = ".venv\Scripts\python.exe" } else { $Python = "python" }
}
$env:PYTHONUTF8 = "1"
$env:SECMASK_DISABLE_NLP = "1"
$Ver = (& $Python -c "import re;print(re.search(r'__version__ = \x22(.+?)\x22', open('secmask/__init__.py',encoding='utf-8').read()).group(1))").Trim()
if (-not $Ver) { Fail "could not read version from secmask/__init__.py" }
Write-Host "SecMask $Ver release build" -ForegroundColor Green

$Dist = Join-Path $Root "dist"
$App = Join-Path $Dist "SecMask"
$Out = Join-Path $Dist "release"
if (Test-Path $Out) { Remove-Item -Recurse -Force $Out }
New-Item -ItemType Directory -Force $Out | Out-Null

# ---------------------------------------------------------------- 1. secrets gate
Step "1/9 Secret / personal-data scan of the source tree"
Invoke-Checked $Python @("tools\audit_public_tree.py", ".")

# ---------------------------------------------------------------- 2. tests
if (-not $SkipTests) {
    Step "2/9 Tests"
    $env:QT_QPA_PLATFORM = "offscreen"
    Invoke-Checked $Python @("-m", "pytest", "-q", "-p", "no:cacheprovider")
    Remove-Item Env:\QT_QPA_PLATFORM
} else { Step "2/9 Tests skipped (-SkipTests)" }

# ---------------------------------------------------------------- 3. executable
Step "3/9 PyInstaller (onedir)"
Invoke-Checked $Python @("-m", "PyInstaller", "build\secmask.spec", "--noconfirm", "--clean", "--distpath", "dist", "--workpath", "build\work")

# ---------------------------------------------------------------- 4. documents and licenses
Step "4/9 Documents and license files"
Copy-Item -Recurse -Force docs (Join-Path $App "docs")
Invoke-Checked $Python @("tools\make_manual_html.py", (Join-Path $App "docs"))
foreach ($f in "README.md", "LICENSE", "LICENSES.md", "THIRD_PARTY_NOTICES.md", "PRIVACY.md", "SECURITY.md", "CHANGELOG.md") {
    Copy-Item -Force $f $App
}
Invoke-Checked $Python @("tools\collect_licenses.py", $App)

# ---------------------------------------------------------------- 5. smoke test
Step "5/9 Smoke test (CLI, offline, temporary settings folder)"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("secmask-smoke-" + [guid]::NewGuid().ToString("N"))
$env:SECMASK_CONFIG_DIR = Join-Path $tmp "cfg"
Invoke-Checked $Python @("samples\generate_samples.py", (Join-Path $tmp "samples"))
Invoke-Checked (Join-Path $App "secmask-cli.exe") @("profiles")
& (Join-Path $App "secmask-cli.exe") mask (Join-Path $tmp "samples") --out (Join-Path $tmp "out") --no-ocr
$n = (Get-ChildItem (Join-Path $tmp "out") -File -ErrorAction SilentlyContinue).Count
if ($n -lt 5) { Fail "smoke test: only $n output files" }
Write-Host "smoke test: $n files written"
Remove-Item Env:\SECMASK_CONFIG_DIR
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- 6. code signing (optional)
function Find-SignTool {
    if ($env:SIGNTOOL -and (Test-Path $env:SIGNTOOL)) { return $env:SIGNTOOL }
    $c = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
         Sort-Object FullName -Descending | Select-Object -First 1
    if ($c) { return $c.FullName }
    return $null
}
$Signing = [bool]($env:SIGN_PFX_PATH -or $env:SIGN_CERT_THUMBPRINT)
function Sign-Files([string[]]$Files) {
    if (-not $Signing) { return }
    $st = Find-SignTool
    if (-not $st) { Fail "signing requested but signtool.exe was not found (set SIGNTOOL)" }
    $ts = $env:SIGN_TIMESTAMP_URL; if (-not $ts) { $ts = "http://timestamp.digicert.com" }
    $a = @("sign", "/fd", "sha256", "/tr", $ts, "/td", "sha256", "/d", "SecMask")
    if ($env:SIGN_PFX_PATH) { $a += @("/f", $env:SIGN_PFX_PATH); if ($env:SIGN_PFX_PASSWORD) { $a += @("/p", $env:SIGN_PFX_PASSWORD) } }
    else { $a += @("/sha1", $env:SIGN_CERT_THUMBPRINT) }
    & $st @($a + $Files) | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "signtool failed" }
}
Step ("6/9 Code signing: " + $(if ($Signing) { "enabled" } else { "skipped (no certificate configured - the files will be UNSIGNED)" }))
Sign-Files @((Join-Path $App "SecMask.exe"), (Join-Path $App "secmask-cli.exe"))

# ---------------------------------------------------------------- 7. installer
Step "7/9 Installer (Inno Setup 6)"
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { Fail "Inno Setup 6 (ISCC.exe) not found. Install it from https://jrsoftware.org/isdl.php" }
Invoke-Checked $iscc @("/Q", "/DAppVersion=$Ver", "/O$Out", "installer\secmask.iss")
$Setup = Join-Path $Out "SecMask-Setup-$Ver.exe"
Sign-Files @($Setup)

# ---------------------------------------------------------------- 8. portable zip
Step "8/9 Portable ZIP"
$stage = Join-Path $Dist "portable"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
$pdir = Join-Path $stage "SecMask-$Ver-portable"
New-Item -ItemType Directory -Force $pdir | Out-Null
Copy-Item -Recurse -Force (Join-Path $App "*") $pdir
Copy-Item -Force "installer\portable.txt" (Join-Path $pdir "portable.txt")
$Zip = Join-Path $Out "SecMask-$Ver-portable.zip"
Compress-Archive -Path $pdir -DestinationPath $Zip -CompressionLevel Optimal

# ---------------------------------------------------------------- 9. checksums and verification
Step "9/9 Checksums and verification"
$sums = Join-Path $Out "SHA256SUMS.txt"
$lines = Get-ChildItem $Out -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object Name | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name
}
[IO.File]::WriteAllLines($sums, [string[]]$lines, (New-Object Text.UTF8Encoding($false)))
foreach ($l in Get-Content $sums) {
    $h, $name = $l -split "  ", 2
    if ((Get-FileHash (Join-Path $Out $name) -Algorithm SHA256).Hash.ToLower() -ne $h) { Fail "checksum mismatch: $name" }
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$z = [IO.Compression.ZipFile]::OpenRead($Zip)
$names = $z.Entries | ForEach-Object { $_.FullName -replace '\\', '/' }
$z.Dispose()
foreach ($need in "SecMask.exe", "secmask-cli.exe", "portable.txt", "LICENSE", "THIRD_PARTY_NOTICES.md", "licenses/INDEX.txt", "licenses/LGPL-3.0.txt", "licenses/AGPL-3.0.txt") {
    if (-not ($names | Where-Object { $_ -eq "SecMask-$Ver-portable/$need" })) { Fail "portable zip is missing $need" }
}
if (-not (Test-Path $Setup)) { Fail "installer not found" }
foreach ($f in @((Join-Path $App "SecMask.exe"), $Setup)) {
    $s = Get-AuthenticodeSignature $f
    Write-Host ("signature  {0,-28} {1}" -f (Split-Path $f -Leaf), $s.Status)
}
Write-Host ""
Get-ChildItem $Out -File | ForEach-Object { Write-Host ("{0,-36} {1,12:N0} bytes" -f $_.Name, $_.Length) }
Get-Content $sums | Write-Host
Write-Host "Done: $Out" -ForegroundColor Green
