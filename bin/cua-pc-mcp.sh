#!/usr/bin/env bash
# Servidor MCP de Cua Driver del PC PRINCIPAL, servido por SSH (24/11/2026).
# El daemon `cua-driver serve` corre en la sesion de Pau (tarea programada
# cua-driver-serve, sesion 1); aqui solo hacemos de puente stdio -> pipe.
# Registro en Claude Code:  claude mcp add --transport stdio cua-pc -- ~/jarvis-control/bin/cua-pc-mcp.sh
# Si el daemon no esta:     pc-ctl.sh exec 'schtasks /Run /TN cua-driver-serve'
source ${JC_HOME:-$HOME/jarvis-control}/config.env
MUX=$HOME/.ssh/jarvis-mux
exec ssh -i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o ConnectTimeout=8 \
  -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o BatchMode=yes -p 22 \
  -o ControlMaster=auto -o ControlPath=$MUX/%r@%h:%p -o ControlPersist=300 \
  "${PC_USER}@${PC_IP}" \
  'C:\Users\'"$PC_USER"'\AppData\Local\Programs\Cua\cua-driver\bin\cua-driver.exe mcp --socket \\.\pipe\cua-driver'
