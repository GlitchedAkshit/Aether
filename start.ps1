<#
.SYNOPSIS
    Starts AETHER: the Python sidecar and the desktop HUD.
.DESCRIPTION
    The first run installs dependencies and compiles the app, which takes a few
    minutes. It also downloads a speech model (141 MB) for push-to-talk. Later runs
    start straight away, and rebuild only if the code changed.
    Closing the HUD, this window, or pressing Ctrl+C stops everything, webcam included.
.PARAMETER Simulate
    Use a scripted hand instead of the webcam.
.PARAMETER Demo
    Show an invented network and invented devices instead of yours.
.PARAMETER Dev
    Run with hot reload instead of the compiled app.
.PARAMETER Camera
    Webcam index. Try 1 if 0 opens the wrong camera.
#>
[CmdletBinding()]
param(
    [switch]$Simulate,
    [switch]$Demo,
    [switch]$Dev,
    [int]$Camera = 0
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$sidecarDir = Join-Path $root 'sidecar'
$python = Join-Path $sidecarDir '.venv\Scripts\python.exe'
$exe = Join-Path $root 'src-tauri\target\release\aether.exe'
$logDir = Join-Path $root 'logs'
$port = 8765

function Write-Step([string]$Text) { Write-Host "  $Text" -ForegroundColor DarkGray }
function Stop-WithMessage([string]$Text) { Write-Host "`n  $Text`n" -ForegroundColor Yellow; exit 1 }

# Runs a console tool and stops on failure. Tools print progress to stderr, which
# Windows PowerShell would treat as an error under 'Stop'.
function Invoke-Tool([string]$What, [scriptblock]$Command) {
    $ErrorActionPreference = 'Continue'
    & $Command
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage "$What failed (exit code $LASTEXITCODE). The output above says why." }
}

function Get-Hash([string[]]$Files) {
    ($Files | ForEach-Object { (Get-FileHash -LiteralPath (Join-Path $root $_) -Algorithm SHA256).Hash }) -join '-'
}

# Runs $Action only when the files behind it have changed since it last succeeded.
function Update-Dependency([string]$Stamp, [string[]]$Files, [scriptblock]$Action) {
    $hash = Get-Hash $Files
    if ((Test-Path $Stamp) -and (Get-Content -LiteralPath $Stamp -Raw).Trim() -eq $hash) { return }
    & $Action
    Set-Content -LiteralPath $Stamp -Value $hash -Encoding ascii
}

function Test-AppStale {
    if (-not (Test-Path $exe)) { return $true }
    $built = (Get-Item $exe).LastWriteTimeUtc
    $sources = 'src', 'src-tauri\src', 'src-tauri\capabilities', 'src-tauri\icons', 'index.html', 'package-lock.json',
        'vite.config.ts', 'src-tauri\tauri.conf.json', 'src-tauri\Cargo.toml', 'src-tauri\build.rs'
    $newest = $sources | ForEach-Object { Join-Path $root $_ } | Where-Object { Test-Path $_ } |
        ForEach-Object { Get-ChildItem -LiteralPath $_ -Recurse -File } |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    return $newest.LastWriteTimeUtc -gt $built
}

# Starts the sidecar and waits until it answers. Returns nothing if it does not.
function Start-Sidecar {
    $process = Start-Process -FilePath $python -ArgumentList $sidecarArgs -WorkingDirectory $sidecarDir `
        -WindowStyle Hidden -PassThru -RedirectStandardError $log -RedirectStandardOutput (Join-Path $logDir 'sidecar.out.log')
    $script:sidecar = $process
    $deadline = (Get-Date).AddSeconds(30)
    while (-not ($health = Get-SidecarHealth)) {
        if ($process.HasExited -or (Get-Date) -gt $deadline) { return $false }
        Start-Sleep -Milliseconds 150
    }
    # The venv's python.exe only launches the real process, which reports its own id.
    $script:sidecarPid = $health.pid
    return $true
}

function Get-SidecarHealth {
    try { Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 2 } catch { $null }
}

Write-Host "`n  AETHER" -ForegroundColor White

# --- Tools -------------------------------------------------------------------
# rustup adds this folder to PATH, but terminals opened before then do not have it.
$cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
if (Test-Path $cargoBin) { $env:PATH = "$cargoBin;$env:PATH" }

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Stop-WithMessage 'Node.js is missing. Install it from https://nodejs.org and run this again.' }
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Stop-WithMessage "Rust is missing. Run this, then start AETHER again:`n  winget install Rustlang.Rustup"
}

# --- Dependencies ------------------------------------------------------------
if (-not (Test-Path $python)) {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) { Stop-WithMessage 'Python 3.11 is missing. Install it from https://python.org and run this again.' }
    Write-Step 'Creating the Python environment'
    # MediaPipe 0.10.21 has no wheels for Python 3.13 or newer.
    Invoke-Tool 'Creating the Python environment (needs Python 3.11)' { py -3.11 -m venv (Join-Path $sidecarDir '.venv') }
}
Update-Dependency (Join-Path $sidecarDir '.venv\.aether-stamp') @('sidecar\requirements.txt') {
    Write-Step 'Installing Python packages'
    Invoke-Tool 'Installing Python packages' { & $python -m pip install --disable-pip-version-check -q -r (Join-Path $sidecarDir 'requirements.txt') }
    # The very first load of MediaPipe is slow while Windows scans its libraries.
    # Doing it here keeps that wait out of the first real start.
    Write-Step 'Preparing the hand model (first time only)'
    Invoke-Tool 'Loading the hand model' { & $python -c 'import cv2, mediapipe' }
}
$speech = Join-Path $sidecarDir 'models\whisper'
if (-not (Test-Path (Join-Path $speech 'model.bin'))) {
    Write-Step 'Downloading the speech model for push-to-talk (141 MB, first time only)'
    # Not worth stopping for: everything except voice works without it.
    Push-Location $sidecarDir
    try {
        $ErrorActionPreference = 'Continue'
        & $python -m aether.voice $speech.Replace('\', '/') base.en 2>$null
        if ($LASTEXITCODE -ne 0) { Write-Host '  That did not work, so voice is off for now. The next start will try again.' -ForegroundColor Yellow }
    }
    finally { $ErrorActionPreference = 'Stop'; Pop-Location }
}
Push-Location $root
try {
    Update-Dependency (Join-Path $root 'node_modules\.aether-stamp') @('package-lock.json') {
        Write-Step 'Installing HUD packages'
        Invoke-Tool 'Installing HUD packages' { npm ci --no-audit --no-fund --loglevel=error }
    }
    if (-not $Dev -and (Test-AppStale)) {
        Write-Step 'Compiling the desktop app (a few minutes the first time)'
        Invoke-Tool 'Compiling the desktop app' { npx tauri build --no-bundle }
    }
}
finally { Pop-Location }

# --- Run ---------------------------------------------------------------------
if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    $running = Get-SidecarHealth
    if ($running -and $running.app -eq 'aether') { Stop-WithMessage 'AETHER is already running. Quit it from the tray icon first.' }
    Stop-WithMessage "Another program is using port $port, which AETHER needs."
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir 'sidecar.log'
$sidecarArgs = @('-u', '-m', 'aether', '--port', $port, '--camera', $Camera, '--parent-pid', $PID)
if ($Simulate) { $sidecarArgs += '--simulate' }
if ($Demo) { $sidecarArgs += '--demo' }

$sidecar = $null
$sidecarPid = $null
$hud = $null
try {
    Write-Step 'Starting the sidecar'
    if (-not (Start-Sidecar)) {
        Get-Content -LiteralPath $log -Tail 20 -ErrorAction SilentlyContinue | Write-Host
        Stop-WithMessage "The sidecar did not start. Full log: $log"
    }
    try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2 }
    catch { Write-Step 'Ollama is not running, so only short commands will work until you start it.' }

    Write-Step 'Starting the HUD'
    if ($Dev) {
        Push-Location $root
        try { Invoke-Tool 'The dev build' { npx tauri dev } } finally { Pop-Location }
    }
    else {
        $hud = Start-Process -FilePath $exe -ArgumentList '--parent-pid', $PID -WorkingDirectory $root -PassThru
        Write-Host "`n  Running. Move your hand to aim and pinch to grab. Hold an open palm for the menu." -ForegroundColor White
        Write-Step 'To stop: Quit in the HUD, the tray icon, or Ctrl+C here.'
        Write-Step "Sidecar log: $log`n"
        # Polling, because a blocking wait would ignore Ctrl+C.
        $restarts = 0
        while (-not $hud.HasExited) {
            Start-Sleep -Milliseconds 300
            if (-not $sidecar.HasExited -or $restarts -gt 3) { continue }
            $restarts++
            # The next start overwrites the log, so keep what explains the crash.
            $crash = Join-Path $logDir 'sidecar.crash.log'
            Copy-Item -LiteralPath $log -Destination $crash -Force -ErrorAction SilentlyContinue
            if ($restarts -gt 3) {
                Write-Host "  The sidecar keeps stopping, so tracking and controls are off. Restart AETHER to try again. Log: $crash" -ForegroundColor Yellow
            }
            else {
                Write-Host "  The sidecar stopped. Starting it again. Log: $crash" -ForegroundColor Yellow
                $null = Start-Sidecar
            }
        }
    }
}
finally {
    if ($hud -and -not $hud.HasExited) { Stop-Process -Id $hud.Id -Force -ErrorAction SilentlyContinue }
    # Stop just these two, not everything under them: apps you started from the HUD
    # should stay open.
    if ($sidecar -and -not $sidecar.HasExited) {
        foreach ($id in $sidecarPid, $sidecar.Id) { if ($id) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue } }
    }
    Write-Step 'Stopped.'
}
