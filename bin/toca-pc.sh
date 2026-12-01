#!/bin/bash
# toca-pc.sh <x> <y> [click|dobleclick|derecho]
#
# Clic NATIVO en el sobremesa usando las coordenadas de la CAPTURA
# (`pc-ctl.sh screenshot` / C:\Jarvis\last-screenshot.png), que es lo unico
# que se puede medir desde aqui.
#
# POR QUE HACE FALTA: `pc-ctl.sh raton` usa SetCursorPos, que trabaja en
# coordenadas del ESCRITORIO VIRTUAL, y ese escritorio NO empieza en 0,0: la
# pantalla del centro es la principal y las otras quedan a su izquierda y mas
# altas. Medido el 8/09/2026: VirtualScreen = Left -1920, Top -117, 6400x1557.
# Sin restar ese origen los clics caian a 1920 px de donde tocaba (por eso el
# 7/09 no habia manera de pulsar en la ventana de Google).
#
# Si Pau cambia de monitores hay que volver a medirlo: se hace corriendo
# [System.Windows.Forms.SystemInformation]::VirtualScreen EN SU SESION (la
# tarea Jarvis-Screenshot), no por SSH: la sesion 0 contesta 1024x768 y miente.
set -u
X=$1; Y=$2; ACC=${3:-click}
VS_LEFT=${VS_LEFT:--1920}
VS_TOP=${VS_TOP:--117}
exec ${JC_HOME:-$HOME/jarvis-control}/bin/pc-ctl.sh raton $((X + VS_LEFT)) $((Y + VS_TOP)) "$ACC"
