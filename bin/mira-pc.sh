#!/bin/bash
# mira-pc.sh <x> <y> <ancho> <alto> [destino.jpg]
# Recorta la captura del sobremesa A RESOLUCION REAL (6400x1557) y la trae.
# `pc-ctl.sh screenshot` la reduce a 1600 px y no se lee nada; esto no.
# OJO: el scp de este enlace CORTA A 200 KB, por eso viaja en JPEG.
# mira.sh <x> <y> <w> <h> [destino]  -> recorta la captura del PC a resolucion real
set -u
cd ${JC_HOME:-$HOME/jarvis-control}
X=$1; Y=$2; W=$3; H=$4; D=${5:-/tmp/mira.png}
timeout 150 ./bin/pc-ctl.sh screenshot /tmp/_ignora.png >/dev/null 2>&1
timeout 120 ./bin/pc-ctl.sh exec "Add-Type -AssemblyName System.Drawing
\$s=[System.Drawing.Image]::FromFile('C:\\Jarvis\\last-screenshot.png')
\$r=New-Object System.Drawing.Rectangle($X,$Y,$W,$H)
\$d=New-Object System.Drawing.Bitmap($W,$H)
\$g=[System.Drawing.Graphics]::FromImage(\$d)
\$g.DrawImage(\$s,(New-Object System.Drawing.Rectangle(0,0,$W,$H)),\$r,'Pixel')
\$cod=[System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders()|Where-Object {\$_.MimeType -eq 'image/jpeg'}
\$par=New-Object System.Drawing.Imaging.EncoderParameters(1)
\$par.Param[0]=New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality,85L)
\$d.Save('C:\\Jarvis\\pop.jpg',\$cod,\$par)
\$g.Dispose();\$d.Dispose();\$s.Dispose()" >/dev/null 2>&1
source ${JC_HOME:-$HOME/jarvis-control}/config.env
scp -i ~/.ssh/jarvis_pc -o IdentitiesOnly=yes -P "$PC_SSH_PORT" "${PC_USER}@${PC_IP}:C:/Jarvis/pop.jpg" "$D" >/dev/null 2>&1
ls -l "$D"
