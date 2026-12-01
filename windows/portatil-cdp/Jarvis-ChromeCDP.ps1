<#
  Jarvis-ChromeCDP.ps1 - Mantiene vivo el CHROME DE JARVIS (camino CDP).

  14/09/2026. POR QUE EXISTE. Jarvis conducia el Chrome de Pau por la extension
  MV3 de OpenClaw. Esa via depende de un service worker que Chrome duerme, mata y
  relanza a su antojo, de un emparejamiento que Chrome borra al reiniciar, y de
  que haya UNA sola copia conectada (dos perfiles con la extension se echan el
  uno al otro del relay cada segundo). Se "arreglo" muchas veces y siempre volvia.

  Este Chrome es otro proceso, con su propia carpeta de perfil, y se habla con
  el por el protocolo DevTools (CDP) en 127.0.0.1:19222. No hay service worker,
  ni emparejamiento, ni extension: si el proceso esta vivo, responde. El servidor
  llega al puerto por un tunel SSH (jarvis-pc-cdp.service).

  NO toca el Chrome de Pau: solo mira y, si hace falta, mata procesos cuya linea
  de ordenes lleve la carpeta de ESTE perfil.

  Lo lanza la tarea Jarvis-ChromeCDP (al iniciar sesion, al volver de suspension,
  cada 3 minutos, y a demanda desde el servidor). Si ya responde, sale en 0,1 s.
#>
param([switch]$Reiniciar)
$ErrorActionPreference = 'Continue'
$Puerto = 19222
$Perfil = 'C:\Jarvis\chrome-jarvis'
$Log    = 'C:\Jarvis\cdp\chrome-cdp.log'

function Log($m) {
  try {
    if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 512KB) { Move-Item $Log "$Log.1" -Force }
    Add-Content -Path $Log -Value ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m)
  } catch {}
}
function Vivo {
  try {
    $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Puerto/json/version" -TimeoutSec 4 -ErrorAction Stop
    return [bool]$r.webSocketDebuggerUrl
  } catch { return $false }
}
function Mios { @(Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" -EA SilentlyContinue | Where-Object { $_.CommandLine -like "*$Perfil*" }) }

if (-not $Reiniciar -and (Vivo)) { exit 0 }

# Un solo lanzador a la vez (la tarea periodica y la llamada del servidor pueden coincidir).
$mutex = New-Object System.Threading.Mutex($false, 'Local\JarvisChromeCDP')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
  $procs = Mios
  if ($procs.Count -gt 0 -and -not $Reiniciar) {
    # Hay proceso pero no contesta: puede estar arrancando (o actualizandose). Margen.
    foreach ($i in 1..8) { Start-Sleep -Seconds 1; if (Vivo) { exit 0 } }
  }
  $procs = Mios
  if ($procs.Count -gt 0) {
    Log "Chrome de Jarvis colgado o reinicio pedido ($($procs.Count) procesos): los cierro (solo los de $Perfil)"
    $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
    Start-Sleep -Seconds 2
  }
  $exe = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
  ) | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $exe) { Log 'ERROR: no encuentro chrome.exe'; exit 2 }
  New-Item -ItemType Directory -Path $Perfil -Force | Out-Null
  # Tras un cierre a lo bruto Chrome ofrece "restaurar" y a veces se queda en ese
  # dialogo; se marca la salida como limpia para que arranque sin preguntar.
  $pref = Join-Path $Perfil 'Default\Preferences'
  if (Test-Path $pref) {
    try { (Get-Content $pref -Raw) -replace '"exit_type":\s*"Crashed"', '"exit_type":"Normal"' -replace '"exited_cleanly":\s*false', '"exited_cleanly":true' | Set-Content $pref -NoNewline -Encoding UTF8 } catch {}
  }
  $args = @(
    "--user-data-dir=$Perfil",
    "--remote-debugging-port=$Puerto",
    '--remote-debugging-address=127.0.0.1',
    '--no-first-run', '--no-default-browser-check',
    '--hide-crash-restore-bubble',
    # que siga pintando y respondiendo aunque este minimizado o tapado
    '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding',
    '--disable-background-timer-throttling',
    '--disable-features=CalculateNativeWinOcclusion',
    'about:blank'
  )
  Start-Process -FilePath $exe -ArgumentList $args -WindowStyle Minimized
  foreach ($i in 1..30) {
    Start-Sleep -Milliseconds 700
    if (Vivo) { Log "Chrome de Jarvis arrancado y respondiendo por CDP en $([math]::Round($i*0.7,1)) s"; exit 0 }
  }
  Log 'ERROR: lanzado pero CDP no responde en 21 s'
  exit 1
} finally { $mutex.ReleaseMutex() }
