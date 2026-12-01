# Catalogo de autorreparacion de Jarvis. Lo lee bin/autorepara.sh (source).
# Sintaxis:  comp <nombre> '<sonda: exit 0 = sano>' '<reparacion>' [proteger=si] ['<condicion>']
# Solo acciones SEGURAS: reset-failed / restart de servicios de usuario y scripts de revivir.
#
# NO estan aqui (los cubre ya bin/jarvis-salud.sh, con sonda funcional propia): gateway,
# proxy_gemini, voz, navegador, micro_pc, proxy_claude, reflejo. Tampoco la logica de
# Telegram ni LinkedIn (la arreglan otros agentes): para enchufarla basta una linea comp.

# Servicio de usuario activo (y, opcional, escuchando en un puerto).
#   svc <nombre> <unidad> [puerto] [proteger] [condicion]
svc() {
  local n="$1" u="$2" p="${3:-}" prot="${4:-no}" cond="${5:-}" sonda
  sonda="systemctl --user is-active --quiet $u.service"
  [ -n "$p" ] && sonda="$sonda && puerto $p"
  comp "$n" "$sonda" "systemctl --user reset-failed $u.service; systemctl --user restart $u.service" "$prot" "$cond"
}
# Timer activo.
tmr() { comp "$1" "systemctl --user is-active --quiet $2.timer" \
  "systemctl --user reset-failed $2.timer $2.service; systemctl --user start $2.timer"; }

# --- servicios (con puerto cuando lo hay: pilla tambien al colgado que no escucha)
svc cdp_defecto        jarvis-cdp-defecto       19230
svc chrome_servidor    jarvis-chrome-servidor   19225
svc codex_app_server   jarvis-codex-app-server  ""  si
svc modelo_vigia       jarvis-modelo-vigia
svc modelo_ruedita     jarvis-modelo-ruedita
svc rag_api            jarvis-rag-api           18852
svc rag_embed          jarvis-rag-embed         18850
svc sesiones_legado    jarvis-sesiones-legado
svc voz_live           jarvis-voz-live          18831
svc voz_openai         jarvis-voz-openai
svc openclaw_node      openclaw-node
# --- tuneles hacia el PC: solo si el PC esta encendido (apagado NO es una averia)
svc tunel_pc_cdp       jarvis-pc-cdp            19222 no pc_encendido
svc tunel_pc_relay     jarvis-pc-relay          ""    no pc_encendido
svc tunel_reflejo_pc   jarvis-reflejo-pc        ""    no pc_encendido
svc tunel_ollama       jarvis-ollama-tunnel     11434 no pc_encendido
# --- timers (quien vigila a los vigilantes). El propio jarvis-autorepara.timer no puede
#     vigilarse a si mismo; lo cubre jarvis-salud.timer (que si esta aqui) y viceversa.
tmr timer_salud          jarvis-salud
tmr timer_avisos         jarvis-avisos
tmr timer_chrome_cofre   jarvis-chrome-cofre
tmr timer_contexto       jarvis-contexto-vigia
tmr timer_idle_watchdog  jarvis-idle-watchdog
tmr timer_pantallas      jarvis-pantallas
tmr timer_pantallas_ses  jarvis-pantallas-sesion
tmr timer_rag_index      jarvis-rag-index
tmr timer_whatsapp_vigia jarvis-whatsapp-vigia
tmr timer_clase          jarvis-clase

# --- barrido generico: cualquier unidad jarvis-/openclaw-/reflejo- en estado `failed`
#     (p.ej. por start-limit-hit tras varios crashes) se resetea y se arranca.
comp unidades_fallidas \
  "! systemctl --user list-units --failed --plain --no-legend 'jarvis-*.service' 'openclaw-*.service' 'reflejo-*.service' | grep -q ." \
  "for u in \$(systemctl --user list-units --failed --plain --no-legend 'jarvis-*.service' 'openclaw-*.service' 'reflejo-*.service' | awk '{print \$1}'); do systemctl --user reset-failed \$u; systemctl --user restart \$u; done"

# --- Teams de clase (29/10): sesion de Microsoft + tokens MSAL en el Chrome de Jarvis del ASUS/HP.
#     Sonda CDP directa (no enfoca pestanas). Sana tambien si ASUS y HP estan apagados o si solo
#     puede arreglarlo Pau (login): en ese caso avisa UNA vez (clave teams-login) y no reintenta.
#     Reparacion segura: recarga la pestana de Teams (MSAL renueva) o la abre; no escribe en Teams.
comp teams_clase \
  "${JC_HOME:-$HOME/jarvis-control}/bin/teams-salud.py --sonda" \
  "${JC_HOME:-$HOME/jarvis-control}/bin/teams-salud.py --reparar"

# 29/10: web del generador de CV (cv-autopilot), servicio de sistema
comp cv_autopilot_web \
  "curl -sf -m 10 -o /dev/null http://127.0.0.1:8130/salud" \
  "sudo -n systemctl restart cv-autopilot-web"
