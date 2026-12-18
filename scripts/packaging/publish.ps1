# Publish the working copy as a GromaCAD release, if it changed since the last one.
# Run by hand or by the "GromaCAD publish" scheduled task (see -Install). Installed copies pick the release up
# the next time they start.
#
#   publish.ps1                    build + publish if the program files changed
#   publish.ps1 -Force             publish even if nothing changed
#   publish.ps1 -Install [-Hours 1]  add a scheduled task that runs this every hour (no admin needed)
#
# Settings: %APPDATA%\GromaCAD\publish.json  {"repo": "owner/name"}  or  {"folder": "D:\\GromaCAD releases"}
# GitHub needs a token with Contents read/write on that repo in %APPDATA%\GromaCAD\publish-token.txt.
param([switch]$Force, [switch]$Install, [int]$Hours = 1)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$cfgDir = Join-Path $env:APPDATA 'GromaCAD'
$work = Join-Path $env:LOCALAPPDATA 'GromaCAD-build'
$log = Join-Path $work 'publish.log'
New-Item -ItemType Directory -Force -Path $work, $cfgDir | Out-Null
function Log($m) { Add-Content -Path $log -Value ("{0:u} {1}" -f (Get-Date), $m) -Encoding UTF8; Write-Host $m }

if ($Install) {
  $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`"")
  $trg = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours $Hours)
  $set = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
  Register-ScheduledTask -TaskName 'GromaCAD publish' -Action $act -Trigger $trg -Settings $set -Description 'Publishes new GromaCAD versions for other PCs' -Force | Out-Null
  Write-Host "Scheduled task 'GromaCAD publish' runs every $Hours hour(s)."
  exit 0
}

$cfgFile = Join-Path $cfgDir 'publish.json'
if (-not (Test-Path $cfgFile)) { throw "No $cfgFile ({""repo"": ""owner/name""} or {""folder"": ""...""})" }
$cfg = Get-Content $cfgFile -Raw | ConvertFrom-Json
$py = Join-Path ${env:ProgramFiles} 'FreeCAD 1.1\bin\python.exe'
if ($env:FREECAD_DIR) { $py = Join-Path $env:FREECAD_DIR 'bin\python.exe' }

try {
  # 1. Trimmed FreeCAD: rebuilt only when its recipe changes
  $recipe = (Get-FileHash (Join-Path $PSScriptRoot 'runtime-files.txt')).Hash + (Get-FileHash (Join-Path $PSScriptRoot 'build_runtime.py')).Hash
  $rtDir = Join-Path $work 'freecad'; $rtStamp = Join-Path $work 'runtime.recipe'
  if (-not (Test-Path (Join-Path $rtDir 'bin\python.exe')) -or -not (Test-Path $rtStamp) -or (Get-Content $rtStamp -Raw).Trim() -ne $recipe) {
    Log "building the FreeCAD runtime"
    & $py (Join-Path $PSScriptRoot 'build_runtime.py') $rtDir
    if ($LASTEXITCODE) { throw "build_runtime failed" }
    Set-Content $rtStamp $recipe
  }
  # 2. Package; skip when the program files are the same as last time
  $out = Join-Path $work 'dist'
  if (Test-Path $out) { Remove-Item $out -Recurse -Force }
  $args2 = @((Join-Path $PSScriptRoot 'make_package.py'), $out, '--runtime', $rtDir)
  if ($cfg.repo) { $args2 += @('--repo', $cfg.repo) }
  & $py @args2 | Out-Null
  if ($LASTEXITCODE) { throw "make_package failed" }
  $rel = Get-Content (Join-Path $out 'release.json') -Raw | ConvertFrom-Json
  $last = Join-Path $work 'last-published.json'
  if (-not $Force -and (Test-Path $last)) {
    $prev = Get-Content $last -Raw | ConvertFrom-Json
    if ($prev.content -eq $rel.content -and $prev.runtime -eq $rel.runtime) { exit 0 }
  }
  Log "publishing $($rel.build) (content $($rel.content))"

  if ($cfg.folder) {
    $dst = [Environment]::ExpandEnvironmentVariables($cfg.folder)
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    foreach ($n in @($rel.app_zip, $rel.runtime_zip, $rel.full_zip, 'install.ps1')) { Copy-Item (Join-Path $out $n) $dst -Force }
    # the signed plugin index and plugin zips (scripts/packaging/make_plugin_index.py), when the build made them
    $pdir = Join-Path $out 'plugins'
    if (Test-Path (Join-Path $pdir 'plugins.json')) { Copy-Item (Join-Path $pdir '*') $dst -Force }
    Copy-Item (Join-Path $out 'release.json') $dst -Force          # last, so readers never see a half release
    Get-ChildItem $dst -Filter 'GromaCAD-*.zip' | Where-Object { $_.Name -notin @($rel.app_zip, $rel.runtime_zip, $rel.full_zip) } | Remove-Item -Force
  } else {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $tok = (Get-Content (Join-Path $cfgDir 'publish-token.txt') -Raw).Trim()
    $h = @{ Authorization = "Bearer $tok"; 'User-Agent' = 'GromaCAD-publish'; Accept = 'application/vnd.github+json' }
    $api = "https://api.github.com/repos/$($cfg.repo)"
    # A new repo has no commit to hang a release tag on: give it a README first
    try { Invoke-RestMethod -Uri "$api/commits?per_page=1" -Headers $h | Out-Null } catch {
      $readme = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("# GromaCAD releases`n`nBuilds of GromaCAD for Windows. Installed copies update themselves from here.`n"))
      Invoke-RestMethod -Method Put -Uri "$api/contents/README.md" -Headers $h -Body (@{ message = 'Releases'; content = $readme } | ConvertTo-Json) -ContentType 'application/json' | Out-Null
    }
    # Every release is a pre-release (experimental) for now; installed copies still take it (PRERELEASES in engine\updater.py)
    $body = @{ tag_name = $rel.build; name = "GromaCAD $($rel.build) (experimental)"; prerelease = $true; body = "Experimental pre-release, automatic build from $($rel.build).`n`nInstall: download the -windows zip, unzip it, double-click Install GromaCAD.cmd."; make_latest = 'true' } | ConvertTo-Json
    $r = Invoke-RestMethod -Method Post -Uri "$api/releases" -Headers $h -Body $body -ContentType 'application/json'
    $up = $r.upload_url -replace '\{.*\}', ''
    # The 120 MB runtime is uploaded only when it changed; the updater finds it in an older release otherwise
    $names = @($rel.app_zip, 'install.ps1')
    $prevRt = if (Test-Path $last) { (Get-Content $last -Raw | ConvertFrom-Json).runtime } else { $null }
    if ($Force -or $prevRt -ne $rel.runtime) { $names += $rel.runtime_zip }
    $pdir = Join-Path $out 'plugins'
    if (Test-Path (Join-Path $pdir 'plugins.json')) {
      $names += (Get-ChildItem $pdir -File | ForEach-Object { 'plugins\' + $_.Name })
    }
    foreach ($n in $names) {
      $f = Join-Path $out $n
      $n = Split-Path $n -Leaf
      Invoke-RestMethod -Method Post -Uri ("$up" + "?name=" + [uri]::EscapeDataString($n)) -Headers $h -InFile $f -ContentType 'application/octet-stream' -TimeoutSec 3600 | Out-Null
    }
    # Keep the release list short: delete releases older than the newest 5 (and their tags), but never the
    # newest release that carries the current runtime
    $all = Invoke-RestMethod -Uri "$api/releases?per_page=100" -Headers $h | Sort-Object created_at -Descending
    $keepRt = $all | Where-Object { $_.assets.name -contains $rel.runtime_zip } | Select-Object -First 1
    $all | Select-Object -Skip 5 | Where-Object { -not $keepRt -or $_.id -ne $keepRt.id } | ForEach-Object {
      Invoke-RestMethod -Method Delete -Uri "$api/releases/$($_.id)" -Headers $h | Out-Null
      try { Invoke-RestMethod -Method Delete -Uri "$api/git/refs/tags/$($_.tag_name)" -Headers $h | Out-Null } catch {}
    }
  }
  Copy-Item (Join-Path $out 'release.json') $last -Force
  Log "published $($rel.build)"
} catch {
  Log "publish failed: $($_.Exception.Message)"
  exit 1
}
