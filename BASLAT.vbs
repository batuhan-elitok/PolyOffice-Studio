' PolyOffice Studio — Single Console-Free Windows Launcher (Zero CMD Window + Failure Diagnostics)
Option Explicit
Dim fso, sh, repoDir, venvPyw, i, argStr, argVal, rc, launched, pyExe, isCscript
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = repoDir
isCscript = (LCase(Right(WScript.FullName, 11)) = "cscript.exe")

argStr = ""
For i = 0 To WScript.Arguments.Count - 1
    argVal = Replace(WScript.Arguments(i), """", """""")
    argStr = argStr & " """ & argVal & """"
Next

Function IsPy311Plus(cmdPrefix)
    Dim code
    IsPy311Plus = False
    On Error Resume Next
    Err.Clear
    code = sh.Run(cmdPrefix & " -c ""import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)""", 0, True)
    If Err.Number = 0 And code = 0 Then
        IsPy311Plus = True
    End If
    Err.Clear
    On Error GoTo 0
End Function

Function FindStandardPythonw()
    Dim bases, b, rootPath, folder, subf, cand, bestPath
    bestPath = ""
    bases = Array( _
        sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python"), _
        sh.ExpandEnvironmentStrings("%ProgramFiles%"), _
        sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%") _
    )
    For Each b In bases
        rootPath = Trim(b)
        If Len(rootPath) > 0 And InStr(rootPath, "%") = 0 And fso.FolderExists(rootPath) Then
            On Error Resume Next
            Set folder = fso.GetFolder(rootPath)
            If Err.Number = 0 Then
                For Each subf In folder.SubFolders
                    If LCase(Left(subf.Name, 7)) = "python3" Then
                        cand = subf.Path & "\pythonw.exe"
                        If fso.FileExists(cand) Then
                            If IsPy311Plus("""" & cand & """") Then
                                If cand > bestPath Then bestPath = cand
                            End If
                        End If
                    End If
                Next
            End If
            Err.Clear
            On Error GoTo 0
        End If
    Next
    FindStandardPythonw = bestPath
End Function

launched = False
venvPyw = repoDir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPyw) Then
    If IsPy311Plus("""" & venvPyw & """") Then
        sh.Run """" & venvPyw & """ -B -m polyoffice.web_server" & argStr, 0, False
        launched = True
    End If
End If

If Not launched Then
    If IsPy311Plus("pythonw") Then
        sh.Run "pythonw -B -m polyoffice.web_server" & argStr, 0, False
        launched = True
    ElseIf IsPy311Plus("pyw -3") Then
        sh.Run "pyw -3 -B -m polyoffice.web_server" & argStr, 0, False
        launched = True
    Else
        pyExe = FindStandardPythonw()
        If Len(pyExe) > 0 Then
            sh.Run """" & pyExe & """ -B -m polyoffice.web_server" & argStr, 0, False
            launched = True
        End If
    End If
End If

If Not launched Then
    Dim errText
    errText = "PolyOffice Studio baslatilamadi: Python 3.11 veya daha yeni bir surum (pythonw.exe) bulunamadi." & vbCrLf & vbCrLf & _
              "Lutfen https://www.python.org/downloads/ adresinden Python 3.11+ kurup 'Add Python to PATH' secenegini isaretleyin." & vbCrLf & _
              "Konsol hata ayiklama cikisi icin: BASLAT.bat --console"
    If isCscript Then
        WScript.StdErr.WriteLine errText
        WScript.Quit 9009
    Else
        MsgBox errText, vbCritical + vbOKOnly, "PolyOffice Studio"
        WScript.Quit 9009
    End If
End If
