' Lanza un .ps1 SIN que parpadee ninguna ventana de consola (powershell
' -WindowStyle Hidden la ensena un instante). Uso: wscript oculto.vbs script.ps1 [args]
Set sh = CreateObject("WScript.Shell")
cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & WScript.Arguments(0) & """"
For i = 1 To WScript.Arguments.Count - 1
  cmd = cmd & " " & WScript.Arguments(i)
Next
sh.Run cmd, 0, False
