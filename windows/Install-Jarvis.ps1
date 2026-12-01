<#
    Install-Jarvis.ps1 — Preparación del PC Windows para control remoto desde Jarvis.

    EJECUTAR UNA SOLA VEZ, COMO ADMINISTRADOR:
        powershell -ExecutionPolicy Bypass -File .\Install-Jarvis.ps1 `
            -ServerIP 192.0.2.10 -PubKey (Get-Content .\jarvis_pc.pub)

    Deja el equipo con:
      1. OpenSSH Server activo  -> control nativo desde el servidor Debian
      2. Wake-on-LAN habilitado -> encendido remoto fiable
      3. Inicio rápido desactivado -> sin esto, WoL falla tras "apagar"
      4. Tarea programada al iniciar sesión -> Chrome con OpenClaw en marcha
#>

#Requires -RunAsAdministrator
param(
    [Parameter(Mandatory)][string]$ServerIP,   # IP LAN del servidor Debian
    [Parameter(Mandatory)][string]$PubKey      # clave publica SSH del servidor (jarvis_pc.pub)
)

$ErrorActionPreference = 'Stop'
$JarvisDir = 'C:\Jarvis'

function Paso($n, $texto) { Write-Host "`n[$n] $texto" -ForegroundColor Cyan }

New-Item -ItemType Directory -Force -Path $JarvisDir | Out-Null

# --------------------------------------------------------------------------- #
Paso 1 'Instalando y arrancando OpenSSH Server'
# --------------------------------------------------------------------------- #
$ssh = Get-WindowsCapability -Online -Name 'OpenSSH.Server*'
if ($ssh.State -ne 'Installed') {
    Add-WindowsCapability -Online -Name $ssh.Name | Out-Null
    Write-Host '    OpenSSH Server instalado.'
} else {
    Write-Host '    Ya estaba instalado.'
}

Set-Service -Name sshd -StartupType Automatic
Start-Service sshd

if (-not (Get-NetFirewallRule -Name 'Jarvis-SSH' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name 'Jarvis-SSH' -DisplayName 'Jarvis SSH (servidor Debian)' `
        -Enabled True -Direction Inbound -Protocol TCP -LocalPort 22 `
        -Action Allow -RemoteAddress $ServerIP | Out-Null
    Write-Host "    Regla de firewall creada (solo desde $ServerIP)."
}

# --------------------------------------------------------------------------- #
Paso 2 'Autorizando la clave pública del servidor'
# --------------------------------------------------------------------------- #
# Si el usuario es administrador, OpenSSH en Windows IGNORA ~/.ssh/authorized_keys
# y solo lee este fichero. Es el fallo más habitual al automatizar Windows.
$adminKeys = 'C:\ProgramData\ssh\administrators_authorized_keys'
$userKeys  = "$env:USERPROFILE\.ssh\authorized_keys"

foreach ($f in @($adminKeys, $userKeys)) {
    $dir = Split-Path $f
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    if (-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch $PubKey -Quiet)) {
        Add-Content -Path $f -Value $PubKey
    }
}

# Permisos exigidos por OpenSSH: solo SYSTEM y Administradores.
icacls $adminKeys /inheritance:r /grant 'SYSTEM:F' /grant 'BUILTIN\Administrators:F' | Out-Null
Write-Host '    Clave autorizada y permisos ajustados.'

# --------------------------------------------------------------------------- #
Paso 3 'Habilitando Wake-on-LAN en la tarjeta de red'
# --------------------------------------------------------------------------- #
$nic = Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and -not $_.Virtual } | Select-Object -First 1
if ($nic) {
    Write-Host "    Adaptador: $($nic.Name)  MAC: $($nic.MacAddress)"

    # Que Windows no apague la NIC al suspender, y que despierte con magic packet.
    $pm = Get-NetAdapterPowerManagement -Name $nic.Name
    $pm.AllowComputerToTurnOffDevice = 'Disabled'
    $pm.WakeOnMagicPacket            = 'Enabled'
    $pm.DeviceSleepOnDisconnect      = 'Disabled'
    Set-NetAdapterPowerManagement -InputObject $pm

    # Algunos drivers Realtek/Intel solo respetan la propiedad avanzada del driver.
    foreach ($prop in @('Wake on Magic Packet', 'Wake on pattern match', 'WOL & Shutdown Link Speed')) {
        $adv = Get-NetAdapterAdvancedProperty -Name $nic.Name -DisplayName $prop -ErrorAction SilentlyContinue
        if ($adv) {
            $val = if ($prop -like 'WOL*') { '10 Mbps First' } else { 'Enabled' }
            Set-NetAdapterAdvancedProperty -Name $nic.Name -DisplayName $prop -DisplayValue $val -ErrorAction SilentlyContinue
        }
    }
    Write-Host '    Wake-on-LAN habilitado.'
} else {
    Write-Warning '    No se encontró adaptador de red físico activo.'
}

# --------------------------------------------------------------------------- #
Paso 4 'Desactivando Inicio rápido (imprescindible para WoL tras apagado)'
# --------------------------------------------------------------------------- #
# Con Fast Startup activo Windows hiberna en vez de apagar y la NIC queda muerta.
Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' `
    -Name 'HiberbootEnabled' -Value 0 -Type DWord
Write-Host '    Inicio rápido desactivado.'

# --------------------------------------------------------------------------- #
Paso 5 'Registrando la tarea de arranque de Jarvis'
# --------------------------------------------------------------------------- #
$startupScript = Join-Path $JarvisDir 'Jarvis-Startup.ps1'
if (-not (Test-Path $startupScript)) {
    Write-Warning "    Falta $startupScript. Cópialo antes de que la tarea sirva de algo."
}

$action  = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$startupScript`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$set     = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit 0

Register-ScheduledTask -TaskName 'Jarvis-Startup' -Action $action -Trigger $trigger `
    -Settings $set -RunLevel Highest -Force | Out-Null
Write-Host '    Tarea "Jarvis-Startup" registrada al inicio de sesión.'

# --------------------------------------------------------------------------- #
Write-Host "`n=== Instalación completada ===" -ForegroundColor Green
Write-Host "MAC de este equipo: $($nic.MacAddress)  <- debe coincidir con PC_MAC en config.env"
Write-Host 'Apaga el equipo y prueba desde Debian:  ~/jarvis-control/bin/wake-pc.sh'
