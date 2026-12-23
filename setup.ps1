$ErrorActionPreference = "Stop"
Write-Host "CHARUSAT AI EDITOR setup" -ForegroundColor Cyan

if (Test-Path ".\.venv\Scripts\python.exe") {
  Write-Host "Using the existing project virtual environment."
} else {
  $pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
  if ($pythonLauncher) {
    & py -3.11 --version *> $null
    if ($LASTEXITCODE -eq 0) { $pythonSelector = "-3.11" } else { $pythonSelector = "-3" }
    $pyVersion = & py $pythonSelector --version 2>&1
    if ($LASTEXITCODE -ne 0 -or $pyVersion -notmatch "Python 3\.(1[1-9]|[2-9][0-9])") {
      throw "Python 3.11 or later was not found. Install a current 64-bit Python version first."
    }
    Write-Host "Found $pyVersion"
    & py $pythonSelector -m venv .venv
  } else {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCommand) { throw "Python was not found. Install Python 3.11 or later first." }
    $pyVersion = & python --version 2>&1
    if ($pyVersion -notmatch "Python 3\.(1[1-9]|[2-9][0-9])") { throw "Python 3.11 or later is required." }
    Write-Host "Found $pyVersion"
    & python -m venv .venv
  }
  if ($LASTEXITCODE -ne 0) { throw "Could not create the project virtual environment." }
}

$ffmpegCommand = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
if (-not $ffmpegCommand) {
  $wingetPackages = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
  if (Test-Path $wingetPackages) {
    $installedBin = Get-ChildItem $wingetPackages -Directory -ErrorAction SilentlyContinue |
      ForEach-Object { Join-Path $_.FullName "bin" } |
      Where-Object { Test-Path (Join-Path $_ "ffmpeg.exe") } |
      Select-Object -First 1
    if ($installedBin) { $env:Path = "$installedBin;$env:Path" }
  }
}

if (-not (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue)) {
  Write-Host "FFmpeg not found. Installing with winget..." -ForegroundColor Yellow
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
    Write-Host "If FFmpeg is still not found, close and reopen PowerShell."
  } else {
    throw "winget not found. Install FFmpeg and add its bin folder to PATH."
  }
} else {
  Write-Host "FFmpeg found."
}

& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

New-Item -ItemType Directory -Force -Path ".\workspace\incoming", ".\workspace\projects", ".\workspace\exports", ".\workspace\cache" | Out-Null
Write-Host "Setup complete. Run .\run.ps1" -ForegroundColor Green
