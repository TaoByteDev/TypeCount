Option Explicit

' TypeCount launcher - start the background counter, no window.
' Nothing here is hardcoded: the program sits next to this file,
' and Python is looked up at runtime (see FindPythonW).
Dim fso, sh, here, scriptPath, py, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = fso.BuildPath(here, "typecount.py")

If Not fso.FileExists(scriptPath) Then
    MsgBox "typecount.py not found." & vbCrLf & _
           "Keep this file in the same folder as typecount.py.", 48, "TypeCount"
    WScript.Quit 1
End If

py = FindPythonW()
If py = "" Then
    MsgBox "Python 3 not found on this computer." & vbCrLf & _
           "Install Python 3, then double-click this file again.", 48, "TypeCount"
    WScript.Quit 1
End If

cmd = """" & py & """ """ & scriptPath & """"
sh.Environment("PROCESS")("TYPECOUNT_START_HIDDEN") = "1"
sh.Run cmd, 0, False

Function FindPythonW()
    Dim sysRoot, base, fld, p, run, line
    FindPythonW = ""

    ' 1) py launcher's pyw.exe: not bound to a version, survives a reinstall
    sysRoot = sh.ExpandEnvironmentStrings("%SystemRoot%")
    p = fso.BuildPath(sysRoot, "pyw.exe")
    If fso.FileExists(p) Then
        FindPythonW = p
        Exit Function
    End If

    ' 2) per-user install: %LOCALAPPDATA%\Programs\Python\Python*\pythonw.exe
    base = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python")
    If fso.FolderExists(base) Then
        For Each fld In fso.GetFolder(base).SubFolders
            If LCase(Left(fld.Name, 6)) = "python" Then
                p = fso.BuildPath(fld.Path, "pythonw.exe")
                If fso.FileExists(p) Then
                    FindPythonW = p
                    Exit Function
                End If
            End If
        Next
    End If

    ' 3) machine-wide install: %ProgramFiles%\Python*\pythonw.exe
    base = sh.ExpandEnvironmentStrings("%ProgramFiles%")
    If fso.FolderExists(base) Then
        For Each fld In fso.GetFolder(base).SubFolders
            If LCase(Left(fld.Name, 6)) = "python" Then
                p = fso.BuildPath(fld.Path, "pythonw.exe")
                If fso.FileExists(p) Then
                    FindPythonW = p
                    Exit Function
                End If
            End If
        Next
    End If

    ' 4) whatever pythonw.exe is on PATH
    On Error Resume Next
    Set run = sh.Exec(sh.ExpandEnvironmentStrings("%COMSPEC%") & " /c where pythonw.exe")
    line = run.StdOut.ReadLine()
    If Err.Number = 0 Then
        If Len(line) > 0 Then
            line = Trim(line)
            If fso.FileExists(line) Then FindPythonW = line
        End If
    End If
    On Error GoTo 0
End Function