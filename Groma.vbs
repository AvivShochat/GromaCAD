' Groma launcher (double-click, or use the Desktop / Start menu shortcut it creates).
' Starts the FreeCAD-powered engine invisibly if it isn't running, then opens Groma in its own window.
' The engine stops by itself about a minute after the last Groma window closes.
' With a file's path (double-clicking a .groma file) the file opens in the running window, or in the window it opens.
Option Explicit

Dim sh, fso, root, url, fc, i
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
url = "http://127.0.0.1:8765/"

Function Q(s)
  Q = """" & s & """"
End Function

Function EngineUp()
  Dim h
  On Error Resume Next
  Set h = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  h.setTimeouts 400, 400, 400, 400
  h.open "GET", url & "api/status", False
  h.send
  EngineUp = (Err.Number = 0)
  If EngineUp Then EngineUp = (h.status = 200)
  On Error GoTo 0
End Function

Function RunningEngine()
  ' The process that answers on the port (a WMI Win32_Process), or Nothing
  Dim c, p
  Set RunningEngine = Nothing
  On Error Resume Next
  For Each c In GetObject("winmgmts:\\.\root\StandardCimv2").ExecQuery("SELECT OwningProcess FROM MSFT_NetTCPConnection WHERE LocalPort=8765 AND State=2")
    For Each p In GetObject("winmgmts:\\.\root\cimv2").ExecQuery("SELECT * FROM Win32_Process WHERE ProcessId=" & c.OwningProcess)
      Set RunningEngine = p
    Next
  Next
  On Error GoTo 0
End Function

Function EngineFolder(cmd)
  ' The GromaCAD folder in an engine's command line: <python> <folder>\engine\server.py ..., quoted or not. "" if unclear
  Dim s, i, j
  EngineFolder = ""
  s = Replace(cmd, "/", "\")
  i = InStr(1, s, "\engine\server.py", vbTextCompare)
  If i = 0 Then Exit Function
  s = Left(s, i - 1)
  j = InStrRev(s, """")
  s = Mid(s, j + 1)
  If j = 0 Or Left(s, 1) = " " Then s = Mid(s, InStrRev(s, " ") + 1)   ' not quoted: a path without spaces
  If fso.FolderExists(s) Then EngineFolder = fso.GetAbsolutePathName(s)
End Function

Function HasDesigns(folder)
  Dim f
  HasDesigns = False
  If Not fso.FolderExists(folder) Then Exit Function
  For Each f In fso.GetFolder(folder).Files
    If LCase(fso.GetExtensionName(f.Name)) = "json" Or LCase(fso.GetExtensionName(f.Name)) = "groma" Then HasDesigns = True
  Next
End Function

Sub SwitchFromOtherCopy()
  ' Another copy of GromaCAD (an older one in another folder) can hold the port; an AI app keeps its engine alive without
  ' a window. Opening a window then would show that copy, so a new version seemed not to be installed. Ask, stop it,
  ' and bring its designs along when this copy has none. Nothing is removed from the other folder.
  ' GROMA_SWITCH=1 answers yes (tests).
  Dim p, other, copyDocs, text, i
  Set p = RunningEngine()
  If p Is Nothing Then Exit Sub
  other = ""
  On Error Resume Next
  other = EngineFolder(p.CommandLine)
  On Error GoTo 0
  If other = "" Then Exit Sub
  If LCase(fso.GetFolder(other).ShortPath) = LCase(fso.GetFolder(root).ShortPath) Then Exit Sub
  copyDocs = HasDesigns(other & "\documents") And Not HasDesigns(root & "\documents")
  text = "Another copy of GromaCAD is already running, from this folder:" & vbCrLf & other & vbCrLf & vbCrLf & _
    "Close it and open this one instead?" & vbCrLf & vbCrLf
  If copyDocs Then
    text = text & "Yes: your designs are copied from there into this one. The originals stay where they are."
  Else
    text = text & "Yes: the designs in that folder stay there."
  End If
  text = text & " A simulation that is running there stops." & vbCrLf & "No: go on with the copy that is running."
  If sh.ExpandEnvironmentStrings("%GROMA_SWITCH%") <> "1" Then
    If MsgBox(text, vbYesNo + vbQuestion, "GromaCAD") <> vbYes Then Exit Sub
  End If
  On Error Resume Next
  p.Terminate
  On Error GoTo 0
  For i = 1 To 40
    If Not EngineUp() Then Exit For
    WScript.Sleep 250
  Next
  If EngineUp() Then
    MsgBox "The other copy could not be closed. Restart the computer, then open GromaCAD again.", vbExclamation, "GromaCAD"
    WScript.Quit 1
  End If
  ' only files this copy doesn't have
  If copyDocs Then sh.Run "robocopy " & Q(other & "\documents") & " " & Q(root & "\documents") & " /E /XC /XN /XO /R:2 /W:1", 0, True
End Sub

Function OpenWindowPid()
  ' The browser process that runs GromaCAD's own window (its separate profile is in the command line), 0 when there is none
  Dim p, cmd
  OpenWindowPid = 0
  On Error Resume Next
  For Each p In GetObject("winmgmts:\\.\root\cimv2").ExecQuery("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='chrome.exe' OR Name='msedge.exe'")
    cmd = ""
    cmd = p.CommandLine & ""
    If InStr(1, cmd, profile, vbTextCompare) > 0 And InStr(1, cmd, "--type=", vbTextCompare) = 0 Then OpenWindowPid = p.ProcessId
  Next
  On Error GoTo 0
End Function

Function WindowConnected()
  ' True when a window has just talked to the engine
  Dim h, m
  WindowConnected = False
  On Error Resume Next
  Set h = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  h.setTimeouts 1000, 1000, 2000, 2000
  h.open "GET", url & "api/status", False
  h.send
  If Err.Number = 0 Then
    m = InStr(h.responseText, """windows"":")
    If m > 0 Then WindowConnected = (Val1(Mid(h.responseText, m + 10)) > 0)
  End If
  On Error GoTo 0
End Function

Function Val1(s)
  ' The whole number at the start of s
  Dim t
  t = LTrim(s)
  Val1 = 0
  Do While Len(t) > 0
    If InStr("0123456789", Left(t, 1)) = 0 Then Exit Do
    Val1 = Val1 * 10 + CInt(Left(t, 1))
    t = Mid(t, 2)
  Loop
End Function

Function ReuseWindow()
  ' The engine was just started, but a window can still be open from before: Setup or an update stopped the engine under
  ' it. That window finds the new engine, saves, and reloads into the new version by itself (ui/js/main.js pollEngine),
  ' so a second one is not opened. False when no window turns up.
  Dim pid, i
  ReuseWindow = False
  pid = OpenWindowPid()
  If pid = 0 Then Exit Function
  If sh.Run("powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & Q(root & "\scripts\show-window.ps1") & " -Id " & pid, 0, True) <> 0 Then Exit Function
  For i = 1 To 50
    If WindowConnected() Then
      ReuseWindow = True
      Exit Function
    End If
    WScript.Sleep 300
  Next
End Function

Function FindFreeCAD()
  Dim c, cands, pf, la
  ' A packaged install carries its own trimmed FreeCAD in .\freecad
  FindFreeCAD = root & "\freecad"
  If fso.FileExists(FindFreeCAD & "\bin\python.exe") Then Exit Function
  FindFreeCAD = sh.ExpandEnvironmentStrings("%FREECAD_DIR%")
  If FindFreeCAD <> "%FREECAD_DIR%" And fso.FileExists(FindFreeCAD & "\bin\python.exe") Then Exit Function
  FindFreeCAD = ""
  pf = sh.ExpandEnvironmentStrings("%ProgramFiles%")
  la = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")
  cands = Array(pf & "\FreeCAD 26.3", pf & "\FreeCAD 1.1", pf & "\FreeCAD 1.0", la & "\Programs\FreeCAD 26.3", la & "\Programs\FreeCAD 1.1")
  For Each c In cands
    If fso.FileExists(c & "\bin\python.exe") Then
      FindFreeCAD = c
      Exit Function
    End If
  Next
End Function

Sub RenameOldShortcut(folder)
  ' Shortcuts made before the rename were called Strata.lnk: rename them instead of leaving a second icon
  If fso.FileExists(folder & "\Strata.lnk") And Not fso.FileExists(folder & "\Groma.lnk") Then
    fso.MoveFile folder & "\Strata.lnk", folder & "\Groma.lnk"
  End If
End Sub

Sub MakeShortcut(folder)
  Dim lnk
  If Not fso.FolderExists(folder) Then Exit Sub
  Set lnk = sh.CreateShortcut(folder & "\Groma.lnk")
  lnk.TargetPath = sh.ExpandEnvironmentStrings("%WINDIR%") & "\System32\wscript.exe"
  lnk.Arguments = Q(WScript.ScriptFullName)
  lnk.WorkingDirectory = root
  lnk.IconLocation = root & "\ui\groma.ico, 0"
  lnk.Description = "Groma (GromaCAD)"
  lnk.Save
End Sub

Sub MakeServerShortcut(folder)
  ' Start menu: GromaCAD Server, for other computers on the network (scripts\server.bat, docs\REMOTE.md)
  Dim lnk
  If Not fso.FolderExists(folder) Or Not fso.FileExists(root & "\scripts\server.bat") Then Exit Sub
  Set lnk = sh.CreateShortcut(folder & "\GromaCAD Server.lnk")
  lnk.TargetPath = root & "\scripts\server.bat"
  lnk.WorkingDirectory = root
  lnk.IconLocation = root & "\ui\groma.ico, 0"
  lnk.Description = "Let other computers on your network use GromaCAD from a browser"
  lnk.Save
End Sub

' Shortcuts (refreshed every launch so they follow the folder if it moves)
Sub RegisterFileType()
  ' Double-clicking a .groma project file runs this launcher with its path (per user: HKCU, no admin rights)
  Dim k, cmd, cur
  On Error Resume Next      ' a registry problem must never stop the app from starting
  k = "HKCU\Software\Classes\"
  cmd = Q(sh.ExpandEnvironmentStrings("%WINDIR%") & "\System32\wscript.exe") & " " & Q(WScript.ScriptFullName) & " ""%1"""
  cur = ""
  cur = sh.RegRead(k & "GromaCAD.Project\shell\open\command\")   ' fails (cur stays empty) the first time
  If cur = cmd Then Exit Sub
  sh.RegWrite k & ".groma\", "GromaCAD.Project", "REG_SZ"
  sh.RegWrite k & ".groma\Content Type", "application/vnd.gromacad.project+zip", "REG_SZ"
  sh.RegWrite k & ".groma\OpenWithProgids\GromaCAD.Project", "", "REG_SZ"
  sh.RegWrite k & "GromaCAD.Project\", "GromaCAD project", "REG_SZ"
  sh.RegWrite k & "GromaCAD.Project\DefaultIcon\", root & "\ui\groma.ico,0", "REG_SZ"
  sh.RegWrite k & "GromaCAD.Project\shell\open\command\", cmd, "REG_SZ"
End Sub

Function JsonStr(s)
  JsonStr = """" & Replace(Replace(s, "\", "\\"), """", "\""") & """"
End Function

' Hand a project file to the engine. Returns True when a window is open to take it.
Function HandOver(path)
  Dim h
  HandOver = False
  On Error Resume Next
  Set h = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  h.setTimeouts 2000, 2000, 5000, 5000
  h.open "POST", url & "api/project/launch", False
  h.setRequestHeader "Content-Type", "application/json; charset=utf-8"
  h.send "{""path"": " & JsonStr(path) & "}"
  If Err.Number = 0 Then HandOver = (InStr(h.responseText, """window_open"":true") > 0)
  On Error GoTo 0
End Function

' Shortcuts and the .groma file type (refreshed every launch so they follow the folder if it moves)
On Error Resume Next
' Installed with Setup (setup.json): Setup made the shortcuts and the file type the user asked for
If Not fso.FileExists(root & "\setup.json") Then
  RenameOldShortcut sh.SpecialFolders("Desktop")
  RenameOldShortcut sh.SpecialFolders("Programs")
  MakeShortcut sh.SpecialFolders("Desktop")
  MakeShortcut sh.SpecialFolders("Programs")
  MakeServerShortcut sh.SpecialFolders("Programs")
  RegisterFileType
End If
On Error GoTo 0

Dim openPath, switchOnly, profile, reused
profile = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Groma\window"
openPath = ""
switchOnly = False
reused = False
If WScript.Arguments.Count > 0 Then switchOnly = (WScript.Arguments(0) = "/switch")
If WScript.Arguments.Count > 0 And Not switchOnly Then openPath = fso.GetAbsolutePathName(WScript.Arguments(0))

If EngineUp() Then SwitchFromOtherCopy
' Setup runs "Groma.vbs /switch": only the question about another running copy, nothing is opened
If switchOnly Then WScript.Quit 0

If Not EngineUp() Then
  ' Packaged installs: scripts\update.ps1 finishes an update the user accepted in the window (swaps in a staged
  ' FreeCAD runtime). It never downloads an update by itself; the window asks first. Nothing in a checkout.
  If fso.FileExists(root & "\update.json") And fso.FileExists(root & "\scripts\update.ps1") Then
    sh.Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & Q(root & "\scripts\update.ps1") & " -Root " & Q(root), 0, True
  End If
  fc = FindFreeCAD()
  If fc = "" Then
    MsgBox "FreeCAD 1.1 was not found." & vbCrLf & vbCrLf & _
      "Install it from https://www.freecad.org/downloads.php, or set the FREECAD_DIR environment variable to its folder.", vbExclamation, "Groma"
    WScript.Quit 1
  End If
  sh.Environment("Process")("FREECAD_DIR") = fc
  sh.Environment("Process")("GROMA_ROOT") = root
  sh.Run "cmd /c " & Q(Q(fc & "\bin\python.exe") & " " & Q(root & "\engine\server.py") & " --idle-exit > " & Q(root & "\engine.log") & " 2>&1"), 0, False
  ' the first start after installing is slow (cold disk, virus scan): wait up to 90 seconds
  For i = 1 To 360
    WScript.Sleep 250
    If EngineUp() Then Exit For
  Next
  If Not EngineUp() Then
    MsgBox "The Groma engine didn't start." & vbCrLf & "Details are in " & root & "\engine.log", vbExclamation, "Groma"
    WScript.Quit 1
  End If
  reused = ReuseWindow()
End If

If openPath <> "" Then
  If HandOver(openPath) Then
    ' a window is open and will open the file: bring it to the front (its title is Groma)
    On Error Resume Next
    sh.AppActivate "Groma"
    On Error GoTo 0
    WScript.Quit 0
  End If
End If
If reused Then WScript.Quit 0

' Open the app window (Chrome, then Edge app mode; separate profile so it behaves like its own app)
Dim browser, cands, c
' The window profile used to live under Strata\window: copy it once (the old folder is left as it was)
If Not fso.FolderExists(profile) And fso.FolderExists(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Strata\window") Then
  On Error Resume Next
  If Not fso.FolderExists(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Groma") Then fso.CreateFolder sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Groma"
  fso.CopyFolder sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Strata\window", profile
  On Error GoTo 0
End If
browser = ""
cands = Array(sh.ExpandEnvironmentStrings("%ProgramFiles%") & "\Google\Chrome\Application\chrome.exe", _
  sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%") & "\Google\Chrome\Application\chrome.exe", _
  sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Google\Chrome\Application\chrome.exe", _
  sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%") & "\Microsoft\Edge\Application\msedge.exe", _
  sh.ExpandEnvironmentStrings("%ProgramFiles%") & "\Microsoft\Edge\Application\msedge.exe")
For Each c In cands
  If browser = "" And fso.FileExists(c) Then browser = c
Next
If browser = "" Then
  sh.Run url, 1, False
Else
  ' A new profile would show Chrome's welcome screen instead of the app: skip first-run screens
  sh.Run Q(browser) & " --app=" & url & " --window-size=1600,960 --no-first-run --no-default-browser-check --user-data-dir=" & Q(profile), 1, False
End If
