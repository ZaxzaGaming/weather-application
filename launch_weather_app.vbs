Option Explicit

Dim shell, fileSystem, appDirectory, batchPath
Set shell = CreateObject("WScript.Shell")
Set fileSystem = CreateObject("Scripting.FileSystemObject")

appDirectory = fileSystem.GetParentFolderName(WScript.ScriptFullName)
batchPath = fileSystem.BuildPath(appDirectory, "start_weather_app.bat")
shell.CurrentDirectory = appDirectory
shell.Environment("PROCESS")("WEATHER_LAUNCH_SILENT") = "1"
shell.Run Chr(34) & batchPath & Chr(34), 0, False