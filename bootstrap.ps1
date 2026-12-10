# PEtFiSh one-command install-or-upgrade bootstrap (Windows PowerShell 5.1 and PowerShell 7).
#
# Does exactly three things:
#   1. Ensure `uv` is available (user-level; no privilege escalation, never edits a profile).
#   2. Obtain `install.py` (local file when given, else downloaded with the
#      same ghfast.top / ghproxy.com mirror fallback the installer uses).
#   3. Delegate to `uv run <install.py> --global <args...>` and exit with the
#      installer's exit code.
#
# Usage:
#   .\bootstrap.ps1 [-InstallScript <path>] [--pack companion] [--upgrade] ...
#   .\bootstrap.ps1 -InstallScript .\install.py --help
#
# The install.py source can also be supplied via the PETFiSH_INSTALL_PY env var.
#
# install.py is fetched from the `master` branch on purpose (the project's
# documented entry point); install.py itself resolves packs to the latest
# GitHub release. Mirrors are only a fallback when `master` is unreachable.
#
# Recommended one-liner (arguments bind to the script's parameters):
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) -InstallScript <path> --pack companion
# Do NOT use `irm <url> | iex <args>`: the piped form does not bind <args> to the script.
# Linux/macOS equivalent (arguments become $@):
#   curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack companion

param(
    [string]$InstallScript = ""
)

# Installer flags must reach install.py verbatim. A [Parameter(ValueFromRemainingArguments)]
# binding makes this an advanced command, which intercepts short flags such as "-p"
# (ambiguous with common parameters, and silently dropped by Windows PowerShell 5.1).
# A plain param() plus the automatic argument list keeps "-p", "--pack=x" and values
# containing spaces intact for both `-File` invocation and the scriptblock one-liner.
$pfPassthrough = @($args)

$pfInstallGiven = $PSBoundParameters.ContainsKey('InstallScript')
if ($pfInstallGiven -and ([string]::IsNullOrWhiteSpace($InstallScript) -or $InstallScript.StartsWith('-'))) {
    Write-Error "ERROR: -InstallScript requires a value"
    exit 2
}

$ErrorActionPreference = "Stop"

$CanonicalInstallPy = "https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py"
$UvInstallPs1 = "https://astral.sh/uv/install.ps1"

function Get-UserHome {
    if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
        return $env:USERPROFILE
    }
    return [Environment]::GetFolderPath('UserProfile')
}

function Invoke-FileDownload {
    param([string]$Url, [string]$Dest)
    $curlArr = @(Get-Command curl -CommandType Application -ErrorAction SilentlyContinue)
    if ($curlArr.Count -gt 0 -and $null -ne $curlArr[0]) {
        & ($curlArr[0].Source) -fsSL $Url -o $Dest 2>$null
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $Dest) -and
            ((Get-Item -LiteralPath $Dest).Length -gt 0)) {
            return $true
        }
        return $false
    }
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Dest -ErrorAction Stop
    }
    catch {
        return $false
    }
    return ((Test-Path -LiteralPath $Dest) -and ((Get-Item -LiteralPath $Dest).Length -gt 0))
}

function Resolve-Uv {
    param([string]$UserHome)
    $cmdArr = @(Get-Command uv -ErrorAction SilentlyContinue)
    if ($cmdArr.Count -gt 0 -and $null -ne $cmdArr[0]) {
        return @{ Path = $cmdArr[0].Source; Origin = $cmdArr[0].Source }
    }
    $localUv = Join-Path $UserHome ".local\bin\uv.exe"
    if (Test-Path -LiteralPath $localUv) {
        $binDir = Join-Path $UserHome ".local\bin"
        $env:PATH = $binDir + [IO.Path]::PathSeparator + $env:PATH
        return @{ Path = $localUv; Origin = $localUv }
    }
    if (-not [string]::IsNullOrWhiteSpace($env:UV_INSTALL_DIR)) {
        $cand = Join-Path $env:UV_INSTALL_DIR "uv.exe"
        if (Test-Path -LiteralPath $cand) {
            $env:PATH = $env:UV_INSTALL_DIR + [IO.Path]::PathSeparator + $env:PATH
            return @{ Path = $cand; Origin = $cand }
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($env:UV_UNMANAGED_INSTALL)) {
        $cand = Join-Path $env:UV_UNMANAGED_INSTALL "uv.exe"
        if (Test-Path -LiteralPath $cand) {
            $env:PATH = $env:UV_UNMANAGED_INSTALL + [IO.Path]::PathSeparator + $env:PATH
            return @{ Path = $cand; Origin = $cand }
        }
    }
    return $null
}

function Test-InstallPy {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $raw = ""
    try { $raw = Get-Content -LiteralPath $Path -Raw -ErrorAction Stop } catch { return $false }
    if ([string]::IsNullOrWhiteSpace($raw)) { return $false }
    $firstLine = ""
    try { $firstLine = [string](Get-Content -LiteralPath $Path -TotalCount 1 -ErrorAction Stop) } catch { $firstLine = "" }
    if ($firstLine -match '^# /// script') { return $true }
    if ($raw -match 'def main\(') { return $true }
    return $false
}

$userHome = Get-UserHome

# ---------------------------------------------------------------------------
# 1. Ensure uv (PATH -> %USERPROFILE%\.local\bin -> official installer).
# ---------------------------------------------------------------------------
$uvInfo = Resolve-Uv -UserHome $userHome
if ($null -eq $uvInfo) {
    $tmpDir = [IO.Path]::GetTempPath()
    $uvInstaller = Join-Path $tmpDir ("petfish-uv-install-" + [guid]::NewGuid().ToString('N') + ".ps1")
    if (-not (Invoke-FileDownload -Url $UvInstallPs1 -Dest $uvInstaller)) {
        Write-Error "ERROR: failed to download uv installer ($UvInstallPs1)"
        exit 1
    }
    $uvText = ""
    try { $uvText = Get-Content -LiteralPath $uvInstaller -Raw -ErrorAction Stop } catch { $uvText = "" }
    if ([string]::IsNullOrWhiteSpace($uvText) -or ($uvText -notmatch 'astral-sh/uv')) {
        Remove-Item -LiteralPath $uvInstaller -Force -ErrorAction SilentlyContinue
        Write-Error "ERROR: downloaded uv installer failed validation"
        exit 1
    }
    $env:UV_NO_MODIFY_PATH = '1'
    $psExe = (Get-Process -Id $PID).Path
    if ([string]::IsNullOrEmpty($psExe)) {
        $psCmd = Get-Command pwsh -ErrorAction SilentlyContinue
        if ($psCmd) { $psExe = $psCmd.Source } else { $psExe = 'powershell.exe' }
    }
    & $psExe -NoProfile -ExecutionPolicy Bypass -File $uvInstaller
    $uvRc = $LASTEXITCODE
    Remove-Item -LiteralPath $uvInstaller -Force -ErrorAction SilentlyContinue
    if ($uvRc -ne 0) {
        Write-Error "ERROR: uv installer exited with $uvRc"
        exit 1
    }
    $uvInfo = Resolve-Uv -UserHome $userHome
    if ($null -eq $uvInfo) {
        $expected = Join-Path $userHome ".local\bin\uv.exe"
        Write-Error ("ERROR: uv not found after install. Expected at " + $expected)
        exit 1
    }
}

# ---------------------------------------------------------------------------
# 2. Obtain install.py (local, else canonical URL + mirrors; then validate).
# ---------------------------------------------------------------------------
$installPyPath = $InstallScript
if ([string]::IsNullOrWhiteSpace($installPyPath)) {
    $installPyPath = $env:PETFiSH_INSTALL_PY
}
$installPyIsTemp = $false
$installPySource = ""
$installPyMirrorHost = ""

if (-not [string]::IsNullOrWhiteSpace($installPyPath)) {
    $installPySource = "local:" + $installPyPath
}
else {
    $tmpDir = [IO.Path]::GetTempPath()
    $installPyPath = Join-Path $tmpDir ("petfish-install-" + [guid]::NewGuid().ToString('N') + ".py")
    $installPyIsTemp = $true
    $candidates = @(
        $CanonicalInstallPy,
        ("https://ghfast.top/" + $CanonicalInstallPy),
        ("https://mirror.ghproxy.com/" + $CanonicalInstallPy)
    )
    $fetched = $false
    foreach ($candidate in $candidates) {
        if (Invoke-FileDownload -Url $candidate -Dest $installPyPath) {
            $installPySource = $candidate
            if ($candidate -ne $CanonicalInstallPy) {
                $installPyMirrorHost = ([System.Uri]$candidate).Host
            }
            $fetched = $true
            break
        }
    }
    if (-not $fetched) {
        Write-Error "ERROR: failed to download install.py from the canonical URL and mirrors"
        exit 1
    }
}

if (-not (Test-InstallPy -Path $installPyPath)) {
    Write-Error "ERROR: install.py validation failed (empty, or missing '# /// script' / 'def main(')"
    if ($installPyIsTemp) {
        Remove-Item -LiteralPath $installPyPath -Force -ErrorAction SilentlyContinue
    }
    exit 1
}

# ---------------------------------------------------------------------------
# 3. Delegate: uv run <install.py> --global <args...> [--pack companion]
# ---------------------------------------------------------------------------
$hasPack = $false
$hasHelp = $false
foreach ($arg in $pfPassthrough) {
    if ($arg -eq '--pack' -or $arg -eq '-p' -or $arg -like '--pack=*' -or $arg -like '-p=*') {
        $hasPack = $true
    }
    if ($arg -eq '--help' -or $arg -eq '-h') {
        $hasHelp = $true
    }
}

$delegated = @('run', $installPyPath, '--global') + $pfPassthrough
if (-not $hasPack -and -not $hasHelp) {
    $delegated += @('--pack', 'companion')
}

if (-not [string]::IsNullOrEmpty($installPyMirrorHost)) {
    Write-Output ("WARNING: install.py was fetched through the mirror " + $installPyMirrorHost + "; its content was not verified against a signature")
}

& $uvInfo.Path @delegated
$rc = $LASTEXITCODE

Write-Output ("uv: " + $uvInfo.Origin)
Write-Output ("install.py: " + $installPySource)
Write-Output ("exit code: " + $rc)

if ($installPyIsTemp) {
    Remove-Item -LiteralPath $installPyPath -Force -ErrorAction SilentlyContinue
}

exit $rc
