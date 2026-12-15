# GromaCAD installer for Windows. Installs into %LOCALAPPDATA%\GromaCAD (no admin rights needed), creates the
# Desktop and Start menu shortcuts and starts GromaCAD. After this, GromaCAD updates itself at every launch.
#
#  From a copied package folder:  double-click "Install GromaCAD.cmd" (or right-click install.ps1 > Run with PowerShell)
#  Online, one line:              iex (irm <url of this file>)
#
# Your documents are never replaced: an existing install keeps its documents, exports and settings.
param(
  [string]$Dest = (Join-Path $env:LOCALAPPDATA 'GromaCAD'),
  [string]$Repo = 'AvivShochat/GromaCAD',               # public repo: source and releases
  [string]$Token = '',
  [switch]$NoLaunch
)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
function Say($m) { Write-Host "  $m" }
Write-Host ""
Write-Host "GromaCAD setup" -ForegroundColor Cyan

$src = $null
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'engine\server.py')) -and (Test-Path (Join-Path $PSScriptRoot 'freecad\bin\python.exe'))) {
  $src = $PSScriptRoot
}
$tokDir = Join-Path $env:APPDATA 'GromaCAD'
$tokFile = Join-Path $tokDir 'update-token.txt'
# -Token: only for a private release repo (the default one is public and needs none)
if ($Token) { New-Item -ItemType Directory -Force -Path $tokDir | Out-Null; Set-Content -Path $tokFile -Value $Token -Encoding ASCII }

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
if ($src) {
  if ((Resolve-Path $src).Path.TrimEnd('\') -ne (Resolve-Path $Dest).Path.TrimEnd('\')) {
    Say "Copying GromaCAD to $Dest ..."
    # Everything except user data folders, which an existing install keeps
    robocopy $src $Dest /E /XD documents exports sim-results __pycache__ /XF engine.log update.log /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying failed (robocopy $LASTEXITCODE)" }
    foreach ($d in 'documents') {
      if (-not (Test-Path (Join-Path $Dest $d))) { New-Item -ItemType Directory -Path (Join-Path $Dest $d) | Out-Null }
    }
  }
} else {
  # Online install (iex (irm ...)) from the public releases; GROMA_ONLINE_INSTALL=0 turns it off
  if ($env:GROMA_ONLINE_INSTALL -eq '0') {
    Write-Host "  Online install isn't available yet. Download GromaCAD-<version>-windows-x64.zip, unzip it," -ForegroundColor Yellow
    Write-Host "  and double-click 'Install GromaCAD.cmd'." -ForegroundColor Yellow
    exit 1
  }
  # Online install: the updater downloads the newest release into $Dest
  Say "Downloading the newest GromaCAD ..."
  $boot = Join-Path $Dest 'scripts'
  New-Item -ItemType Directory -Force -Path $boot | Out-Null
  Set-Content -Path (Join-Path $Dest 'update.json') -Value ("{""repo"": ""$Repo""}") -Encoding ASCII
  $headers = @{ 'User-Agent' = 'GromaCAD-installer'; 'Accept' = 'application/vnd.github+json' }
  if (Test-Path $tokFile) { $headers['Authorization'] = 'Bearer ' + (Get-Content $tokFile -Raw).Trim() }
  try {
    # the newest release, pre-releases included (every GromaCAD release is experimental for now), never a
    # develop build (-dev.<n>): those are downloaded from the release page
    $rel = @(Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases?per_page=20" -Headers $headers) |
      Where-Object { -not $_.draft -and $_.tag_name -notmatch '-dev(\.?\d+)?$' } | Select-Object -First 1
    if (-not $rel) { throw "no release yet" }
  } catch {
    throw "Can't read the newest release of $Repo (no release yet, or no internet connection): $_"
  }
  $a = $rel.assets | Where-Object { $_.name -like 'GromaCAD-app*.zip' } | Select-Object -First 1
  $h = $headers.Clone(); $h['Accept'] = 'application/octet-stream'
  $zip = Join-Path $env:TEMP $a.name
  Invoke-WebRequest -Uri $a.url -Headers $h -OutFile $zip -UseBasicParsing
  $tmp = Join-Path $env:TEMP ('groma-install-' + [guid]::NewGuid().ToString('N'))
  Expand-Archive $zip $tmp -Force
  Copy-Item (Join-Path $tmp 'scripts\update.ps1') (Join-Path $boot 'update.ps1') -Force
  Remove-Item $tmp -Recurse -Force; Remove-Item $zip -Force
  Say "Downloading the geometry engine (about 100 MB) ..."
  & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $boot 'update.ps1') -Root $Dest -Force -TimeoutSec 30
  if (-not (Test-Path (Join-Path $Dest 'freecad\bin\python.exe'))) { throw "Download failed, see $Dest\update.log" }
  if (-not (Test-Path (Join-Path $Dest 'documents'))) { New-Item -ItemType Directory -Path (Join-Path $Dest 'documents') | Out-Null }
}

# Files that came from a download carry a "from the internet" mark that makes Windows block the launcher
Get-ChildItem $Dest -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue

$v = Get-Content (Join-Path $Dest 'version.json') -Raw | ConvertFrom-Json
Say "Installed GromaCAD $($v.build) in $Dest"
if (-not $NoLaunch) {
  Say "Starting GromaCAD (shortcuts are added to the Desktop and Start menu) ..."
  Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList ('"' + (Join-Path $Dest 'Groma.vbs') + '"')
}
Write-Host ""
