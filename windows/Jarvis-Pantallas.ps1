# Jarvis-Pantallas.ps1 - guarda y restaura la configuracion de pantallas del PC.
#
# POR QUE EXISTE (15/09/2026). Pau: "siempre se me cambia la resolucion".
# No era Jarvis: es Sunshine. Su config tiene
#   virtual_display_layout = extended_primary   -> crea una pantalla virtual
#   dd_configuration_option = ensure_primary    -> y la pone de PRIMARIA
#   dd_resolution_option = auto                 -> a la resolucion que pida el cliente
#   dd_paused_virtual_display_timeout_secs = 3600
# y al cerrar la sesion el log dice, literal:
#   "session paused with revert-on-disconnect disabled; scheduling virtual
#    display removal WITHOUT DISPLAY RESTORE in 3600s"
#   ... y una hora despues: "database_restore_applied=false".
# O sea: quita la pantalla virtual pero NUNCA devuelve los monitores a su sitio.
# Pau quiere que Sunshine siga haciendolo (le va mejor para el streaming), asi
# que esto no toca Sunshine: solo deja un boton para recolocar las pantallas.
#
# TIENE QUE CORRER EN LA SESION DE PAU. Por SSH se entra en la sesion 0, que
# tiene su PROPIO escritorio de 1024x768: ahi ChangeDisplaySettingsEx cambiaria
# una pantalla fantasma que Pau no ve. Por eso va por tarea programada
# (Jarvis-Pantallas) con InteractiveToken, igual que Jarvis-Action.
#
# Ordenes (en C:\Jarvis\pantallas-cmd.txt, una linea):
#   ver                  -> lista pantallas activas y desconectadas
#   guardar [nombre]     -> guarda la config actual como perfil (por defecto "bueno")
#   restaurar [nombre]   -> vuelve a ese perfil
#   extender             -> vuelve a meter en el escritorio las pantallas que
#                           Windows haya dejado fuera (Win+P > Extender)
#   encender [salida] [1920x1080@60]
#                        -> vuelve a meter en el escritorio una pantalla que
#                           Windows dejo fuera y "extender" no recupera
#   perfiles             -> lista los perfiles guardados
# La respuesta se deja en C:\Jarvis\pantallas-out.txt

$ErrorActionPreference = "Stop"
$BASE     = "C:\Jarvis"
$CMD      = Join-Path $BASE "pantallas-cmd.txt"
$OUT      = Join-Path $BASE "pantallas-out.txt"
$PERFILES = Join-Path $BASE "pantallas-perfiles"
$LOG      = Join-Path $BASE "pantallas.log"

if (-not (Test-Path $PERFILES)) { New-Item -ItemType Directory -Path $PERFILES -Force | Out-Null }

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

[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
public struct DEVMODE {
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
  public short dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra;
  public int dmFields;
  public int dmPositionX, dmPositionY, dmDisplayOrientation, dmDisplayFixedOutput;
  public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
  public short dmLogPixels;
  public int dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency;
  public int dmICMMethod, dmICMIntent, dmMediaType, dmDitherType;
  public int dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight;
}

[StructLayout(LayoutKind.Sequential)] public struct LUID { public uint Low; public int High; }
[StructLayout(LayoutKind.Sequential)] public struct RATIONAL { public uint Num; public uint Den; }

[StructLayout(LayoutKind.Sequential)]
public struct PATH_SOURCE { public LUID adapterId; public uint id; public uint modeInfoIdx; public uint statusFlags; }

[StructLayout(LayoutKind.Sequential)]
public struct PATH_TARGET {
  public LUID adapterId; public uint id; public uint modeInfoIdx;
  public uint outputTechnology; public uint rotation; public uint scaling;
  public RATIONAL refreshRate; public uint scanLineOrdering;
  [MarshalAs(UnmanagedType.Bool)] public bool targetAvailable; public uint statusFlags;
}

[StructLayout(LayoutKind.Sequential)]
public struct PATH_INFO { public PATH_SOURCE source; public PATH_TARGET target; public uint flags; }

// El union de modos ocupa 48 bytes; no hace falta leerlo, solo reservarlo para
// que QueryDisplayConfig escriba donde debe.
[StructLayout(LayoutKind.Sequential, Size = 64)]
public struct MODE_INFO { public uint infoType; public uint id; public LUID adapterId; }

[StructLayout(LayoutKind.Sequential)] public struct DEVICE_INFO_HEADER {
  public uint type; public uint size; public LUID adapterId; public uint id;
}

// DISPLAYCONFIG_TARGET_DEVICE_NAME: el nombre de verdad del monitor de cada
// camino, que es lo unico que no miente cuando la salida esta apagada.
[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
public struct TARGET_NAME {
  public DEVICE_INFO_HEADER header;
  public uint flags; public uint outputTechnology;
  public ushort edidManufactureId; public ushort edidProductCodeId;
  public uint connectorInstance;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)]  public string monitorFriendlyDeviceName;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string monitorDevicePath;
}

public class Pant {
  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "EnumDisplayDevicesW")]
  public static extern bool EnumDisplayDevices(string dev, uint n, ref DISPLAY_DEVICE info, uint flags);

  // Para enumerar las salidas hay que pasar NULL, y PowerShell convierte $null
  // en cadena vacia al cruzar a P/Invoke (con "" la API devuelve FALSE y no
  // sale ninguna pantalla). Con IntPtr.Zero si llega el NULL de verdad.
  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "EnumDisplayDevicesW")]
  public static extern bool EnumDisplayDevicesRaiz(IntPtr dev, uint n, ref DISPLAY_DEVICE info, uint flags);

  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "EnumDisplaySettingsW")]
  public static extern bool EnumDisplaySettings(string dev, int modo, ref DEVMODE dm);

  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "ChangeDisplaySettingsExW")]
  public static extern int ChangeDisplaySettingsEx(string dev, ref DEVMODE dm, IntPtr hwnd, uint flags, IntPtr par);

  [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "ChangeDisplaySettingsExW")]
  public static extern int Aplicar(IntPtr dev, IntPtr dm, IntPtr hwnd, uint flags, IntPtr par);

  // La API moderna. ChangeDisplaySettingsEx no puede ENCENDER una salida que
  // Windows tiene fuera del escritorio (devuelve -1); SetDisplayConfig si, que
  // es lo que hay detras de Win+P.
  [DllImport("user32.dll")]
  public static extern int SetDisplayConfig(uint nPath, IntPtr path, uint nMode, IntPtr mode, uint flags);

  [DllImport("user32.dll")]
  public static extern int GetDisplayConfigBufferSizes(uint flags, out uint nPath, out uint nMode);

  [DllImport("user32.dll")]
  public static extern int QueryDisplayConfig(uint flags, ref uint nPath, [Out] PATH_INFO[] paths,
                                              ref uint nMode, [Out] MODE_INFO[] modes, IntPtr topoId);

  [DllImport("user32.dll")]
  public static extern int SetDisplayConfig(uint nPath, [In] PATH_INFO[] paths, uint nMode,
                                            [In] MODE_INFO[] modes, uint flags);

  [DllImport("user32.dll")]
  public static extern int DisplayConfigGetDeviceInfo(ref TARGET_NAME info);
}
"@

# --- Constantes de la API -----------------------------------------------------
$ENUM_ACTUAL       = -1
$ATTACHED          = 0x1        # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
$PRIMARIO          = 0x4        # DISPLAY_DEVICE_PRIMARY_DEVICE
$DM_ORIENTACION    = 0x80
$DM_POSICION       = 0x20
$DM_BITS           = 0x40000
$DM_ANCHO          = 0x80000
$DM_ALTO           = 0x100000
$DM_FRECUENCIA     = 0x400000
$CDS_REGISTRO      = 0x1
$CDS_PRIMARIO      = 0x10
$CDS_SIN_APLICAR   = 0x10000000  # CDS_NORESET: se acumulan los cambios y se aplican de golpe

function Nuevo-Devmode {
    $dm = New-Object DEVMODE
    $dm.dmDeviceName = ""
    $dm.dmFormName = ""
    $dm.dmSize = [int16][System.Runtime.InteropServices.Marshal]::SizeOf([type][DEVMODE])
    return $dm
}

# Todas las salidas de video que Windows conoce, activas o no.
function Leer-Pantallas {
    $lista = @()
    for ($i = 0; $i -lt 16; $i++) {
        $d = New-Object DISPLAY_DEVICE
        $d.cb = [System.Runtime.InteropServices.Marshal]::SizeOf([type][DISPLAY_DEVICE])
        if (-not [Pant]::EnumDisplayDevicesRaiz([IntPtr]::Zero, $i, [ref]$d, 0)) { break }
        if ($d.DeviceName -notmatch "DISPLAY") { continue }

        # El monitor colgado de esa salida: su DeviceID (MONITOR\HPN3724\...) es
        # lo UNICO estable. \\.\DISPLAY1 se reasigna cuando aparece o desaparece
        # una pantalla virtual, asi que guardar por numero de salida no sirve.
        $mon = New-Object DISPLAY_DEVICE
        $mon.cb = [System.Runtime.InteropServices.Marshal]::SizeOf([type][DISPLAY_DEVICE])
        $hayMon = [Pant]::EnumDisplayDevices($d.DeviceName, 0, [ref]$mon, 0)

        $dm = Nuevo-Devmode
        $tieneModo = [Pant]::EnumDisplaySettings($d.DeviceName, $ENUM_ACTUAL, [ref]$dm)

        $lista += [pscustomobject]@{
            Salida     = $d.DeviceName
            Adaptador  = $d.DeviceString
            MonitorId  = if ($hayMon) { $mon.DeviceID } else { "" }
            Monitor    = if (-not $hayMon) { "(sin monitor)" }
                         elseif ($d.StateFlags -band $ATTACHED) { (Nombre-Monitor $mon.DeviceID) }
                         else { "?" + (Nombre-Monitor $mon.DeviceID) }
            Activa     = [bool]($d.StateFlags -band $ATTACHED)
            Primaria   = [bool]($d.StateFlags -band $PRIMARIO)
            Ancho      = if ($tieneModo) { $dm.dmPelsWidth } else { 0 }
            Alto       = if ($tieneModo) { $dm.dmPelsHeight } else { 0 }
            Hz         = if ($tieneModo) { $dm.dmDisplayFrequency } else { 0 }
            Bits       = if ($tieneModo) { $dm.dmBitsPerPel } else { 32 }
            X          = if ($tieneModo) { $dm.dmPositionX } else { 0 }
            Y          = if ($tieneModo) { $dm.dmPositionY } else { 0 }
            Orient     = if ($tieneModo) { $dm.dmDisplayOrientation } else { 0 }
            Virtual    = ($d.DeviceString -match "Virtual|Parsec|SudoMaker|Sudovda|IddSample|Basic Display")
            # La pantalla que trae el portatil por spacedesk: es un monitor INVITADO.
            # No es "virtual" en el sentido de Sunshine (esa hay que quitarla); esta la
            # quiere Pau puesta, asi que se marca aparte. Adaptador: "spacedesk Graphics Adapter".
            Spacedesk  = ($d.DeviceString -match "spacedesk")
        }
    }
    return $lista
}

# El DeviceString de todos es "Generic PnP Monitor", que no distingue nada. El
# codigo del EDID (HPN3724, BNQ7F51, SAM0D1A...) si, y ademas Windows guarda su
# nombre comercial en Enum\DISPLAY: se pregunta ahi y se cachea.
$script:cacheNombres = @{}
function Nombre-Monitor($devId) {
    if ([string]::IsNullOrWhiteSpace($devId)) { return "(sin monitor)" }
    if ($script:cacheNombres.ContainsKey($devId)) { return $script:cacheNombres[$devId] }
    $trozos = $devId -split "\\"
    $codigo = if ($trozos.Count -ge 2) { $trozos[1] } else { $devId }
    $nombre = $codigo
    try {
        $inst = ($devId -replace "^MONITOR\\", "DISPLAY\")
        $pnp = Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Monitor'" -ErrorAction SilentlyContinue |
               Where-Object { $_.PNPDeviceID -like "DISPLAY\$codigo\*" } | Select-Object -First 1
        if ($pnp -and $pnp.Name -match "\(([^)]+)\)") { $nombre = $matches[1] }
    } catch { }
    $script:cacheNombres[$devId] = "$nombre [$codigo]"
    return $script:cacheNombres[$devId]
}

function Pintar-Pantallas($lista) {
    $t = ""
    foreach ($p in ($lista | Where-Object { $_.Activa -or $_.MonitorId -ne "" } | Sort-Object Salida)) {
        $marca = if ($p.Primaria) { "*" } elseif ($p.Activa) { " " } else { "-" }
        $modo  = if ($p.Activa) { "{0}x{1}@{2}Hz en ({3},{4})" -f $p.Ancho, $p.Alto, $p.Hz, $p.X, $p.Y } else { "APAGADA" }
        $virt  = if ($p.Spacedesk) { "  [spacedesk]" } elseif ($p.Virtual) { "  [virtual]" } else { "" }
        $t += ("{0} {1,-14} {2,-28} {3}{4}`r`n" -f $marca, $p.Salida, $p.Monitor, $modo, $virt)
    }
    $t += "`r`n(* = primaria, - = apagada)"
    return $t
}

# Deja preparado un cambio para esa salida. No se aplica hasta Aplicar-Todo.
function Preparar($salida, $ancho, $alto, $hz, $bits, $x, $y, $orient, $esPrimaria) {
    $dm = Nuevo-Devmode
    [void][Pant]::EnumDisplaySettings($salida, $ENUM_ACTUAL, [ref]$dm)
    $dm.dmSize              = [int16][System.Runtime.InteropServices.Marshal]::SizeOf([type][DEVMODE])
    $dm.dmDeviceName        = $salida
    $dm.dmPelsWidth         = $ancho
    $dm.dmPelsHeight        = $alto
    $dm.dmPositionX         = $x
    $dm.dmPositionY         = $y
    $dm.dmDisplayFrequency  = $hz
    $dm.dmBitsPerPel        = $bits
    $dm.dmDisplayOrientation= $orient
    $dm.dmFields = $DM_ANCHO -bor $DM_ALTO -bor $DM_POSICION -bor $DM_BITS -bor $DM_FRECUENCIA -bor $DM_ORIENTACION
    $flags = $CDS_REGISTRO -bor $CDS_SIN_APLICAR
    if ($esPrimaria) { $flags = $flags -bor $CDS_PRIMARIO }
    return [Pant]::ChangeDisplaySettingsEx($salida, [ref]$dm, [IntPtr]::Zero, $flags, [IntPtr]::Zero)
}

# Apagar = ancho y alto a 0. Es como se quita una pantalla del escritorio.
function Preparar-Apagado($salida) {
    $dm = Nuevo-Devmode
    $dm.dmDeviceName = $salida
    $dm.dmPelsWidth  = 0
    $dm.dmPelsHeight = 0
    $dm.dmPositionX  = 0
    $dm.dmPositionY  = 0
    $dm.dmFields = $DM_ANCHO -bor $DM_ALTO -bor $DM_POSICION
    return [Pant]::ChangeDisplaySettingsEx($salida, [ref]$dm, [IntPtr]::Zero, ($CDS_REGISTRO -bor $CDS_SIN_APLICAR), [IntPtr]::Zero)
}

function Aplicar-Todo { return [Pant]::Aplicar([IntPtr]::Zero, [IntPtr]::Zero, [IntPtr]::Zero, 0, [IntPtr]::Zero) }

function Nombre-Perfil($n) {
    if ([string]::IsNullOrWhiteSpace($n)) { $n = "bueno" }
    $n = ($n -replace '[^A-Za-z0-9_-]', '')
    if ($n -eq "") { $n = "bueno" }
    return Join-Path $PERFILES "$n.json"
}

function Guardar-Perfil($nombre, $silencioso) {
    $ruta = Nombre-Perfil $nombre
    $act = Leer-Pantallas | Where-Object { $_.Activa -and -not $_.Virtual }
    # La del portatil (spacedesk) SI se guarda en el perfil -asi se le devuelve su
    # sitio cuando esta puesta-, pero no cuenta para decidir si hay escritorio sano.
    $fisicas = @($act | Where-Object { -not $_.Spacedesk })
    if ($fisicas.Count -eq 0) {
        # Solo hay pantallas virtuales activas: guardar eso seria fosilizar el
        # estado roto, que es justo lo que este script viene a deshacer.
        throw "no hay ninguna pantalla FISICA activa ahora mismo: no guardo el perfil (seria guardar el estado roto)"
    }
    $perfil = [pscustomobject]@{
        guardado  = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
        pantallas = @($act | ForEach-Object {
            [pscustomobject]@{
                MonitorId = $_.MonitorId; Monitor = $_.Monitor; Salida = $_.Salida; Adaptador = $_.Adaptador
                Ancho = $_.Ancho; Alto = $_.Alto; Hz = $_.Hz; Bits = $_.Bits
                X = $_.X; Y = $_.Y; Orient = $_.Orient; Primaria = $_.Primaria
            }
        })
    }
    $perfil | ConvertTo-Json -Depth 5 | Set-Content -Path $ruta -Encoding UTF8
    if ($silencioso) { return "" }
    return "Perfil guardado en $ruta con $($perfil.pantallas.Count) pantalla(s):`r`n`r`n" + (Pintar-Pantallas $act)
}

function Restaurar-Perfil($nombre) {
    $ruta = Nombre-Perfil $nombre
    if (-not (Test-Path $ruta)) {
        throw "no existe el perfil '$ruta'. Primero: pantallas-pc.sh guardar (con las pantallas bien puestas)"
    }
    $perfil = Get-Content $ruta -Raw -Encoding UTF8 | ConvertFrom-Json
    $ahora  = Leer-Pantallas

    # Red de seguridad: antes de tocar nada, copia de como esta el escritorio.
    try { Guardar-Perfil "antes-de-restaurar" $true | Out-Null } catch { }

    $hechas = @(); $faltan = @(); $apagadas = @()

    # 1. Fuera las pantallas que no son del perfil (la virtual de Sunshine, si
    #    quedo puesta). Si no se quitan, el escritorio sigue descolocado aunque
    #    los monitores buenos vuelvan a su sitio.
    $usados = @($perfil.pantallas | ForEach-Object { $_.Salida })
    $usadosId = @($perfil.pantallas | ForEach-Object { $_.MonitorId } | Where-Object { $_ -ne "" })
    foreach ($p in $ahora) {
        # La pantalla del portatil por spacedesk va y viene con el portatil, asi que
        # no esta en todos los perfiles. Apagarla seria quitarle a Pau la pantalla de
        # la mesa cada vez que se cierra una sesion de Moonlight: se deja en paz.
        if ($p.Spacedesk) { continue }
        if ($p.Activa -and ($usados -notcontains $p.Salida) -and ($usadosId -notcontains $p.MonitorId)) {
            [void](Preparar-Apagado $p.Salida)
            $apagadas += "$($p.Salida) ($($p.Monitor))"
        }
    }

    # 2. Cada monitor del perfil, a su resolucion, su sitio y su rol.
    #    Se busca por MonitorId porque la salida \\.\DISPLAYn cambia de numero.
    foreach ($g in $perfil.pantallas) {
        # Primero por MonitorId, pero SOLO si senala a una unica salida: las
        # salidas apagadas se quedan con el id del ultimo monitor que tuvieron,
        # asi que un id repetido no identifica a nadie. Cuando pasa eso, manda
        # la salida guardada (\\.\DISPLAYn no se mueve al ir y venir la virtual).
        $porId = @($ahora | Where-Object { $_.MonitorId -ne "" -and $_.MonitorId -eq $g.MonitorId })
        $p = if ($porId.Count -eq 1) { $porId[0] } else { $null }
        if ($null -eq $p) { $p = $ahora | Where-Object { $_.Salida -eq $g.Salida } | Select-Object -First 1 }
        if ($null -ne $p -and $g.Adaptador -and $p.Adaptador -ne $g.Adaptador) {
            $faltan += "$($g.Monitor): $($g.Salida) ya no es de $($g.Adaptador) sino de $($p.Adaptador)"
            continue
        }
        if ($null -eq $p) { $faltan += "$($g.Monitor) ($($g.Salida))"; continue }
        $r = Preparar $p.Salida $g.Ancho $g.Alto $g.Hz $g.Bits $g.X $g.Y $g.Orient $g.Primaria
        if ($r -ne 0) { $faltan += "$($g.Monitor) (la tarjeta rechaza el modo, codigo $r)"; continue }
        $hechas += "$($g.Monitor) -> $($g.Ancho)x$($g.Alto)@$($g.Hz)Hz en ($($g.X),$($g.Y))" + $(if ($g.Primaria) { " [primaria]" } else { "" })
    }

    if ($hechas.Count -eq 0) { throw "ninguna pantalla del perfil esta conectada ahora mismo; no toco nada" }

    # 3. Y ahora de golpe: un solo parpadeo en vez de uno por monitor.
    $res = Aplicar-Todo
    if ($res -ne 0) { throw "Windows ha rechazado el cambio (codigo $res). El escritorio se queda como estaba." }
    Start-Sleep -Milliseconds 900

    $t = "Pantallas restauradas:`r`n"
    foreach ($h in $hechas)   { $t += "  OK   $h`r`n" }
    foreach ($a in $apagadas) { $t += "  FUERA $a`r`n" }
    foreach ($f in $faltan)   { $t += "  AVISO no la veo: $f`r`n" }
    $t += "`r`nComo queda:`r`n" + (Pintar-Pantallas (Leer-Pantallas | Where-Object { $_.Activa }))
    return $t
}

# --- Caminos de video (API moderna) -------------------------------------------
# Hace falta porque ChangeDisplaySettingsEx NO sabe encender una salida que
# Windows tiene fuera del escritorio: devuelve -1 haga lo que haga. Y el atajo
# SDC_TOPOLOGY_EXTEND devuelve 5 (acceso denegado) desde una tarea programada.
# La via que si funciona es leer TODOS los caminos, marcar como activo el del
# monitor que falta y pedirle a Windows que recalcule los modos el solo.
$QDC_TODOS       = 1
$CAMINO_ACTIVO   = 0x1          # DISPLAYCONFIG_PATH_ACTIVE
$MODO_INVALIDO   = [uint32]::MaxValue  # DISPLAYCONFIG_PATH_MODE_IDX_INVALID (0xffffffff
                                      # escrito en hexadecimal, PowerShell lo lee como -1)
$SDC_SUMINISTRADO= 0x20
$SDC_APLICAR     = 0x80
$SDC_PERMITIR    = 0x400        # SDC_ALLOW_CHANGES: que Windows elija los modos
$SDC_GUARDAR     = 0x200        # SDC_SAVE_TO_DATABASE

function Leer-Caminos {
    $nP = 0; $nM = 0
    $r = [Pant]::GetDisplayConfigBufferSizes($QDC_TODOS, [ref]$nP, [ref]$nM)
    if ($r -ne 0) { throw "GetDisplayConfigBufferSizes devolvio $r" }
    $paths = New-Object PATH_INFO[] $nP
    $modes = New-Object MODE_INFO[] $nM
    $r = [Pant]::QueryDisplayConfig($QDC_TODOS, [ref]$nP, $paths, [ref]$nM, $modes, [IntPtr]::Zero)
    if ($r -ne 0) { throw "QueryDisplayConfig devolvio $r" }
    $lista = @()
    for ($i = 0; $i -lt $nP; $i++) {
        $nombre = "(desconocido)"
        try {
            $h = New-Object DEVICE_INFO_HEADER
            $h.type = 2      # DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
            $h.size = [uint32][System.Runtime.InteropServices.Marshal]::SizeOf([type][TARGET_NAME])
            $h.adapterId = $paths[$i].target.adapterId
            $h.id = $paths[$i].target.id
            $tn = New-Object TARGET_NAME
            $tn.header = $h
            if ([Pant]::DisplayConfigGetDeviceInfo([ref]$tn) -eq 0 -and $tn.monitorFriendlyDeviceName) {
                $nombre = $tn.monitorFriendlyDeviceName
            }
        } catch { }
        $lista += [pscustomobject]@{
            Indice     = $i
            Nombre     = $nombre
            Activo     = [bool]($paths[$i].flags -band $CAMINO_ACTIVO)
            Disponible = $paths[$i].target.targetAvailable
            SourceId   = $paths[$i].source.id
            TargetId   = $paths[$i].target.id
        }
    }
    $script:ultimosPaths = $paths
    $script:ultimosModes = $modes
    $script:ultimoNP = $nP
    $script:ultimoNM = $nM
    return $lista
}

function Encender-Camino($nombreBuscado) {
    $caminos = Leer-Caminos
    $paths = $script:ultimosPaths
    $candidatos = @($caminos | Where-Object { -not $_.Activo -and $_.Disponible })
    if ($nombreBuscado) { $candidatos = @($candidatos | Where-Object { $_.Nombre -like "*$nombreBuscado*" }) }
    # Un mismo monitor asoma por varios caminos (uno por conector posible); con
    # encender el primero disponible basta, Windows descarta los demas.
    # Un mismo monitor (TargetId) asoma por varios caminos, uno por cada source
    # posible. Con encender uno basta; y el que ya esta activo por otro camino
    # no se toca.
    $yaActivos  = @($caminos | Where-Object { $_.Activo } | ForEach-Object { $_.TargetId })
    # Cada pantalla del escritorio necesita su PROPIO source: dos targets en el
    # mismo source es un clonado, y pedir eso por aqui devuelve 87 (parametro
    # invalido). Asi que solo valen los caminos con un source libre.
    $sourcesUsados = @($caminos | Where-Object { $_.Activo } | ForEach-Object { $_.SourceId })
    $yaVistos = @(); $elegidos = @()
    foreach ($c in ($candidatos | Sort-Object TargetId, SourceId)) {
        if ($yaActivos -contains $c.TargetId) { continue }
        if ($yaVistos -contains $c.TargetId) { continue }
        if ($sourcesUsados -contains $c.SourceId) { continue }
        $yaVistos += $c.TargetId; $sourcesUsados += $c.SourceId; $elegidos += $c
    }
    if ($elegidos.Count -eq 0) { return "no hay ningun monitor conectado y apagado que encender" }

    foreach ($c in $elegidos) {
        $pi = $paths[$c.Indice]
        $pi.flags = $pi.flags -bor $CAMINO_ACTIVO
        # Sin modo fijo: con SDC_ALLOW_CHANGES Windows le busca uno bueno.
        $src = $pi.source; $src.modeInfoIdx = $MODO_INVALIDO; $pi.source = $src
        $tgt = $pi.target; $tgt.modeInfoIdx = $MODO_INVALIDO; $pi.target = $tgt
        $paths[$c.Indice] = $pi
    }
    # Y TODOS los caminos que van a quedar activos tienen que soltar su indice de
    # modo: se aplica sin pasar tabla de modos (nMode=0), asi que un indice que
    # apunte a la tabla vieja es justo lo que Windows rechaza con un 87.
    for ($i = 0; $i -lt $script:ultimoNP; $i++) {
        if (($paths[$i].flags -band $CAMINO_ACTIVO) -eq 0) { continue }
        $pi = $paths[$i]
        $src = $pi.source; $src.modeInfoIdx = $MODO_INVALIDO; $pi.source = $src
        $tgt = $pi.target; $tgt.modeInfoIdx = $MODO_INVALIDO; $pi.target = $tgt
        $paths[$i] = $pi
    }
    # Se le pasan SOLO los caminos que deben quedar activos. Mandarle los ~400
    # que devuelve QDC_ALL_PATHS (casi todos conectores que no existen) es lo
    # que hacia que contestara 5 / 87 en vez de aplicar nada.
    $activos = @()
    for ($i = 0; $i -lt $script:ultimoNP; $i++) {
        if (($paths[$i].flags -band $CAMINO_ACTIVO) -ne 0) { $activos += $paths[$i] }
    }
    $n = [uint32]$activos.Count
    $intentos = @(
        @{ f = ($SDC_APLICAR -bor $SDC_SUMINISTRADO -bor $SDC_PERMITIR -bor $SDC_GUARDAR); d = "guardando en la base" },
        @{ f = ($SDC_APLICAR -bor $SDC_SUMINISTRADO -bor $SDC_PERMITIR);                   d = "sin guardar" },
        @{ f = ($SDC_APLICAR -bor $SDC_SUMINISTRADO);                                      d = "sin dejar recalcular" }
    )
    $r = -1; $detalle = @()
    foreach ($it in $intentos) {
        $r = [Pant]::SetDisplayConfig($n, $activos, 0, $null, $it.f)
        if ($r -eq 0) { break }
        $detalle += "$($it.d): $r"
    }
    if ($r -ne 0) { throw "SetDisplayConfig no acepto encender $(($elegidos | ForEach-Object { $_.Nombre }) -join ', ') [" + ($detalle -join "; ") + "]" }
    Start-Sleep -Seconds 2
    return "Encendido: " + (($elegidos | ForEach-Object { $_.Nombre }) -join ", ")
}

# --- La pantalla que trae el portatil ASUS por spacedesk ----------------------
# 17/10/2026. Pau: "quiero que siempre el ASUS sea monitor de mi escritorio".
# El portatil se conecta con el viewer de spacedesk y Windows anade un monitor
# de verdad ("spacedesk Graphics Adapter"). Esto lo pone donde Pau lo quiere
# -debajo del Samsung, o sea (-1920,1080)- y lo deja fijado en el perfil, para
# que la recolocacion de despues de Moonlight ya lo respete.
function Colocar-Spacedesk($arg) {
    $x = -1920; $y = 1080
    if ($arg -match "^\s*(-?\d+)[\s,]+(-?\d+)\s*$") { $x = [int]$matches[1]; $y = [int]$matches[2] }

    $sd = @(Leer-Pantallas | Where-Object { $_.Spacedesk -and $_.Activa })
    if ($sd.Count -eq 0) {
        $apagadas = @(Leer-Pantallas | Where-Object { $_.Spacedesk })
        if ($apagadas.Count -gt 0) { throw "la pantalla de spacedesk existe pero no esta en el escritorio: conecta el viewer en el portatil" }
        throw "no hay ninguna pantalla de spacedesk: el portatil no esta conectado (o falta reiniciar el PC tras instalar el driver)"
    }
    if ($sd.Count -gt 1) { throw "hay $($sd.Count) pantallas de spacedesk activas; esto solo sabe colocar una" }

    $p = $sd[0]
    $r = Preparar $p.Salida $p.Ancho $p.Alto $p.Hz $p.Bits $x $y $p.Orient $false
    if ($r -ne 0) { throw "la tarjeta rechaza colocar $($p.Salida) en ($x,$y): codigo $r" }
    $res = Aplicar-Todo
    if ($res -ne 0) { throw "Windows ha rechazado el cambio (codigo $res). Se queda como estaba." }
    Start-Sleep -Milliseconds 900

    # Y se fija en el perfil bueno, que es lo que restaura el vigia.
    $aviso = ""
    try { Guardar-Perfil "bueno" $true | Out-Null } catch { $aviso = "`r`n(OJO: no he podido guardar el perfil bueno: $_)" }

    return "Pantalla del portatil ($($p.Monitor), $($p.Ancho)x$($p.Alto)) colocada en ($x,$y) y fijada en el perfil bueno.`r`n`r`n" + (Pintar-Pantallas (Leer-Pantallas)) + $aviso
}

# --- Aqui empieza -------------------------------------------------------------
try {
    $linea = if (Test-Path $CMD) { (Get-Content $CMD -Raw -Encoding UTF8).Trim() } else { "ver" }
    if ($linea -eq "") { $linea = "ver" }
    $trozos = $linea -split "\s+", 2
    $orden  = $trozos[0].ToLower()
    $arg    = if ($trozos.Count -gt 1) { $trozos[1].Trim() } else { "" }

    $salida = switch ($orden) {
        "ver"       { "Pantallas del PC ahora mismo:`r`n`r`n" + (Pintar-Pantallas (Leer-Pantallas)) }
        "guardar"   { Guardar-Perfil $arg $false }
        "restaurar" { Restaurar-Perfil $arg }
        "spacedesk" { Colocar-Spacedesk $arg }
        "detalle"   {
            $t = "Datos crudos de cada salida:`r`n"
            foreach ($p in (Leer-Pantallas | Sort-Object Salida)) {
                $t += "$($p.Salida)  activa=$($p.Activa) prim=$($p.Primaria)  $($p.Ancho)x$($p.Alto)@$($p.Hz) ($($p.X),$($p.Y))`r`n"
                $t += "    adaptador : $($p.Adaptador)`r`n"
                $t += "    monitorId : $($p.MonitorId)`r`n"
            }
            $t
        }
        "extender"  {
            # Cuando Sunshine se lleva por delante una pantalla, esta sigue
            # conectada pero fuera del escritorio, y restaurar no puede darle
            # una resolucion a algo que Windows no tiene "encendido". Esto es el
            # equivalente a Win+P > Extender: la vuelve a meter, y Windows la
            # coloca donde la recuerda.
            # SDC_TOPOLOGY_EXTEND (0x4) | SDC_APPLY (0x80). Se pide ademas que
            # lo guarde en la base de topologias (0x200) para que aguante.
            $r = [Pant]::SetDisplayConfig(0, [IntPtr]::Zero, 0, [IntPtr]::Zero, (0x4 -bor 0x80))
            $aviso = if ($r -eq 0) { "" } else { "(SetDisplayConfig devolvio $r; pruebo tambien DisplaySwitch)`r`n" }
            if ($r -ne 0) {
                Start-Process "$env:WINDIR\System32\DisplaySwitch.exe" -ArgumentList "/extend" -Wait
            }
            Start-Sleep -Seconds 3
            $aviso + "Pantallas extendidas. Como queda:`r`n`r`n" + (Pintar-Pantallas (Leer-Pantallas))
        }
        "encender"  {
            # Para el caso que DisplaySwitch /extend no arregla: la pantalla
            # sigue conectada (WmiMonitorID la ve) pero Windows la ha sacado del
            # escritorio, y a algo apagado no se le puede poner una resolucion.
            # Se le da un modo y una posicion y vuelve a entrar.
            # Uso: encender [salida] [anchoxalto@hz] [xN] ; sin argumentos,
            # enciende toda salida fisica apagada a la derecha del escritorio.
            $hecho = Encender-Camino $arg
            $hecho + "`r`n`r`nComo queda:`r`n" + (Pintar-Pantallas (Leer-Pantallas))
        }
        "encender-crudo" {
            # Plan B, para cuando SetDisplayConfig contesta 5. Encender una
            # salida apagada con ChangeDisplaySettingsEx es delicado: sus modos
            # no se pueden validar mientras esta fuera del escritorio, asi que
            # pedir frecuencia o profundidad de color hace fallar la llamada.
            # Se prueban de menos a mas exigente y se dice cual entro.
            $piezas = $arg -split "\s+" | Where-Object { $_ -ne "" }
            $pedida = ($piezas | Where-Object { $_ -match "DISPLAY" } | Select-Object -First 1)
            $modo   = ($piezas | Where-Object { $_ -match "^\d+x\d+" } | Select-Object -First 1)
            $ancho = 1920; $alto = 1080; $hz = 60
            if ($modo -match "^(\d+)x(\d+)(@(\d+))?$") {
                $ancho = [int]$matches[1]; $alto = [int]$matches[2]
                if ($matches[4]) { $hz = [int]$matches[4] }
            }
            $todas = Leer-Pantallas
            $borde = 0
            foreach ($a in ($todas | Where-Object { $_.Activa })) { if (($a.X + $a.Ancho) -gt $borde) { $borde = $a.X + $a.Ancho } }
            $candidatas = @($todas | Where-Object { -not $_.Activa -and -not $_.Virtual })
            if ($pedida) { $candidatas = @($candidatas | Where-Object { $_.Salida -like "*$pedida*" }) }
            if ($candidatas.Count -eq 0) { "no hay ninguna salida fisica apagada que encender" }
            else {
                $t = ""; $logrado = $false
                foreach ($c in $candidatas) {
                    if ($logrado) { break }
                    foreach ($intento in @("solo tamano y sitio", "con color", "con color y frecuencia")) {
                        $dm = Nuevo-Devmode
                        $dm.dmDeviceName = $c.Salida
                        $dm.dmPelsWidth  = $ancho
                        $dm.dmPelsHeight = $alto
                        $dm.dmPositionX  = $borde
                        $dm.dmPositionY  = 0
                        $campos = $DM_ANCHO -bor $DM_ALTO -bor $DM_POSICION
                        if ($intento -ne "solo tamano y sitio") { $dm.dmBitsPerPel = 32; $campos = $campos -bor $DM_BITS }
                        if ($intento -eq "con color y frecuencia") { $dm.dmDisplayFrequency = $hz; $campos = $campos -bor $DM_FRECUENCIA }
                        $dm.dmFields = $campos
                        $r = [Pant]::ChangeDisplaySettingsEx($c.Salida, [ref]$dm, [IntPtr]::Zero, ($CDS_REGISTRO -bor $CDS_SIN_APLICAR), [IntPtr]::Zero)
                        $t += "  $($c.Salida) [$intento] -> $r`r`n"
                        if ($r -eq 0) {
                            $ap = Aplicar-Todo
                            $t += "  aplicar -> $ap`r`n"
                            if ($ap -eq 0) { $logrado = $true; break }
                        }
                    }
                }
                Start-Sleep -Milliseconds 1200
                $t + "`r`nComo queda:`r`n" + (Pintar-Pantallas (Leer-Pantallas))
            }
        }
        "perfiles"  {
            $f = Get-ChildItem $PERFILES -Filter *.json -ErrorAction SilentlyContinue
            if (-not $f) { "no hay ningun perfil guardado todavia" }
            else { "Perfiles:`r`n" + (($f | ForEach-Object { "  " + $_.BaseName + "   (" + $_.LastWriteTime + ")" }) -join "`r`n") }
        }
        default     { "ERROR: no entiendo la orden '$orden' (ver | guardar | restaurar | perfiles)" }
    }
    Set-Content -Path $OUT -Value $salida -Encoding UTF8
} catch {
    Set-Content -Path $OUT -Value ("ERROR: " + $_.Exception.Message) -Encoding UTF8
}
Add-Content -Path $LOG -Value ("[" + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + "] " + $linea) -Encoding UTF8
