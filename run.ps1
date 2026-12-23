$ErrorActionPreference = "Stop"
if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
  throw "Environment not found. Run .\setup.ps1 first."
}
$ffmpegBin = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
if (-not $ffmpegBin) {
  $wingetPackages = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
  if (Test-Path $wingetPackages) {
    $installedBin = Get-ChildItem $wingetPackages -Directory -ErrorAction SilentlyContinue |
      ForEach-Object { Join-Path $_.FullName "bin" } |
      Where-Object {
        try { [System.IO.File]::Exists((Join-Path $_ "ffmpeg.exe")) } catch { $false }
      } |
      Select-Object -First 1
    if ($installedBin) { $env:Path = "$installedBin;$env:Path" }
  }
}
& .\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8787 --reload
