#!/usr/bin/env bash
# asus-monitor.sh — El portatil ASUS como PANTALLA MAS del PC de sobremesa.
#
# 17/10/2026. Pau: "quiero que siempre el asus sea monitor de mi escritorio...
# con un programa que me amplie como un monitor mas".
#
# COMO FUNCIONA (spacedesk, de datronicsoft):
#   PC (PC_IP)  -> spacedesk Windows DRIVER: anade monitores DE VERDAD a
#                          Windows (no es un espejo). Servicio spacedeskService,
#                          adaptador "spacedesk Graphics Adapter".
#   ASUS (IP del ASUS)-> spacedesk Windows VIEWER: se conecta al PC y pinta esa
#                          pantalla. Configurado para conectarse SOLO (autoconnect
#                          a PC_IP) y a pantalla completa, y arranca con la
#                          sesion de Pau (acceso directo en su carpeta Inicio).
#
# POR QUE SPACEDESK Y NO MOONLIGHT: Moonlight/Apollo esta para jugar, crea una
# pantalla virtual que se hace PRIMARIA y no devuelve los monitores a su sitio
# (ver memoria project-pantallas-sunshine). spacedesk no toca nada de eso.
#
# OJO, lo que cuesta: la pantalla extra la dibuja y la comprime la GPU del PC.
# Mientras este conectada se pierden unos pocos fps en juegos. No suma potencia:
# dos ordenadores no pueden repartirse el render de un juego.
#
# Uso:
#   asus-monitor.sh estado            -> esta todo en su sitio? (PC y portatil)
#   asus-monitor.sh colocar [x y]     -> pone la pantalla del portatil en su sitio
#                                        (por defecto -1920 1080: debajo del Samsung)
#                                        y la fija en el perfil "bueno"
#   asus-monitor.sh arrancar          -> abre el viewer en la pantalla del portatil
#   asus-monitor.sh parar             -> cierra el viewer del portatil
set -uo pipefail

BIN=${JC_HOME:-$HOME/jarvis-control}/bin
[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
PC_SPACEDESK_IP="${PC_IP:?falta PC_IP en config.env}"
VIEWER='C:\Program Files (x86)\datronicsoft\spacedeskWindowsVIEWER\spacedeskWindowsVIEWER.exe'

ORDEN="${1:-estado}"

pc_ps(){ timeout 120 "$BIN/pc-ctl.sh" exec "$1" 2>&1; }
asus_ps(){ timeout 120 "$BIN/portatil-nuevo-ctl.sh" ps "$1" 2>&1; }

case "$ORDEN" in
  estado)
    echo "== PC (driver) =="
    pc_ps 'Get-Service spacedeskService -EA 0 | ForEach-Object { "servicio: " + $_.Status + " (" + $_.StartType + ")" }
Get-PnpDevice -EA 0 | Where-Object { $_.FriendlyName -like "spacedesk*" } | ForEach-Object { "pnp: " + $_.FriendlyName + " [" + $_.Status + "]" }
$v = @(Get-CimInstance Win32_VideoController -EA 0 | Where-Object { $_.Name -like "*spacedesk*" })
"adaptador de pantalla presente: " + $(if ($v.Count -gt 0) { "si" } else { "no (aparece al conectarse el portatil)" })' | sed 's/^/  /'
    echo
    echo "== pantallas del PC =="
    timeout 150 "$BIN/pantallas-pc.sh" ver 2>&1 | sed 's/^/  /'
    echo
    echo "== ASUS (viewer) =="
    asus_ps '$e = "C:\Program Files (x86)\datronicsoft\spacedeskWindowsVIEWER\spacedeskWindowsVIEWER.exe"
"viewer instalado: " + $(if (Test-Path -LiteralPath $e) { "si" } else { "NO" })
$p = @(Get-Process spacedeskWindowsVIEWER -EA 0)
"viewer corriendo: " + $(if ($p.Count -gt 0) { "si (pid " + ($p[0].Id) + ")" } else { "no" })
$sid = "S-1-12-1-0000000000-0000000000-0000000000-0000000000"
$ru = (Get-CimInstance Win32_UserProfile -EA 0 | Where-Object { $_.SID -eq $sid })
"sesion de Pau iniciada: " + $(if ($ru.Loaded) { "si" } else { "no (sin sesion no puede haber pantalla)" })
$lnk = Join-Path $ru.LocalPath "AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\spacedesk VIEWER - monitor del PC.lnk"
"arranca con la sesion: " + $(if (Test-Path -LiteralPath $lnk) { "si" } else { "NO" })' | sed 's/^/  /'
    ;;

  colocar)
    X="${2:--1920}"; Y="${3:-1080}"
    timeout 180 "$BIN/pantallas-pc.sh" spacedesk "$X" "$Y"
    ;;

  arrancar)
    timeout 150 "$BIN/portatil-nuevo-ctl.sh" show "$VIEWER"
    ;;

  parar)
    asus_ps 'Stop-Process -Name spacedeskWindowsVIEWER -Force -EA SilentlyContinue; "viewer cerrado"'
    ;;

  *)
    echo "Uso: asus-monitor.sh estado|colocar [x y]|arrancar|parar" >&2; exit 2 ;;
esac
