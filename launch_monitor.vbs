Set objFSO = CreateObject("Scripting.FileSystemObject")
Set objShell = CreateObject("WScript.Shell")
scriptPath = objFSO.GetParentFolderName(WScript.ScriptFullName)
pythonwPath = "pythonw.exe"
monitorScript = scriptPath & "\monitor.py"
objShell.Run """" & pythonwPath & """ """ & monitorScript & """", 0, False