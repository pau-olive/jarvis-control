<#
    Jarvis-Startup.ps1 - Se ejecuta al iniciar sesion en Windows (y al volver
    de una suspension, que dispara el mismo disparador de inicio de sesion).

    Espera a que haya red y deja a Chrome abierto CON la extension de OpenClaw.

    13/09/2026: antes lanzaba Chrome por su cuenta con el perfil 'Default' y sin
    el flag --disable-features=DisableLoadExtensionCommandLineSwitch, asi que
    tras cada suspension Chrome volvia en el perfil equivocado y SIN extension:
    Jarvis se quedaba ciego y no habia forma de saber por que. Ahora no duplica
    la lista de flags: llama a C:\Jarvis\abrir-chrome.ps1, que es el UNICO sitio
    donde vive la forma correcta de abrir el Chrome de Pau.
#>

$ErrorActionPreference = 'Continue'

$ServerIP = if ($env:JARVIS_SERVER_IP) { $env:JARVIS_SERVER_IP } else { '192.0.2.10' }
$LogFile  = 'C:\Jarvis\startup.log'
$Abrir    = 'C:\Jarvis\abrir-chrome.ps1'

function Log($msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -Path $LogFile -Value $line
    Write-Host $line
}

New-Item -ItemType Directory -Force -Path (Split-Path $LogFile) | Out-Null
Log '--- Arranque de Jarvis ---'

# --------------------------------------------------------------------------- #
# 1. Esperar a que la red este realmente lista (tras WoL puede tardar).
# --------------------------------------------------------------------------- #
$ready = $false
foreach ($i in 1..30) {
    if (Test-Connection -ComputerName $ServerIP -Count 1 -Quiet -ErrorAction SilentlyContinue) {
        $ready = $true
        Log "Red disponible tras $i intento(s)."
        break
    }
    Start-Sleep -Seconds 2
}
if (-not $ready) { Log 'AVISO: no se alcanza el servidor Debian. Se continua igualmente.' }

# --------------------------------------------------------------------------- #
# 2. Chrome, con la extension. Si ya hay un Chrome abierto SIN extension (por
#    ejemplo porque lo abrio Pau a mano), no se le cierra nada por la cara: solo
#    se anota, y quien decide cerrarlo y relanzarlo es el servidor.
# --------------------------------------------------------------------------- #
$chrome = @(Get-Process chrome -ErrorAction SilentlyContinue)
if ($chrome.Count -eq 0) {
    if (Test-Path $Abrir) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Abrir
        Log 'Chrome lanzado con abrir-chrome.ps1 (perfil de Pau + extension).'
    } else {
        Log "ERROR: no encuentro $Abrir"
    }
} else {
    $cmd = (Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" | Select-Object -First 1).CommandLine
    if ($cmd -notlike '*load-extension*') {
        Log 'AVISO: Chrome ya estaba abierto SIN la extension (Jarvis no podra conducirlo).'
    } else {
        Log 'Chrome ya estaba abierto con la extension.'
    }
}

# --------------------------------------------------------------------------- #
# 3. Avisar al servidor de que el equipo esta listo.
# --------------------------------------------------------------------------- #
try {
    Invoke-RestMethod -Uri "http://${ServerIP}:18789/health" -TimeoutSec 8 -ErrorAction Stop | Out-Null
    Log 'Gateway de OpenClaw responde.'
} catch {
    Log "No se pudo contactar con el gateway: $($_.Exception.Message)"
}

Log 'Arranque completado.'
