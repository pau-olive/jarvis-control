<#
    Enrolar-Evento.ps1  —  Da a Jarvis (el servidor de casa) control total de ESTE PC.

    QUE HACE, en una sola pasada y como ADMINISTRADOR:
      1. Instala y arranca OpenSSH (servidor y cliente).
      2. Autoriza la clave publica del servidor de casa  -> Jarvis puede entrar y
         ejecutar PowerShell como administrador (manejar todo el sistema).
      3. Deja este PC MARCANDO a casa por un tunel inverso SSH cifrado
         (servidor de casa, puerto SSH publico) que publica el SSH de este PC en el servidor.
         Funciona en CUALQUIER red (wifi del recinto, 4G, NAT): no hace falta IP
         fija ni abrir puertos en el router.
      4. Registra una tarea que mantiene ese tunel abierto y lo reconecta solo,
         tambien tras reiniciar, antes incluso de iniciar sesion.

    COMO SE USA (PowerShell COMO ADMINISTRADOR, en la carpeta del script):
        powershell -ExecutionPolicy Bypass -File .\Enrolar-Evento.ps1 `
            -ServerHost servidor.example.com -ServerUser jarvis `
            -ControlPub (Get-Content .\jarvis_pc.pub) -DialinKeyFile .\jarvis_evento

    PARA DESHACERLO del todo:
        powershell -ExecutionPolicy Bypass -File .\Enrolar-Evento.ps1 -Quitar

    Nota de seguridad: la clave de marcado que lleva dentro esta RESTRINGIDA en el
    servidor a abrir solo este tunel (puerto 2263) y nada mas; no da acceso a leer
    ni ejecutar nada en el servidor de casa.
#>
#Requires -RunAsAdministrator
param(
    [switch]$Quitar,
    [string]$ServerHost   = $env:JARVIS_SERVER_HOST,     # p. ej. servidor.example.com
    [int]   $ServerPort   = 222,
    [string]$ServerUser   = $env:JARVIS_SERVER_USER,     # usuario del servidor de casa
    [string]$ControlPub   = $env:JARVIS_CONTROL_PUB,     # clave PUBLICA de control del servidor
    [string]$DialinKeyFile = ''                          # clave PRIVADA de marcado (restringida al tunel)
)

$ErrorActionPreference = 'Stop'

# --- Datos fijos ----------------------------------------------------------------
$PortList    = @(2263) + (2270..2279) + (2282..2289)  # el PC coge el primero libre
$LocalSsh    = 22             # sshd de este PC
$JarvisDir   = 'C:\Jarvis'
$SshDir      = Join-Path $JarvisDir 'ssh'
$KeyFile     = Join-Path $SshDir 'jarvis_evento'
$KnownHosts  = Join-Path $SshDir 'known_hosts'
$Launcher    = Join-Path $JarvisDir 'tunel-evento.ps1'
$TaskName    = 'Jarvis-Tunel-Evento'


# Clave PRIVADA de marcado (este PC la usa para llamar a casa; restringida al tunel)
$DialinPriv = if ($DialinKeyFile) { Get-Content -Raw $DialinKeyFile } else { '' }
if (-not $Quitar -and (-not $ServerHost -or -not $ServerUser -or -not $ControlPub -or -not $DialinPriv)) {
    throw 'Faltan datos: -ServerHost, -ServerUser, -ControlPub y -DialinKeyFile (ver README).'
}

function Paso($n,$t){ Write-Host "`n[$n] $t" -ForegroundColor Cyan }
# Permisos SOLO SYSTEM + Administradores, por SID (vale en Windows en cualquier
# idioma; con nombres en ingles fallaba en Windows en espanol y OpenSSH rechazaba
# la clave por "permisos demasiado abiertos"). *S-1-5-18=SYSTEM  *S-1-5-32-544=Administradores
function Perms-SoloAdmin($f){ icacls $f /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null }

# ------------------------------------------------------------------ DESINSTALAR
if ($Quitar) {
    Write-Host 'Quitando el enrolamiento de Jarvis...' -ForegroundColor Yellow
    # 1) Parar y borrar la tarea del tunel (esto ya corta el acceso: sin tunel,
    #    el servidor no llega a este PC).
    schtasks /end /tn $TaskName 2>$null | Out-Null
    schtasks /delete /tn $TaskName /f 2>$null | Out-Null
    # 2) Matar SOLO el ssh del tunel de evento (por su clave de marcado), NO otros
    #    ssh de la maquina. Usamos CommandLine via CIM (Get-Process no lo trae).
    Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" -EA SilentlyContinue |
        Where-Object { $_.CommandLine -like "*jarvis_evento*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
    # 3) Borrar la clave de marcado y el lanzador.
    Remove-Item -Recurse -Force $SshDir, $Launcher -ErrorAction SilentlyContinue
    # OJO: NO tocamos authorized_keys. La clave de control se deja (es inofensiva
    # sin tunel, y borrarla por el comentario podria tumbar OTRO acceso que use la
    # misma clave). Para revocarla del todo, quita a mano la linea
    # 'jarvis-control@servidor-debian' de C:\ProgramData\ssh\administrators_authorized_keys.
    Write-Host 'Hecho: tunel y clave de marcado eliminados. (OpenSSH y la clave de control se dejan.)' -ForegroundColor Green
    return
}

$RealUser = $env:USERNAME
$Equipo   = $env:COMPUTERNAME
New-Item -ItemType Directory -Force -Path $JarvisDir,$SshDir | Out-Null

# Carpeta donde esta este script (para encontrar el OpenSSH que viaja al lado).
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BundleDir = Join-Path $ScriptDir 'OpenSSH-Win64'

# ------------------------------------------------------------------ 1. OpenSSH
# PREPARADO PARA POCA RED: si el PC ya tiene OpenSSH, no se descarga nada. Si NO
# lo tiene, se instala desde la carpeta OpenSSH-Win64 que viaja junto al script
# (sin internet). Windows Update solo como ultimisimo recurso.
Paso 1 'OpenSSH (servidor y cliente)'
$sshdOk   = [bool](Get-Service sshd -ErrorAction SilentlyContinue)
$clientOk = [bool](Get-Command ssh.exe -ErrorAction SilentlyContinue)
$SshExe   = 'ssh.exe'
if ($sshdOk -and $clientOk) {
    Write-Host '    Ya estaba OpenSSH: no instalo nada.'
    $SshExe = (Get-Command ssh.exe).Source
} elseif (Test-Path (Join-Path $BundleDir 'sshd.exe')) {
    Write-Host '    Instalando OpenSSH desde la carpeta (sin internet)...'
    $dest = Join-Path $env:ProgramFiles 'OpenSSH'
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item (Join-Path $BundleDir '*') $dest -Recurse -Force
    try { & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dest 'install-sshd.ps1') | Out-Null } catch {}
    $SshExe = Join-Path $dest 'ssh.exe'
    # que ssh.exe este en el PATH del sistema
    $mp = [Environment]::GetEnvironmentVariable('Path','Machine')
    if ($mp -notlike "*$dest*") { [Environment]::SetEnvironmentVariable('Path',"$mp;$dest",'Machine') }
    Write-Host "    OpenSSH instalado en $dest"
} else {
    Write-Host '    Sin carpeta OpenSSH-Win64; intento por Windows Update (necesita red)...'
    foreach ($cap in 'OpenSSH.Server','OpenSSH.Client') {
        $c = Get-WindowsCapability -Online -Name "$cap*"
        if ($c.State -ne 'Installed') {
            $j = Start-Job { param($n) Add-WindowsCapability -Online -Name $n } -ArgumentList $c.Name
            if (Wait-Job $j -Timeout 120) { Receive-Job $j | Out-Null; Write-Host "    $cap instalado." }
            else { Stop-Job $j; Write-Warning "    Red demasiado lenta para $cap." }
            Remove-Job $j -Force -ErrorAction SilentlyContinue
        }
    }
    if (Get-Command ssh.exe -ErrorAction SilentlyContinue) { $SshExe = (Get-Command ssh.exe).Source }
}
if (Get-Service sshd -ErrorAction SilentlyContinue) {
    Set-Service -Name sshd -StartupType Automatic
    Start-Service sshd -ErrorAction SilentlyContinue
    if (-not (Get-NetFirewallRule -Name 'Jarvis-SSH-In' -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -Name 'Jarvis-SSH-In' -DisplayName 'Jarvis SSH' -Enabled True `
            -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow -ErrorAction SilentlyContinue | Out-Null
    }
} else {
    Write-Warning '    No hay servicio sshd; sin el no puedo entrar.'
}

# ------------------------------------------------------------- 2. Autorizar control
Paso 2 'Autorizando a Jarvis a entrar en este PC'
$admKeys  = 'C:\ProgramData\ssh\administrators_authorized_keys'
$userKeys = "$env:USERPROFILE\.ssh\authorized_keys"
foreach ($f in @($admKeys,$userKeys)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $f) | Out-Null
    if (-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch $ControlPub -Quiet)) { Add-Content -Path $f -Value $ControlPub }
}
Perms-SoloAdmin $admKeys
Write-Host '    Clave de control autorizada.'

# ------------------------------------------------------------- 3. Clave de marcado
Paso 3 'Guardando la clave de marcado (llamar a casa)'
# -NoNewline + \n unix: OpenSSH es quisquilloso con los CRLF en la clave.
# OpenSSH exige: saltos LF (no CRLF) y un salto de linea FINAL; sin el, "invalid format".
[IO.File]::WriteAllText($KeyFile, (($DialinPriv -replace "`r`n","`n").Trim() + "`n"))
Perms-SoloAdmin $KeyFile
# known_hosts de confianza al primer contacto (TOFU); evita el prompt interactivo.
if (-not (Test-Path $KnownHosts)) { New-Item -ItemType File -Force -Path $KnownHosts | Out-Null }
Perms-SoloAdmin $KnownHosts

# ------------------------------------------------------------- 4. Lanzador del tunel
Paso 4 'Creando el lanzador del tunel'
# Plantilla sin expansion (@'..'@); luego sustituimos los @@TOKENS@@. Asi no hay
# que escapar cada $ de PowerShell.
$launcherBody = @'
# Mantiene abierto el tunel inverso a casa. Prueba puertos hasta encontrar uno
# libre en el servidor (asi pueden convivir varios PC del evento). Reconecta solo.
$ErrorActionPreference = 'Continue'
$key    = '@@KEY@@'
$kh     = '@@KH@@'
$equipo = '@@EQUIPO@@'
$user   = '@@USER@@'
$ports  = @(@@PORTS@@)
$local  = @@LOCAL@@
$sshexe = '@@SSHEXE@@'
while ($true) {
  foreach ($p in $ports) {
    $ident = "$equipo $user $p"
    $a = @('-i',$key,'-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=accept-new',
           '-o',"UserKnownHostsFile=$kh",'-o','ExitOnForwardFailure=yes','-o','BatchMode=yes',
           '-o','ServerAliveInterval=30','-o','ServerAliveCountMax=3',
           '-R',("127.0.0.1:{0}:127.0.0.1:{1}" -f $p,$local),
           '-p','@@SRVPORT@@','@@TARGET@@',$ident)
    # Llamada directa (vale en sesion 0, donde corre la tarea): si el puerto esta
    # ocupado o el reenvio falla, ssh sale enseguida y probamos el siguiente; si
    # conecta, ssh BLOQUEA aqui y mantiene el tunel hasta que se caiga.
    & $sshexe @a 2>$null
  }
  Start-Sleep -Seconds 15
}
'@
$launcherBody = $launcherBody.
  Replace('@@KEY@@',$KeyFile).Replace('@@KH@@',$KnownHosts).
  Replace('@@EQUIPO@@',$Equipo).Replace('@@USER@@',$RealUser).
  Replace('@@PORTS@@',($PortList -join ',')).Replace('@@LOCAL@@',"$LocalSsh").
  Replace('@@SRVPORT@@',"$ServerPort").Replace('@@TARGET@@',"$ServerUser@$ServerHost").
  Replace('@@SSHEXE@@',$SshExe)
Set-Content -Path $Launcher -Value $launcherBody -Encoding UTF8
Write-Host "    $Launcher"

# ------------------------------------------------------------- 5. Tarea programada
Paso 5 'Registrando la tarea que mantiene el tunel'
$action  = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Launcher`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$set     = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit 0 -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$princ   = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $set -Principal $princ -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host '    Tarea registrada y arrancada.'

# ------------------------------------------------------------- Resumen + prueba
Start-Sleep -Seconds 6
Write-Host "`n=== Enrolado ===" -ForegroundColor Green
Write-Host "  Equipo : $Equipo"
Write-Host "  Usuario: $RealUser"
Write-Host "  Tunel  : coge un puerto libre del rango en el servidor  (clave de control: jarvis_pc)"
$up = Get-NetTCPConnection -State Established -RemotePort $ServerPort -ErrorAction SilentlyContinue | Where-Object { $_.RemoteAddress -ne '127.0.0.1' }
if ($up) { Write-Host "  Estado : TUNEL ARRIBA (conectado a casa)." -ForegroundColor Green }
else     { Write-Host "  Estado : aun conectando... (se reintenta solo; revisa que haya internet)." -ForegroundColor Yellow }
Write-Host "`nDesde el servidor, Jarvis ya puede:  ~/jarvis-control/bin/evento-ctl.sh status"
