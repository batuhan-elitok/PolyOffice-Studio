' PolyOffice Studio — Silent Windows Launcher (Zero CMD Window + Failure Diagnostics)
Option Explicit
Dim fso, sh, repoDir, venvPyw, i, argStr, rc, launched
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = repoDir

argStr = ""
For i = 0 To WScript.Arguments.Count - 1
    argStr = argStr & " """ & WScript.Arguments(i) & """"
Next

launched = False
venvPyw = repoDir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPyw) Then
    sh.Run """" & venvPyw & """ -B -m polyoffice.web_server" & argStr, 0, False
    launched = True
Else
    On Error Resume Next
    rc = sh.Run("pythonw -c ""import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)""", 0, True)
    If Err.Number = 0 And rc = 0 Then
        sh.Run "pythonw -B -m polyoffice.web_server" & argStr, 0, False
        launched = True
    Else
        Err.Clear
        rc = sh.Run("pyw -3 -c ""import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)""", 0, True)
        If Err.Number = 0 And rc = 0 Then
            sh.Run "pyw -3 -B -m polyoffice.web_server" & argStr, 0, False
            launched = True
        Else
            Err.Clear
            rc = sh.Run("python -c ""import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)""", 0, True)
            If Err.Number = 0 And rc = 0 Then
                sh.Run "cmd.exe /d /c """"" & repoDir & "\BASLAT.bat"" --console" & argStr & """", 0, False
                launched = True
            End If
        End If
    End If
    On Error GoTo 0
End If

If Not launched Then
    MsgBox "PolyOffice Studio baslatilamadi: Python 3.11 veya daha yeni bir surum bulunamadi." & vbCrLf & vbCrLf & _
           "Lutfen https://www.python.org/downloads/ adresinden Python 3.11+ kurup 'Add Python to PATH' secenegini isaretleyin.", _
           vbCritical + vbOKOnly, "PolyOffice Studio"
End If
