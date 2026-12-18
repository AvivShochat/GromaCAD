# GromaCAD updater for Windows. Groma.vbs runs this (hidden) before it starts the engine: then it only finishes an
# update the user accepted in the window (swaps in a staged FreeCAD runtime) and never downloads one by itself.
# -Apply (or -Force, which install.ps1 uses) installs the newest release; develop builds (tags ending -dev.<n>)
# are never taken. It only touches program files: documents, exports, sim-results and settings stay as they are.
#   update.json (package root)   {"repo": "owner/name"}  GitHub releases, or {"folder": "D:\GromaCAD releases"}
#                                a folder holding release.json + the zips that make_package.py writes
#   version.json (package root)  {"build": "...", "runtime": "..."}  what is installed now
#   %APPDATA%\GromaCAD\update-token.txt  optional read-only GitHub token (needed for a private repo)
# A development checkout (has .git) is never updated. Any failure leaves the installed version running.
param([string]$Root = (Split-Path -Parent $PSScriptRoot), [switch]$Force, [switch]$Apply, [int]$TimeoutSec = 8)
$ErrorActionPreference = 'Stop'
$log = Join-Path $Root 'update.log'
function Log($m) { try { Add-Content -Path $log -Value ("{0:u} {1}" -f (Get-Date), $m) -Encoding UTF8 } catch {} }

if (Test-Path (Join-Path $Root '.git')) { exit 0 }
# A FreeCAD runtime that engine\updater.py downloaded while the engine was running from the old one: swap it in
# now, before anything runs from it. If that fails the old runtime stays and the next start tries again.
$staged = Join-Path $Root 'freecad.new'
if (Test-Path (Join-Path $staged '.complete')) {
  try {
    $rtNow = Join-Path $Root 'freecad'; $old = Join-Path $Root 'freecad.old'
    if (Test-Path $old) { Remove-Item $old -Recurse -Force }
    if (Test-Path $rtNow) { Rename-Item $rtNow 'freecad.old' }
    try { Rename-Item $staged 'freecad' } catch { if (Test-Path $old) { Rename-Item $old 'freecad' }; throw }
    Remove-Item (Join-Path $rtNow '.complete') -Force
    Remove-Item $old -Recurse -Force -ErrorAction SilentlyContinue
    Log 'FreeCAD runtime replaced'
  } catch { Log "runtime swap failed: $($_.Exception.Message)" }
}
# Never update without asking: a plain launch stops here
if (-not $Apply -and -not $Force) { exit 0 }
$cfgFile = Join-Path $Root 'update.json'
if (-not (Test-Path $cfgFile)) { exit 0 }
# the switch is UPDATES_ENABLED in engine\updater.py: off means no network at all
$upd = Join-Path $Root 'engine\updater.py'
if ($env:GROMA_UPDATES -ne '1' -and -not ((Test-Path $upd) -and (Select-String -Path $upd -Pattern '^UPDATES_ENABLED = True' -Quiet))) { exit 0 }
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $cfg = Get-Content $cfgFile -Raw | ConvertFrom-Json
  $cur = $null
  if (Test-Path (Join-Path $Root 'version.json')) { $cur = Get-Content (Join-Path $Root 'version.json') -Raw | ConvertFrom-Json }
  $headers = @{ 'User-Agent' = 'GromaCAD-updater'; 'Accept' = 'application/vnd.github+json' }
  $tokFile = Join-Path $env:APPDATA 'GromaCAD\update-token.txt'
  if (Test-Path $tokFile) { $t = (Get-Content $tokFile -Raw).Trim(); if ($t) { $headers['Authorization'] = "Bearer $t" } }
  if ($cfg.folder) {
    $folder = [Environment]::ExpandEnvironmentVariables($cfg.folder)
    $rj = Get-Content (Join-Path $folder 'release.json') -Raw | ConvertFrom-Json
    $rel = [pscustomobject]@{ tag_name = $rj.build; assets = @(
      foreach ($n in @($rj.app_zip, $rj.runtime_zip)) { if ($n) { [pscustomobject]@{ name = $n; url = (Join-Path $folder $n) } } }) }
  } else {
    # PRERELEASES in engine\updater.py: take the newest release, pre-releases (experimental) included
    if (Select-String -Path (Join-Path $Root 'engine\updater.py') -Pattern '^PRERELEASES = True' -Quiet) {
      $rel = @(Invoke-RestMethod -Uri "https://api.github.com/repos/$($cfg.repo)/releases?per_page=20" -Headers $headers -TimeoutSec $TimeoutSec) |
        Where-Object { -not $_.draft -and $_.tag_name -notmatch '-dev(\.?\d+)?$' } | Select-Object -First 1
      if (-not $rel) { exit 0 }
    } else {
      $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$($cfg.repo)/releases/latest" -Headers $headers -TimeoutSec $TimeoutSec
    }
  }
  $build = $rel.tag_name
  if (-not $Force -and $cur -and $cur.build -eq $build) { exit 0 }
  Log "updating $($cur.build) -> $build"

  $tmp = Join-Path $env:TEMP ("groma-update-" + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $tmp | Out-Null
  function Get-Asset {
    param($prefix, $exact)
    $a = $rel.assets | Where-Object { if ($exact) { $_.name -eq $exact } else { $_.name -like "$prefix*.zip" } } | Select-Object -First 1
    if (-not $a -and $exact -and -not $cfg.folder) {
      # The runtime is uploaded only when it changes, so it may sit on an older release
      $all = Invoke-RestMethod -Uri "https://api.github.com/repos/$($cfg.repo)/releases?per_page=100" -Headers $headers -TimeoutSec 30
      $a = $all.assets | Where-Object { $_.name -eq $exact } | Select-Object -First 1
    }
    if (-not $a) { return $null }
    $zip = Join-Path $tmp $a.name
    if ($cfg.folder) { Copy-Item $a.url $zip }
    else {
      $h = $headers.Clone(); $h['Accept'] = 'application/octet-stream'
      Invoke-WebRequest -Uri $a.url -Headers $h -OutFile $zip -UseBasicParsing -TimeoutSec 900
    }
    $dir = Join-Path $tmp $prefix
    Expand-Archive -Path $zip -DestinationPath $dir -Force
    Get-ChildItem $dir -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
    return $dir
  }
  $app = Get-Asset 'GromaCAD-app'
  if (-not $app) { throw "release $build has no GromaCAD-app zip" }
  $newVer = Get-Content (Join-Path $app 'version.json') -Raw | ConvertFrom-Json
  if (-not $cur -or $cur.runtime -ne $newVer.runtime -or -not (Test-Path (Join-Path $Root 'freecad\bin\python.exe'))) {
    $rt = Get-Asset 'GromaCAD-runtime' ("GromaCAD-runtime-$($newVer.runtime).zip")
    if (-not $rt) { throw "release $build needs runtime $($newVer.runtime) but has no runtime zip" }
    robocopy (Join-Path $rt 'freecad') (Join-Path $Root 'freecad') /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copying the FreeCAD runtime failed ($LASTEXITCODE)" }
  }
  # Program folders are mirrored (removed files go away); top-level files are copied over.
  foreach ($d in 'engine', 'ui', 'plugins', 'mcp', 'scripts', 'docs', 'licenses') {
    if (Test-Path (Join-Path $app $d)) {
      robocopy (Join-Path $app $d) (Join-Path $Root $d) /MIR /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
      if ($LASTEXITCODE -ge 8) { throw "copying $d failed ($LASTEXITCODE)" }
    }
  }
  # update.json stays: it is where this install gets updates from
  Get-ChildItem $app -File | Where-Object { $_.Name -notin 'version.json', 'update.json' } | Copy-Item -Destination $Root -Force
  Copy-Item (Join-Path $app 'version.json') (Join-Path $Root 'version.json') -Force   # last: marks the update done
  Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
  Log "updated to $build"
} catch {
  Log "update skipped: $($_.Exception.Message)"
  exit 0
}
