# Builds the Microsoft Store package (MSIX) from an unpacked app zip and the trimmed FreeCAD runtime.
#   make_msix.ps1 -App <folder> -Runtime <freecad folder> -Out <file.msix> -Version 0.36.0.0 [-Name ... -Publisher ...]
# The Store signs the package it gets; -TestCert signs it with a certificate made on the spot, to try it on a computer.
param(
  [Parameter(Mandatory)][string]$App, [Parameter(Mandatory)][string]$Runtime, [Parameter(Mandatory)][string]$Out,
  [Parameter(Mandatory)][string]$Version,                 # four numbers, the last one 0 (the Store's rule)
  [string]$Name = 'GromaCAD.Test', [string]$Publisher = 'CN=GromaCAD Test', [string]$Title = 'GromaCAD',
  [string]$PublisherTitle = 'Aviv Shochat', [switch]$TestCert)
$ErrorActionPreference = 'Stop'
$dir = "$Out.files"
Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory "$dir\store" -Force | Out-Null
foreach ($d in 'engine', 'ui', 'plugins', 'mcp', 'docs', 'licenses') { Copy-Item "$App\$d" "$dir\$d" -Recurse }
foreach ($f in 'CHANGELOG.md', 'LICENSE', 'LICENSE-TERMS.md', 'SOURCES.md', 'THIRD_PARTY_NOTICES.md', 'version.json') {
  if (Test-Path "$App\$f") { Copy-Item "$App\$f" $dir }
}
Remove-Item "$dir\engine\bundled-plugins.zip" -ErrorAction SilentlyContinue     # only old updaters need it
Copy-Item $Runtime "$dir\freecad" -Recurse
'{"channel": "microsoft-store"}' | Set-Content "$dir\store.json" -Encoding ascii
# the package can't be written later, so Python's compiled files go in now (it starts faster)
& "$dir\freecad\bin\python.exe" -m compileall -q --invalidation-mode unchecked-hash "$dir\engine" "$dir\plugins" "$dir\mcp"

$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$src = "$PSScriptRoot\Start.cs"; $man = "$PSScriptRoot\Start.manifest"
& $csc /nologo /optimize /platform:x64 /target:winexe /define:APP "/win32manifest:$man" "/win32icon:$dir\ui\groma.ico" "/out:$dir\GromaCAD.exe" $src
if ($LASTEXITCODE) { throw 'GromaCAD.exe did not compile' }
& $csc /nologo /optimize /platform:x64 /target:exe "/win32manifest:$man" "/win32icon:$dir\ui\groma.ico" "/out:$dir\gromacad-agent.exe" $src
if ($LASTEXITCODE) { throw 'gromacad-agent.exe did not compile' }

Add-Type -AssemblyName System.Drawing
$logo = [Drawing.Image]::FromFile("$dir\ui\groma.png")
foreach ($size in 44, 50, 150) {
  $b = New-Object Drawing.Bitmap $size, $size
  $g = [Drawing.Graphics]::FromImage($b); $g.InterpolationMode = 'HighQualityBicubic'
  $pad = if ($size -eq 150) { 30 } else { 2 }
  $g.DrawImage($logo, $pad, $pad, $size - 2 * $pad, $size - 2 * $pad)
  $b.Save("$dir\store\logo$size.png"); $g.Dispose(); $b.Dispose()
}
$logo.Dispose()

$x = Get-Content "$PSScriptRoot\AppxManifest.xml" -Raw -Encoding utf8
$vals = @{ NAME = $Name; PUBLISHER = $Publisher; VERSION = $Version; TITLE = $Title; PUBLISHER_TITLE = $PublisherTitle }
foreach ($k in $vals.Keys) { $x = $x.Replace("@$k@", [Security.SecurityElement]::Escape($vals[$k])) }
[IO.File]::WriteAllText("$dir\AppxManifest.xml", $x)

$sdk = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\makeappx.exe" | Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1
if (-not $sdk) { throw 'The Windows SDK (makeappx.exe) is not installed' }
& $sdk.FullName pack /o /h SHA256 /d $dir /p $Out | Select-Object -Last 3
if ($LASTEXITCODE) { & $sdk.FullName pack /o /h SHA256 /d $dir /p $Out | Select-String -Pattern 'error' ; throw 'makeappx failed' }
if ($TestCert) {
  $c = New-SelfSignedCertificate -Type Custom -Subject $Publisher -KeyUsage DigitalSignature -CertStoreLocation Cert:\CurrentUser\My `
    -TextExtension '2.5.29.37={text}1.3.6.1.5.5.7.3.3', '2.5.29.19={text}'
  Export-Certificate -Cert $c -FilePath "$Out.cer" | Out-Null
  & (Join-Path $sdk.DirectoryName 'signtool.exe') sign /q /fd SHA256 /sha1 $c.Thumbprint $Out
  if ($LASTEXITCODE) { throw 'signing failed' }
}
Remove-Item $dir -Recurse -Force
Get-Item $Out | ForEach-Object { "{0}  {1:n0} MB" -f $_.Name, ($_.Length / 1MB) }
