$ErrorActionPreference = "SilentlyContinue"
Write-Host "`nCHARUSAT AI EDITOR - Adobe Detection" -ForegroundColor Cyan

$roots = @(
  "C:\Program Files\Adobe",
  "C:\Program Files (x86)\Adobe"
)

$apps = @(
  @{ Name = "Premiere Pro"; Pattern = "Adobe Premiere Pro*"; Exe = "Adobe Premiere Pro.exe" },
  @{ Name = "After Effects"; Pattern = "Adobe After Effects*"; Exe = "AfterFX.exe" }
)

foreach ($app in $apps) {
  Write-Host "`n$($app.Name):" -ForegroundColor Yellow
  $found = @()
  foreach ($root in $roots) {
    if (Test-Path $root) {
      $dirs = Get-ChildItem -Path $root -Directory | Where-Object { $_.Name -like $app.Pattern }
      foreach ($dir in $dirs) {
        $exe = Get-ChildItem -Path $dir.FullName -Filter $app.Exe -Recurse -File | Select-Object -First 1
        if ($exe) { $found += $exe.FullName }
      }
    }
  }
  if ($found.Count -gt 0) {
    $found | ForEach-Object { Write-Host "FOUND: $_" -ForegroundColor Green }
  } else {
    Write-Host "Not found in standard Adobe folders. It may be installed in a custom location." -ForegroundColor Red
  }
}

Write-Host "`nCopy the FOUND lines and send them back to ChatGPT." -ForegroundColor Cyan
