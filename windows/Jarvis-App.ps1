# Encuentra y abre CUALQUIER programa instalado por su nombre, sin rutas fijas.
# Se le deja el nombre en C:\Jarvis\app.txt y esta tarea (sesion interactiva) lo
# resuelve: menu Inicio (incluye apps de la Store), procesos ya abiertos, rutas
# habituales de instalacion y PATH. Asi Jarvis no necesita saber donde esta cada
# programa: pide "spotify" y se abre.
$ErrorActionPreference = "Continue"
$log = "C:\Jarvis\app.log"
$nombre = (Get-Content "C:\Jarvis\app.txt" -Raw -Encoding UTF8).Trim()
if (-not $nombre) { exit }
Add-Content $log -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') buscando: $nombre"

function Puntuar($texto, $buscado) {
    $t = $texto.ToLower(); $b = $buscado.ToLower()
    if ($t -eq $b) { return 100 }
    if ($t -like "$b*") { return 80 }
    if ($t -like "*$b*") { return 60 }
    return 0
}

$resultado = $null

# 1) menu Inicio: cubre programas normales y apps de la Store
try {
    $mejor = Get-StartApps | ForEach-Object {
        [pscustomobject]@{ Nombre = $_.Name; AppID = $_.AppID; Punto = (Puntuar $_.Name $nombre) }
    } | Where-Object { $_.Punto -gt 0 } | Sort-Object Punto -Descending | Select-Object -First 1
    if ($mejor) {
        Start-Process "shell:AppsFolder\$($mejor.AppID)"
        $resultado = "abierto desde el menu Inicio: $($mejor.Nombre)"
    }
} catch { Add-Content $log -Value "  menu Inicio fallo: $_" }

# 2) accesos directos del menu Inicio (por si Get-StartApps no lo lista)
if (-not $resultado) {
    $carpetas = @("$env:APPDATA\Microsoft\Windows\Start Menu\Programs",
                  "$env:ProgramData\Microsoft\Windows\Start Menu\Programs")
    $lnk = $carpetas | Where-Object { Test-Path $_ } | ForEach-Object {
        Get-ChildItem $_ -Recurse -Filter *.lnk -EA SilentlyContinue
    } | ForEach-Object {
        [pscustomobject]@{ Ruta = $_.FullName; Punto = (Puntuar $_.BaseName $nombre) }
    } | Where-Object { $_.Punto -gt 0 } | Sort-Object Punto -Descending | Select-Object -First 1
    if ($lnk) {
        Start-Process $lnk.Ruta
        $resultado = "abierto desde acceso directo: $([IO.Path]::GetFileNameWithoutExtension($lnk.Ruta))"
    }
}

# 3) rutas habituales de instalacion
if (-not $resultado) {
    $bases = @("$env:APPDATA", "$env:LOCALAPPDATA", "$env:ProgramFiles", "${env:ProgramFiles(x86)}")
    foreach ($b in $bases) {
        if (-not (Test-Path $b)) { continue }
        $exe = Get-ChildItem $b -Recurse -Depth 3 -Filter "$nombre*.exe" -EA SilentlyContinue |
               Select-Object -First 1
        if ($exe) { Start-Process $exe.FullName; $resultado = "abierto: $($exe.FullName)"; break }
    }
}

# 4) por si esta en el PATH
if (-not $resultado) {
    try { Start-Process $nombre; $resultado = "abierto por nombre: $nombre" } catch {}
}

# Abrirlo no basta: si Pau tiene un video a pantalla completa, la ventana nueva
# se queda detras y para el es como si no hubiera pasado nada. Se trae al frente.
if ($resultado -and $resultado -notlike "ERROR*") {
    Start-Sleep -Seconds 3
    if (-not ("W32Foco" -as [type])) {
        Add-Type @"
using System;using System.Runtime.InteropServices;
public class W32Foco {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
}
"@
    }
    $corto = ($nombre -split ' ')[0]
    $p = Get-Process -EA SilentlyContinue |
         Where-Object { $_.MainWindowHandle -ne 0 -and
                        ($_.ProcessName -like "*$corto*" -or $_.MainWindowTitle -like "*$corto*") } |
         Select-Object -First 1
    if ($p) {
        [W32Foco]::ShowWindow($p.MainWindowHandle, 9) | Out-Null
        [W32Foco]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
        $resultado += " (traido al frente)"
    }
}

if (-not $resultado) { $resultado = "ERROR: no encontre ningun programa llamado '$nombre'" }
Add-Content $log -Value "  -> $resultado"
Set-Content -Path "C:\Jarvis\app-out.txt" -Value $resultado -Encoding UTF8
