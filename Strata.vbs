'Old name of Groma.vbs, kept so shortcuts made before the rename still work.
CreateObject("WScript.Shell").Run "wscript.exe """ & CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName) & "\Groma.vbs""", 1, False
