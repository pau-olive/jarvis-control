# fijar-modo.ps1 — Pone cada monitor en su resolucion nativa.
# Lo escribio Jarvis el 29/09/2026: Sunshine deja los monitores a lo que le apetece y el
# perfil guardado el 15/09 estaba mal (dejaba la ZOWIE a 1280x720).
# TIENE que ejecutarse en la sesion de Pau, no por SSH (ahi solo hay una pantalla falsa).
#
# 25/10/2026 — REESCRITO. La version anterior guardaba el objetivo por numero de
# salida fijo (\\.\DISPLAY1/2/3), y ese numero se REASIGNA cada vez que aparece o
# desaparece una pantalla virtual (Sunshine crea una con cada sesion de Moonlight).
# Es justo lo que ya decia la memoria de Jarvis-Pantallas.ps1 ("\\.\DISPLAY1 se
# reasigna... guardar por numero de salida no sirve") pero este script no lo
# aplicaba. Resultado medido hoy: tras varias sesiones de Moonlight con pantalla
# virtual, el HP X27q (el monitor PRIMARIO) paso a ser \\.\DISPLAY3, pero el script
# seguia pensando que DISPLAY3 era el Samsung y lo forzaba a 1920x1080 CADA 20
# MINUTOS durante horas: el "me cambiaste la resolucion del monitor principal".
# Ahora el objetivo se guarda por el codigo EDID del monitor (HPN3724, SAM0D1A,
# BNQ7F51 — lo UNICO estable), y cada vez se resuelve a que \\.\DISPLAYn esta
# colgado ESE monitor ahora mismo, antes de tocar nada.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
public struct DISPLAY_DEVICE {
  public int cb;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]  public string DeviceName;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceString;
  public int StateFlags;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceID;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceKey;
}
[StructLayout(LayoutKind.Sequential)]
public struct DEVMODE {
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmDeviceName;
  public short dmSpecVersion; public short dmDriverVersion; public short dmSize;
  public short dmDriverExtra; public int dmFields;
  public int dmPositionX; public int dmPositionY; public int dmDisplayOrientation;
  public int dmDisplayFixedOutput; public short dmColor; public short dmDuplex;
  public short dmYResolution; public short dmTTOption; public short dmCollate;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmFormName;
  public short dmLogPixels; public int dmBitsPerPel; public int dmPelsWidth;
  public int dmPelsHeight; public int dmDisplayFlags; public int dmDisplayFrequency;
  public int dmICMMethod; public int dmICMIntent; public int dmMediaType;
  public int dmDitherType; public int dmReserved1; public int dmReserved2;
  public int dmPanningWidth; public int dmPanningHeight;
}
public class Pantalla {
  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "EnumDisplayDevicesW")]
  public static extern bool EnumDisplayDevices(string dev, uint n, ref DISPLAY_DEVICE info, uint flags);
  // Para enumerar las salidas raiz hay que pasar NULL de verdad: con "" (lo que
  // PowerShell pone solo al cruzar a P/Invoke) la API devuelve FALSE siempre.
  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "EnumDisplayDevicesW")]
  public static extern bool EnumDisplayDevicesRaiz(IntPtr dev, uint n, ref DISPLAY_DEVICE info, uint flags);
  [DllImport("user32.dll")] public static extern bool EnumDisplaySettings(string d, int m, ref DEVMODE dm);
  [DllImport("user32.dll")] public static extern int ChangeDisplaySettingsEx(string d, ref DEVMODE dm, IntPtr h, int f, IntPtr l);
}
"@

# codigo EDID (el trozo "MONITOR\XXXXXXX\...") -> resolucion nativa deseada
$deseado = @{
  "BNQ7F51" = @(1920,1080)   # ZOWIE XL (1080p, 240Hz)
  "HPN3724" = @(2560,1440)   # HP X27q  (QHD, 165Hz) - el PRIMARIO
  "SAM0D1A" = @(1920,1080)   # Samsung S22F350 (1080p)
}

# --- Resolver que \\.\DISPLAYn tiene colgado cada codigo EDID AHORA MISMO ---
$ATTACHED = 0x1
$porCodigo = @{}
for ($i = 0; $i -lt 16; $i++) {
  $d = New-Object DISPLAY_DEVICE
  $d.cb = [Runtime.InteropServices.Marshal]::SizeOf([type][DISPLAY_DEVICE])
  if (-not [Pantalla]::EnumDisplayDevicesRaiz([IntPtr]::Zero, $i, [ref]$d, 0)) { break }
  if ($d.DeviceName -notmatch "DISPLAY") { continue }
  if (-not ($d.StateFlags -band $ATTACHED)) { continue }   # salida apagada: no fiable
  $mon = New-Object DISPLAY_DEVICE
  $mon.cb = [Runtime.InteropServices.Marshal]::SizeOf([type][DISPLAY_DEVICE])
  if (-not [Pantalla]::EnumDisplayDevices($d.DeviceName, 0, [ref]$mon, 0)) { continue }
  $trozos = $mon.DeviceID -split "\\"
  if ($trozos.Count -lt 2) { continue }
  $codigo = $trozos[1]
  if (-not $porCodigo.ContainsKey($codigo)) { $porCodigo[$codigo] = @() }
  $porCodigo[$codigo] += $d.DeviceName
}

$salida = @()
$dm = New-Object DEVMODE; $dm.dmSize = [short][Runtime.InteropServices.Marshal]::SizeOf($dm)  # por si el bucle no llega a crear ninguno
foreach ($codigo in $deseado.Keys) {
  $ancho = $deseado[$codigo][0]; $alto = $deseado[$codigo][1]
  if (-not $porCodigo.ContainsKey($codigo) -or $porCodigo[$codigo].Count -eq 0) {
    $salida += "$codigo : no esta conectado ahora mismo"; continue
  }
  if ($porCodigo[$codigo].Count -gt 1) {
    $salida += "$codigo : AVISO, aparece en mas de una salida (" + ($porCodigo[$codigo] -join ',') + "); uso la primera"
  }
  $d = $porCodigo[$codigo][0]
  $dm = New-Object DEVMODE; $dm.dmSize = [short][Runtime.InteropServices.Marshal]::SizeOf($dm)
  if (-not [Pantalla]::EnumDisplaySettings($d, -1, [ref]$dm)) { $salida += "$codigo ($d) : no existe"; continue }
  if ($dm.dmPelsWidth -eq $ancho -and $dm.dmPelsHeight -eq $alto) {
    $salida += "$codigo ($d) : ya estaba en ${ancho}x${alto}"; continue
  }
  $antes = "$($dm.dmPelsWidth)x$($dm.dmPelsHeight)"
  $mejorHz = 0; $i = 0; $t = New-Object DEVMODE
  $t.dmSize = [short][Runtime.InteropServices.Marshal]::SizeOf($t)
  while ([Pantalla]::EnumDisplaySettings($d, $i, [ref]$t)) {
    if ($t.dmPelsWidth -eq $ancho -and $t.dmPelsHeight -eq $alto -and $t.dmDisplayFrequency -gt $mejorHz) {
      $mejorHz = $t.dmDisplayFrequency
    }
    $i++
  }
  if ($mejorHz -eq 0) { $salida += "$codigo ($d) : ${ancho}x${alto} no esta entre sus modos (sigue en $antes)"; continue }
  $dm.dmPelsWidth = $ancho; $dm.dmPelsHeight = $alto; $dm.dmDisplayFrequency = $mejorHz
  $dm.dmFields = 0x80000 -bor 0x100000 -bor 0x400000   # WIDTH | HEIGHT | FREQUENCY
  $r = [Pantalla]::ChangeDisplaySettingsEx($d, [ref]$dm, [IntPtr]::Zero, 0x09, [IntPtr]::Zero)
  $salida += "$codigo ($d) : $antes -> ${ancho}x${alto}@${mejorHz}Hz (codigo $r)"
}
[Pantalla]::ChangeDisplaySettingsEx($null, [ref]([ref]$dm).Value, [IntPtr]::Zero, 0, [IntPtr]::Zero) | Out-Null
$salida -join "`r`n" | Set-Content -Path C:\Jarvis\fijar-modo-out.txt -Encoding UTF8
