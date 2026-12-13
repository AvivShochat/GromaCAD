' Groma launcher (double-click, or use the Desktop / Start menu shortcut it creates).
' Starts the FreeCAD-powered engine invisibly if it isn't running, then opens Groma in its own window.
' The engine stops by itself about a minute after the last Groma window closes.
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
On Error Resume Next
RenameOldShortcut sh.SpecialFolders("Desktop")
RenameOldShortcut sh.SpecialFolders("Programs")
MakeShortcut sh.SpecialFolders("Desktop")
MakeShortcut sh.SpecialFolders("Programs")
MakeServerShortcut sh.SpecialFolders("Programs")
On Error GoTo 0

If Not EngineUp() Then
  ' Packaged installs update themselves from the release page before the engine starts. scripts\update.ps1
  ' does nothing in a development checkout or without update.json, and gives up quickly when offline.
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
  For i = 1 To 80
    WScript.Sleep 250
    If EngineUp() Then Exit For
  Next
  If Not EngineUp() Then
    MsgBox "The Groma engine didn't start." & vbCrLf & "Details are in " & root & "\engine.log", vbExclamation, "Groma"
    WScript.Quit 1
  End If
End If

' Open the app window (Chrome, then Edge app mode; separate profile so it behaves like its own app)
Dim browser, profile, cands, c
profile = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Groma\window"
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
  sh.Run Q(browser) & " --app=" & url & " --window-size=1600,960 --user-data-dir=" & Q(profile), 1, False
End If
