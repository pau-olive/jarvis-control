#!/usr/bin/env bash
# Vigila que la ESCUCHA del PC este viva de verdad, no solo "arrancada".
#
#   micro-pc.sh --probar    -> 0 si escucha bien; 1 si esta en bucle de crashes
#   micro-pc.sh --reparar   -> devuelve el permiso de microfono y reinicia la escucha
#
# POR QUE EXISTE (5/09/2026): del 3/09 21:15 al 5/09 18:19 Jarvis estuvo SORDO en
# el PC y nadie se entero. El cliente arrancaba perfecto (huella cargada,
# detectores listos) y petaba al abrir el micro con
#   PortAudioError -9999 'Undefined external error' [MME error 1]
# El supervisor lo relanzaba cada 14 s: 7.691 crashes en dos dias. Como el
# proceso "existia" y el puente 18830 respondia /health, todos los vigilantes
# decian que todo estaba bien.
#
# La causa era el interruptor MAESTRO de microfono de Windows en `Deny`:
#   HKLM\...\CapabilityAccessManager\ConsentStore\microphone -> Value
# Con eso apagado no captura NINGUNA app, ni las Win32, aunque el permiso de
# usuario y el de apps de escritorio digan `Allow` (era justo el caso).
set -u
BASE=${JC_HOME:-$HOME/jarvis-control}
PC_IP=${PC_IP}

ps_remoto() {   # PowerShell sin infierno de comillas: EncodedCommand UTF-16LE
  local b64; b64=$(printf '%s' "$1" | iconv -f UTF-8 -t UTF-16LE | base64 -w0)
  "$BASE/bin/pc-ctl.sh" exec "powershell -NoProfile -EncodedCommand $b64"
}

ping -c1 -W2 "$PC_IP" >/dev/null 2>&1 || exit 0   # PC apagado no es averia

case "${1:---probar}" in
  --probar)
    # Un error suelto es un hipo (un juego que acapara el micro un momento);
    # 3 o mas en 5 minutos es el bucle. Se filtra POR FECHA: el log conserva
    # errores viejos y contarlos a secas daria falsos positivos para siempre.
    salida=$(ps_remoto '
$log = "C:\Jarvis\voice\jarvis-voice.log"
if (-not (Test-Path $log)) { Write-Output "SINLOG"; exit 0 }
$lim = (Get-Date).AddMinutes(-5); $n = 0
foreach ($l in (Get-Content $log -Tail 400)) {
  if ($l -match "^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*(PortAudioError|no capta senal)") {
    try { if ([datetime]::ParseExact($matches[1],"yyyy-MM-dd HH:mm:ss",$null) -gt $lim) { $n++ } } catch {}
  }
}
$toggle = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone" -EA SilentlyContinue).Value
Write-Output ("ERRORES=" + $n + " TOGGLE=" + $toggle)
' 2>/dev/null)
    echo "$salida"
    case "$salida" in
      *TOGGLE=Deny*) exit 1 ;;                      # el permiso esta cortado
    esac
    n=$(echo "$salida" | sed -n 's/.*ERRORES=\([0-9]*\).*/\1/p')
    [ -n "$n" ] && [ "$n" -ge 3 ] && exit 1
    exit 0 ;;

  --reparar)
    ps_remoto '
$k = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
$antes = (Get-ItemProperty $k -EA SilentlyContinue).Value
if ($antes -ne "Allow") { Set-ItemProperty -Path $k -Name Value -Value "Allow" -EA SilentlyContinue }
# El permiso solo entra al abrir el stream: hay que reiniciar la escucha.
# Se MATA el proceso y el supervisor (tarea Jarvis-Voice) lo revive en ~10 s.
Get-CimInstance Win32_Process -Filter "Name=$([char]39)python.exe$([char]39)" |
  Where-Object { $_.CommandLine -like "*jarvis_voice*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
Write-Output ("toggle antes=" + $antes + " ahora=" + (Get-ItemProperty $k -EA SilentlyContinue).Value)
' 2>/dev/null
    exit 0 ;;

  *) echo "uso: micro-pc.sh --probar | --reparar" >&2; exit 2 ;;
esac
