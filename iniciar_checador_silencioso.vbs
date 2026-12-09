Option Explicit
Dim fso, shell, baseDir, pythonPath, logPath, cmd, url, i

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonPath = baseDir & "\venv\Scripts\python.exe"
logPath = baseDir & "\data\servidor.log"
url = "http://127.0.0.1:8000"

If Not fso.FileExists(pythonPath) Then
    MsgBox "Primero debe ejecutar instalar_windows.bat para instalar el sistema.", vbExclamation, "Checador Servicio Social"
    WScript.Quit 1
End If

If Not fso.FolderExists(baseDir & "\data") Then
    fso.CreateFolder(baseDir & "\data")
End If

Function IsServerUp()
    On Error Resume Next
    Dim http
    Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
    http.setTimeouts 500, 500, 500, 500
    http.open "GET", url & "/api/health", False
    http.send
    If Err.Number = 0 And http.Status = 200 Then
        IsServerUp = True
    Else
        IsServerUp = False
    End If
    On Error GoTo 0
End Function

If Not IsServerUp() Then
    shell.CurrentDirectory = baseDir
    cmd = "cmd /c " & Chr(34) & Chr(34) & pythonPath & Chr(34) & " -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-use-colors >> " & Chr(34) & logPath & Chr(34) & " 2>&1" & Chr(34)
    shell.Run cmd, 0, False
    For i = 1 To 30
        WScript.Sleep 500
        If IsServerUp() Then Exit For
    Next
End If

shell.Run url, 1, False
