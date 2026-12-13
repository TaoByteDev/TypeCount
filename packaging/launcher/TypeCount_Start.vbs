' TypeCount 开机自启入口（安装版）
' 与源码目录的「启动后台统计.vbs」同一个思路：设置 TYPECOUNT_START_HIDDEN，
' 让托盘程序在登录时不弹主窗口，只在托盘里待着。
Option Explicit

Dim fso, sh, here, exe
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
exe = fso.BuildPath(here, "TypeCount.exe")

If Not fso.FileExists(exe) Then
    MsgBox "TypeCount.exe not found." & vbCrLf & _
           "Reinstall TypeCount to fix this.", 48, "TypeCount"
    WScript.Quit 1
End If

sh.Environment("PROCESS")("TYPECOUNT_START_HIDDEN") = "1"
sh.Run """" & exe & """", 0, False