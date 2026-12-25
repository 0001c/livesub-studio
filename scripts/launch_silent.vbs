' LiveSub Studio - Zero-console silent Windows launcher
Option Explicit

Dim fso, shell, scriptDir, rootDir, portableExe, venvPyw, overlayPy
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)

portableExe = rootDir & "\dist\LiveSubStudio\LiveSubStudio.exe"
venvPyw = rootDir & "\.venv\Scripts\pythonw.exe"
overlayPy = rootDir & "\desktop\overlay_app.py"

If fso.FileExists(venvPyw) Then
    shell.CurrentDirectory = rootDir
    shell.Run """" & venvPyw & """ """ & overlayPy & """", 0, False
ElseIf fso.FileExists(portableExe) Then
    shell.CurrentDirectory = fso.GetParentFolderName(portableExe)
    shell.Run """" & portableExe & """", 0, False
Else
    MsgBox "LiveSub Studio runtime not found (.venv\Scripts\pythonw.exe or portable EXE). Please run scripts\run_dev.ps1 first.", vbExclamation, "LiveSub Studio"
End If
