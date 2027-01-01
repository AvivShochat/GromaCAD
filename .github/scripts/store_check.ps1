# Installs the test packages made by .github/workflows/store-package.yml and checks them. "note" lines are findings, not failures.
param([Parameter(Mandatory)][string]$Dir)
$ErrorActionPreference = 'Stop'
$script:bad = 0
Import-Module Appx -UseWindowsPowerShell -WarningAction SilentlyContinue      # not in PowerShell 7 itself
function Check($name, $ok) { if (-not $ok) { $script:bad++ }; "{0,-5} {1}" -f $(if ($ok) { 'ok' } else { 'FAIL' }), $name | Out-Host }
function Note($text) { "note  $text" | Out-Host }
function Engine($port = 8775) {
  $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($c) { Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" }
}
function WaitEngine($port = 8775, $seconds = 120) {
  $w = [Diagnostics.Stopwatch]::StartNew()
  while ($w.Elapsed.TotalSeconds -lt $seconds) {
    try { $s = Invoke-RestMethod "http://127.0.0.1:$port/api/status" -TimeoutSec 3; $s | Add-Member took $w.Elapsed.TotalSeconds; return $s } catch { Start-Sleep -Milliseconds 300 }
  }
}
function StopStore() {
  Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*\WindowsApps\GromaCAD*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep 2
}
$hm = "$env:USERPROFILE\GromaCAD"; $alias = "$env:LOCALAPPDATA\Microsoft\WindowsApps"; $py = (Get-Command python).Source
Note ((Get-CimInstance Win32_OperatingSystem).Caption + ' ' + [Environment]::OSVersion.Version)

# a normal copy, running, with a design and a link to a project file
$normal = "$env:LOCALAPPDATA\GromaCAD"
New-Item -ItemType Directory $normal -Force | Out-Null
Copy-Item "$Dir\app\*" $normal -Recurse; Copy-Item "$Dir\rt\freecad" "$normal\freecad" -Recurse
New-Item -ItemType Directory "$normal\documents\_files" -Force | Out-Null
'{"name": "Old design", "tabs": []}' | Set-Content "$normal\documents\Old design.json"
'{}' | Set-Content "$normal\documents\_links.json"; 'x' | Set-Content "$normal\documents\_files\part.bin"
Start-Process "$normal\freecad\bin\python.exe" -ArgumentList "`"$normal\engine\server.py`"" -WindowStyle Hidden
Check 'a normal copy runs on 8765' ((WaitEngine 8765).engine -eq 'freecad')

# what AI apps and others have on the computer before
New-Item -ItemType Directory "$env:APPDATA\Claude", "$env:APPDATA\Code\User", "$env:USERPROFILE\.codex" -Force | Out-Null
'{"mcpServers": {}, "mine": 1}' | Set-Content "$env:APPDATA\Claude\claude_desktop_config.json"

Import-Certificate "$Dir\GromaCAD-0.1.0.0.msix.cer" -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
Import-Certificate "$Dir\GromaCAD-0.2.0.0.msix.cer" -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
Add-AppxPackage "$Dir\GromaCAD-0.1.0.0.msix"
$pkg = Get-AppxPackage GromaCAD.Test
Check "the package installs ($($pkg.InstallLocation))" ($pkg.Version -eq '0.1.0.0')
Check 'its command exists' ((Get-Item "$alias\gromacad.exe" -ErrorAction SilentlyContinue).Count -eq 1)

# start it. The window doesn't ask about AI apps here
New-Item -ItemType Directory "$hm\settings" -Force | Out-Null
[IO.File]::WriteAllText("$hm\settings\agents.json", '{"ask_new": false, "rules": {"edit": "allow", "new": "allow", "remove": "allow", "files": "allow"}}')
$env:GROMA_COPY_DESIGNS = '1'; $env:GROMA_ALLOW_AGENT_ACTIONS_WITHOUT_WINDOW = '1'
Start-Process "$alias\gromacad.exe"
$s = WaitEngine
Check ("it starts the FreeCAD engine on its own port ({0:n1} s)" -f $s.took) ($s.engine -eq 'freecad')
if (-not $s) { Get-Content "$hm\engine.log" -Tail 40 -ErrorAction SilentlyContinue; Get-ChildItem $hm -Recurse -ErrorAction SilentlyContinue | Select-Object -First 30; exit 1 }
Check 'the engine runs from the package' ((Engine).ExecutablePath -like '*\WindowsApps\GromaCAD.Test*')
Check 'the normal copy still answers on 8765' ((Engine 8765).ExecutablePath -like "$normal*")
Check 'designs of the normal copy came along' ((Test-Path "$hm\documents\Old design.json") -and (Test-Path "$hm\documents\_files\part.bin"))
Check 'links to project files did not' (-not (Test-Path "$hm\documents\_links.json"))
Start-Sleep 12
$w = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*--app=http://127.0.0.1:8775*' } | Select-Object -First 1
Check "the window opens ($($w.Name))" ([bool]$w)
Note "window profile: $($w.CommandLine -replace '.*(--user-data-dir=\S+).*', '$1')"
'{}' | Set-Content "$Dir\probe.groma"
$l = Invoke-RestMethod http://127.0.0.1:8775/api/project/launch -Method Post -ContentType application/json -Body (@{ path = "$Dir\probe.groma" } | ConvertTo-Json)
Check 'the window is alive (it polls the engine)' ($l.window_open)
$u = Invoke-RestMethod http://127.0.0.1:8775/api/update/check -Method Post -ContentType application/json -Body '{}'
Check "GromaCAD's own updater is off ($($u.disabled))" ($u.disabled -like '*Store*')

# the full engine exercise, over HTTP
$env:GROMA_URL = 'http://127.0.0.1:8775/'
& "$normal\freecad\bin\python.exe" .github/scripts/engine_exercise.py --no-generative *>&1 | Tee-Object "$Dir\exercise.txt" | Select-Object -Last 12
Check 'modeling, drawings, export and simulation work' ($LASTEXITCODE -eq 0)
if ($LASTEXITCODE) { Select-String -Path "$Dir\exercise.txt" -Pattern 'FAIL|Error' | Select-Object -First 20 }
Remove-Item Env:GROMA_URL
Note "in ${hm}: $((Get-ChildItem $hm).Name -join ', ')"

$f = Invoke-RestMethod http://127.0.0.1:8775/api/sim/openfoam
Note "OpenFOAM setup, seen from the package: $($f | ConvertTo-Json -Depth 5 -Compress)"

# adding GromaCAD to AI apps writes their settings files: are they where the AI app looks?
foreach ($id in 'claude', 'vscode', 'codex') {
  $r = Invoke-RestMethod "http://127.0.0.1:8775/api/agent/install?client=$id" -Method Post -ContentType application/json -Body "{}" -ErrorAction Continue
  $c = $r.clients | Where-Object id -eq $id
  Note "$id says added=$($c.added) error=$($c.error) files=$($c.files -join ';')"
}
$cl = Get-Content "$env:APPDATA\Claude\claude_desktop_config.json" -Raw
Note "claude_desktop_config.json as other programs see it: $($cl -replace '\s+', ' ')"
Check 'Claude: an existing settings file really gets GromaCAD' ($cl -match 'WindowsApps.+gromacad\.exe')
Check 'Claude: what was in it stays' ($cl -match '"mine"')
Check 'VS Code: a new settings file is where VS Code looks' (Test-Path "$env:APPDATA\Code\User\mcp.json")
Check 'Codex: config.toml has it' ((Get-Content "$env:USERPROFILE\.codex\config.toml" -Raw -ErrorAction SilentlyContinue) -match 'WindowsApps.+gromacad\.exe')
$red = Get-ChildItem "$env:LOCALAPPDATA\Packages\$($pkg.PackageFamilyName)\LocalCache" -Recurse -File -Depth 5 -ErrorAction SilentlyContinue | Where-Object FullName -notmatch 'window'
Note "redirected files: $(($red.FullName | Select-Object -First 15) -join ' | ')"

# AI apps start the bridge: with the engine running, then with nothing running
Set-Content "$Dir\agent.js" @'
const { spawn } = require('child_process');
const [cmd, ...args] = process.argv.slice(2);
const p = spawn(cmd, args, { stdio: ['pipe', 'pipe', 'pipe'] });
let out = '', err = '';
const say = (o) => p.stdin.write(JSON.stringify(Object.assign({ jsonrpc: '2.0' }, o)) + '\n');
const end = (code, text) => { console.log(text + (code ? '\n' + err.slice(-800) : '')); p.stdin.end(); p.once('exit', () => process.exit(code)); setTimeout(() => { console.log('the bridge did not stop'); process.exit(2); }, 8000); };
p.on('error', (e) => { console.log('cannot start: ' + e.message); process.exit(1); });
p.stderr.on('data', (d) => err += d);
p.stdout.on('data', (d) => {
  out += d;
  for (let i; (i = out.indexOf('\n')) >= 0; out = out.slice(i + 1)) {
    const m = JSON.parse(out.slice(0, i));
    if (m.id === 1) { say({ method: 'notifications/initialized' }); say({ id: 3, method: 'tools/call', params: { name: 'create_document', arguments: { name: 'From an AI app ' + process.pid } } }); }
    if (m.id === 3) { console.log('call: ' + JSON.stringify(m.result || m.error).slice(0, 200)); say({ id: 2, method: 'tools/list' }); }
    if (m.id === 2) end(m.result && m.result.tools.length > 20 ? 0 : 1, 'tools: ' + (m.result ? m.result.tools.length : JSON.stringify(m.error)));
  }
});
p.on('exit', (c) => { if (!p.stdin.writableEnded) { console.log('ended with ' + c + ' ' + err); process.exit(1); } });
say({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'store-check', version: '1' } } });
setTimeout(() => end(1, 'no answer in 120 s'), 120000);
'@
node "$Dir\agent.js" "$alias\gromacad.exe" mcp
Check 'an AI app reaches the running engine through the command' ($LASTEXITCODE -eq 0)
Note "apps it knows: $((Get-Content "$hm\settings\agents.json" -Raw) -replace '\s+', ' ')"
StopStore
Check 'the engine is stopped' (-not (Engine))
node "$Dir\agent.js" "$alias\gromacad.exe" mcp
Check 'an AI app starts the engine when nothing runs' ($LASTEXITCODE -eq 0)
Start-Sleep 2
Check 'the engine stays when the AI app closes the bridge' ([bool](Engine))
node "$Dir\agent.js" "$($pkg.InstallLocation)\freecad\bin\python.exe" "$($pkg.InstallLocation)\mcp\groma_mcp.py"
Note "the normal setup (Python inside the package folder) from an AI app: exit $LASTEXITCODE"

# double-click on a project file, and the Start menu
StopStore
Start-Process "shell:AppsFolder\$($pkg.PackageFamilyName)!GromaCAD"
Check 'the Start menu entry starts it' ((WaitEngine).engine -eq 'freecad')
StopStore
# the normal copy made itself the program for .groma files and keeps them while it is there; here, as on a computer without it
Remove-Item 'HKCU:\Software\Classes\.groma', 'HKCU:\Software\Classes\GromaCAD.Project' -Recurse -Force -ErrorAction SilentlyContinue
Start-Process "$Dir\probe.groma"
Check 'double-clicking a .groma file starts it' ((WaitEngine).engine -eq 'freecad')
$k = Get-ChildItem 'HKCU:\Software\Classes' -ErrorAction SilentlyContinue | Where-Object { (Get-ItemProperty "$($_.PSPath)\Application" -ErrorAction SilentlyContinue).ApplicationName -like '*GromaCAD*' -or $_.PSChildName -eq '.groma' }
Note ".groma registration: $($k.PSChildName -join ', ')"

# a new version over the running one
'mine' | Set-Content "$hm\documents\Made in the Store copy.json"
Add-AppxPackage "$Dir\GromaCAD-0.2.0.0.msix" -ForceApplicationShutdown
Check 'an update installs while it runs' ((Get-AppxPackage GromaCAD.Test).Version -eq '0.2.0.0')
Start-Sleep 2
Note "engine after the update: $((Engine).ExecutablePath)"
StopStore
node "$Dir\agent.js" "$alias\gromacad.exe" mcp
Check 'the same AI setup works after an update' ($LASTEXITCODE -eq 0)
Check 'it is the new version' ((Engine).ExecutablePath -like '*0.2.0.0*')

StopStore
Get-AppxPackage GromaCAD.Test | Remove-AppxPackage
Check 'uninstall removes the program' (-not (Get-AppxPackage GromaCAD.Test))
Check 'and keeps the designs' ((Test-Path "$hm\documents\Old design.json") -and (Test-Path "$hm\documents\Made in the Store copy.json"))
"$script:bad failed"
exit $script:bad
