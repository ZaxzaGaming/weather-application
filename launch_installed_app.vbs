Option Explicit

Dim shell, fileSystem, appDirectory, pythonPath, dataDirectory, launcherPath, command
Set shell = CreateObject("WScript.Shell")
Set fileSystem = CreateObject("Scripting.FileSystemObject")

If WScript.Arguments.Count <> 2 Then
    MsgBox "The installed launch shortcut is missing its Python or data-directory setting.", vbCritical, "Weather Operations Dashboard"
    WScript.Quit 1
End If

appDirectory = fileSystem.GetParentFolderName(WScript.ScriptFullName)
pythonPath = WScript.Arguments(0)
dataDirectory = WScript.Arguments(1)
launcherPath = fileSystem.BuildPath(appDirectory, "launcher.py")

If Not fileSystem.FileExists(pythonPath) Then
    MsgBox "The configured Python runtime could not be found:" & vbCrLf & pythonPath, vbCritical, "Weather Operations Dashboard"
    WScript.Quit 1
End If
If Not fileSystem.FileExists(launcherPath) Then
    MsgBox "The installed application launcher could not be found:" & vbCrLf & launcherPath, vbCritical, "Weather Operations Dashboard"
    WScript.Quit 1
End If
If Not fileSystem.FolderExists(dataDirectory) Then
    MsgBox "The configured application data folder could not be found:" & vbCrLf & dataDirectory, vbCritical, "Weather Operations Dashboard"
    WScript.Quit 1
End If

shell.CurrentDirectory = appDirectory
shell.Environment("PROCESS")("WEATHER_DATA_DIR") = dataDirectory
command = Chr(34) & pythonPath & Chr(34) & " " & Chr(34) & launcherPath & Chr(34)
shell.Run command, 1, False
