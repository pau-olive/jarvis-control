<#
  Jarvis-CDP-Vigia.ps1 - Camino CDP del navegador de Jarvis EN EL PORTATIL.

  17/09/2026. POR QUE EXISTE. En el portatil Jarvis dependia de la extension de
  OpenClaw en el Chrome de Pau, instalada "por politica" (ExtensionInstallForcelist
  en HKCU con un updates.xml local). Chrome en un Windows que NO esta unido a
  dominio ni gestionado IGNORA las extensiones forzadas que no vienen de la Chrome
  Web Store, asi que la extension nunca llego a instalarse en ningun perfil: el
  relay 18899 escuchaba pero nadie se conectaba ("extension is not connected").

  Igual que en el PC de casa (14/09, 0 fallos): un Chrome PROPIO de Jarvis
  (C:\Jarvis\chrome-jarvis, CDP en 127.0.0.1:19222) + un tunel para que el gateway
  de la WSL lo vea. La WSL esta en NAT: desde Linux no se llega al 127.0.0.1 de
  Windows, pero Windows si llega al sshd de la WSL (127.0.0.1:2222), asi que el
  tunel lo abre Windows: ssh.exe -R 19222 -> publica el CDP en el 127.0.0.1:19222
  de la WSL. La clave (jarvis_cdp) solo puede abrir ESE puerto (authorized_keys
  con restrict + permitlisten).

  Bucle cada 15 s: Chrome de Jarvis vivo (Jarvis-ChromeCDP.ps1) + ssh.exe vivo.
  Un solo vigia a la vez (mutex). Lo lanza jarvis-portatil-cdp.service desde la
  WSL si ve el puerto caido. NO toca el Chrome de Pau.
#>
$ErrorActionPreference = 'Continue'
$Dir  = 'C:\Jarvis\cdp'
$Log  = "$Dir\vigia.log"
$Ssh  = "$env:SystemRoot\System32\OpenSSH\ssh.exe"

function Log($m) {
  try {
    if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 512KB) { Move-Item $Log "$Log.1" -Force }
    Add-Content -Path $Log -Value ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m)
  } catch {}
}

$mutex = New-Object System.Threading.Mutex($false, 'Local\JarvisCDPVigia')
if (-not $mutex.WaitOne(0)) { exit 0 }

function TunelProcs { @(Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" -EA SilentlyContinue | Where-Object { $_.CommandLine -like '*jarvis_cdp*' }) }

# Arranque limpio: un ssh.exe de un vigia anterior podria tener el puerto cogido.
TunelProcs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
Log 'vigia arrancado'
$tunel = $null
try {
  while ($true) {
    & "$Dir\Jarvis-ChromeCDP.ps1" | Out-Null
    if (-not $tunel -or $tunel.HasExited) {
      if ($tunel) { Log "tunel caido (salida $($tunel.ExitCode)); lo reabro" }
      TunelProcs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
      $a = @('-N', '-i', "$Dir\jarvis_cdp", '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
             '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3',
             '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new',
             '-o', "UserKnownHostsFile=$Dir\known_hosts",
             '-R', '127.0.0.1:19222:127.0.0.1:19222', '-p', '2222', 'root@127.0.0.1')
      $tunel = Start-Process -FilePath $Ssh -ArgumentList $a -WindowStyle Hidden -PassThru `
                 -RedirectStandardError "$Dir\tunel-err.log"
    }
    Start-Sleep -Seconds 15
  }
} finally { $mutex.ReleaseMutex() }
