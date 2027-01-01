# Bring the GromaCAD window of one browser process to the front (Groma.vbs). Exit code 0: it has one, 1: it has none
# (a browser can keep running without a window). A minimized or covered window hardly runs, so it would not notice for
# up to a minute that the engine is back.
param([int]$Id)
Add-Type -Namespace Groma -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int how);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
'@
$p = Get-Process -Id $Id -ErrorAction SilentlyContinue
if (-not $p -or $p.MainWindowHandle -eq 0) { exit 1 }
$h = $p.MainWindowHandle
if ([Groma.Win]::IsIconic($h)) { [void][Groma.Win]::ShowWindow($h, 9) }        # restore
[void][Groma.Win]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 200
if ([Groma.Win]::GetForegroundWindow() -ne $h) {
  # Windows doesn't let every program take the front; its own minimize and restore do
  [void][Groma.Win]::ShowWindow($h, 5)
  $sh = New-Object -ComObject WScript.Shell
  [void]$sh.AppActivate($Id)
}
exit 0
