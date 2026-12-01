# Crea el acceso "Jarvis" en el escritorio y en el menu Inicio del usuario que lo ejecuta (8/10/2026).
param([string]$Py, [string]$Log = "C:\Jarvis\voice\tareas\crear-acceso.log")
$ErrorActionPreference = "Continue"
$out = @()
$ws = New-Object -ComObject WScript.Shell
foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  try {
    $l = $ws.CreateShortcut("$d\Jarvis.lnk")
    $l.TargetPath = $Py
    $l.Arguments = '"C:\Jarvis\voice\abrir-jarvis.pyw"'
    $l.WorkingDirectory = 'C:\Jarvis\voice'
    $l.IconLocation = 'C:\Jarvis\voice\jarvis.ico,0'
    $l.Description = 'Abre el chat de Jarvis (y arranca la ruedita si no esta)'
    $l.Save()
  } catch { $out += "ERROR $d : $_" }
  if (Test-Path "$d\Jarvis.lnk") { $out += "OK $d\Jarvis.lnk" } else { $out += "FALLO $d" }
}
$out | Set-Content -Encoding UTF8 $Log
$out
