' PolyOffice Studio — Silent Windows Launcher (Zero CMD Window)
Option Explicit
Dim fso, sh, repoDir, venvPyw, pyCmd, args, i, argStr
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = repoDir

argStr = ""
For i = 0 To WScript.Arguments.Count - 1
    argStr = argStr & " """ & WScript.Arguments(i) & """"
Next

' Prefer pythonw.exe (100% GUI/windowless) from .venv first, then system pythonw, then hidden python
venvPyw = repoDir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPyw) Then
    sh.Run """" & venvPyw & """ -B -m polyoffice.web_server" & argStr, 0, False
Else
    On Error Resume Next
    Dim rc
    rc = sh.Run("pythonw -c ""import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)""", 0, True)
    If Err.Number = 0 And rc = 0 Then
        sh.Run "pythonw -B -m polyoffice.web_server" & argStr, 0, False
    Else
        Err.Clear
        rc = sh.Run("pyw -3 -c ""import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)""", 0, True)
        If Err.Number = 0 And rc = 0 Then
            sh.Run "pyw -3 -B -m polyoffice.web_server" & argStr, 0, False
        Else
            Err.Clear
            sh.Run "cmd.exe /d /c """"" & repoDir & "\BASLAT.bat"" --console" & argStr & """", 0, False
        End If
    End If
    On Error GoTo 0
End If
