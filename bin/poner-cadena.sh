#!/usr/bin/env bash
# Fija la cadena de modelos de Jarvis en ~/.openclaw/openclaw.json.
#
#   poner-cadena.sh                        -> ensena lo que dejaria (no toca nada)
#   poner-cadena.sh --aplicar              -> copia, quita el inmutable, escribe, lo vuelve a cerrar
#   poner-cadena.sh --aplicar --reiniciar  -> ademas reinicia el gateway si NO hay turno en vuelo
#
# El fichero esta marcado inmutable (chattr +i) a proposito: este script lo abre
# y lo vuelve a cerrar pase lo que pase.
set -euo pipefail
CFG=${OPENCLAW_CONFIG_PATH:-$HOME/.openclaw/openclaw.json}
mkdir -p $HOME/backups
BAK=$HOME/backups/openclaw.json.bak-cadena-$(date +%Y%m%d-%H%M%S)

# --- La cadena -----------------------------------------------------------------
# Delante, lo que responde SIEMPRE y rapido; detras, lo gratis. Y solo modelos
# en los que la tarea CABE: uno en el que no cabe no es una red de seguridad,
# es una trampa que se lleva la tarea al silencio. Un modelo que acepta la
# conexion y luego se calla es la misma trampa con otro disfraz.
# GPT DE PRIMARIO, Y SIEMPRE (01/10/2026). Pau, con estas palabras: "quiero que
# tire con el modelo de gpt como principal siempre". Esto DEROGA lo de "la cadena
# gratis" de los comentarios de abajo, que seguian describiendo un primario Gemini.
#
# Y arregla una incoherencia que venia de lejos: el fichero vivo ya tenia
# openai/gpt-5.6-luna de primario (metido a mano, sin registrar: lo dejo anotado
# var/mejoras/verificado-cadena-eslabon2-2026-09-28), mientras ESTE script —el
# oficial— seguia diciendo Gemini. O sea que cualquiera que reaplicara la cadena
# le devolvia a Pau el Gemini sin saberlo. Ahora las dos fuentes dicen lo mismo.
#
# Se queda luna y no gpt-5.5 por lo que el propio Pau pidio el 15/09 ("que use un
# modelo barato si tira de Codex"): va por la suscripcion ChatGPT (OAuth,
# ~/.codex/auth.json auth_mode=chatgpt), asi que no se factura por token, pero la
# cuota SEMANAL si se gasta, y de primario se gasta mucho mas rapido. Para el
# cambio: poner "openai/gpt-5.5" aqui (alias `codex`).
# Historial que lo respalda: 453 ok / 0 error del 18/08 al 28/09. Medido hoy con
# el prompt real, 7,4 s.
#
# LOS SUPLENTES SE QUEDAN DETRAS A PROPOSITO. Cuando se agote la cuota semanal de
# ChatGPT, sin suplentes Jarvis se queda MUDO. Siguen ahi solo para eso; mientras
# GPT conteste, no entra ninguno.
# IA LOCAL DEL ASUS COMO ULTIMISIMO RECURSO (8/10/2026). Pau: "un backup de puta
# madre por si acaso": que Jarvis siga hablando aunque se acaben las cuotas o se
# caigan todas las nubes. llama.cpp (llama-server) en el Windows del ASUS, RTX 5060
# 8 GB + RAM (tarea \Jarvis\IALocal como SYSTEM, solo 127.0.0.1:11434), publicado
# aqui en 127.0.0.1:11435 por el tunel \Jarvis\TunelCasa. Va el ULTIMO: solo entra
# si fallan todos los demas. Si el ASUS esta apagado, el 11435 no escucha y el
# salto falla al instante (connection refused), sin colgar el turno.
# Modelo Qwen3.6-35B-A3B (MoE) IQ3: medido con el prompt real (~32k tokens): ~30 s
# en frio, <2 s con la cache de prefijo caliente, 20-35 tok/s. Comparativa y por que
# este y no otro: memoria ia-local-asus.md. Razonamiento apagado en el servidor
# (--reasoning-budget 0): pensando tardaba 60-90 s. contextWindow = -c del servidor.
PRIMARIO="openai/gpt-5.6-luna"
SUPLENTES='[
  "gstudio/gemini-3.7-flash",
  "nvidia/nemotron-3-super-120b-a12b",
  "gstudio/gemini-3.8-flash",
  "openrouter/nvidia/nemotron-3-super-120b-a12b:free",
  "gstudio/gemini-3.6-flash",
  "gstudio/gemini-3.5-flash",
  "claudecode/claude-opus",
  "vertex/qwen3-235b-instruct",
  "asus-local/qwen3.6-35b-a3b"
]'
# EL SUPLENTE CODEX ES EL BARATO (15/09/2026). Pau: "que use un modelo barato si
# tira de Codex". El 14/09 00:33 alguien metio A MANO (openclaw config set, no un
# script) openai/gpt-5.5 de primer suplente; como Gemini da 429 a menudo, muchos
# turnos acababan en el caro. Codex va por la suscripcion ChatGPT (OAuth,
# ~/.codex/auth.json auth_mode=chatgpt), que HOY admite gpt-5.6-sol/terra/luna,
# gpt-5.5 y gpt-reserve (oculto). Se elige gpt-5.6-luna ("fast and affordable",
# visible en el catalogo) con reasoning effort LOW (params.thinking=low abajo).
# Medido con el prompt real (27k tokens de entrada + tools): 13 s, tool_call
# bash/exec correcto, reasoning_effort=low en el rollout de codex.
# openai/gpt-5.5 se deja como alias (encargos largos via sessions_spawn) pero
# FUERA de la cadena. El parche de timeouts (parche-codex.sh) es del app-server
# de codex, no de un modelo: vale igual para luna.
#
# POR QUE los Gemini gratis VUELVEN a ir primero (5/09/2026):
#   El diagnostico del 3/09 ("abren el stream y no mandan ni un token") era un
#   ERROR DE MEDICION: el script de prueba solo contaba delta.content, y a la
#   pregunta "que hora es" con 12 tools definidas el modelo NO contesta texto,
#   contesta un tool_call (exec). Capturado el SSE crudo el 5/09:
#     gemini-3.6-flash -> delta.tool_calls[{function:{name:"exec"}}] + finish_reason stop
#   O sea que los Gemini SI respondian; se les puso un 235B de PAGO de primario
#   sin necesidad. Vertex se factura y Pau quiere la cadena gratis: baja al final,
#   como ultima red, no como puerta de entrada.
#
#   Medido el 5/09 con el prompt REAL (30.608 chars de workspace + 12 tool defs,
#   streaming, 2 tiradas), contando tool_calls como exito:
#     gemini-3.7-flash        1,61s / 1,40s   tool_call exec   <-- el mas constante
#     gemini-3.8-flash       17,77s / 4,08s   tool_call exec   irregular
#     gemini-3-flash-preview  9,63s / fallo
#     gemini-3.5-flash        4,77s / fallo   (y 13,5s de mediana en API directa)
#     gemini-3.5-flash-lite   1,00s / 38,10s  ADEMAS ALUCINA: pidiendole la hora
#                                             contesto "13:06 del 10 de marzo de
#                                             2025" en vez de llamar a exec.
#   Por eso el lite va el ULTIMO de los Gemini: es el mas rapido y el que miente.
#
# POR QUE SE INTERCALAN OTROS PROVEEDORES (7/09/2026):
#   Todos los `gstudio/*` comparten EL MISMO pool de claves. Cuando el pool se
#   satura por minuto, el proxy devuelve 429 y el gateway saltaba al siguiente
#   Gemini... que fallaba igual, y al siguiente, y al siguiente: seis intentos
#   contra el mismo cuello de botella antes de salir de Gemini. Medido en el
#   estado del proxy: `esperas: 852`, `minimo_libres_visto: 0`, y
#   `agotadas_de_verdad: 0` -- o sea, NO faltan claves, falta ritmo.
#   Ahora cada Gemini lleva detras un proveedor DISTINTO (NVIDIA, OpenRouter, el
#   Ollama local de la 3070), asi que al primer 429 se sale del cuello de
#   botella en vez de darse de cabezazos.
#
# EL SEGUNDO DE LA CADENA YA NO ES OTRO GEMINI (11/09/2026). Medido ese dia: el
# 429 pelado de AI Studio ("Resource has been exhausted", sin decir de que
# limite habla) viene de un techo de tokens por minuto COMUN a todas las claves
# y a todos los modelos gstudio. O sea que cuando 3.7 rebota por el techo, 3.8
# rebota igual dos segundos despues, y 3.6 y 3.5 detras: cuatro saltos perdidos
# contra la misma pared, cuatro mensajes de error, y solo entonces se sale de
# Gemini. Ahora el primer suplente es NVIDIA, que tiene su propio cupo.
#
# LOS TRES QUE SE CAYERON DE LA CADENA (11/09/2026). Pau: "esta dando un monton
# de fallos en el telegram con mensajes basura con dos ordenes facilisimas".
# Probados uno a uno contra su proveedor ese mismo dia:
#   openrouter/minimax/minimax-m3:free  -> 404 FIJO. OpenRouter ya solo lo sirve
#       de pago ("use this slug instead: minimax/minimax-m3"). Lo mismo le pasa a
#       minimax-m2.7:free y a z-ai/glm-5.2:free. No es un fallo pasajero: ese
#       salto estaba perdido de antemano y solo servia para sumar un mensaje de
#       error mas en el chat.
#   local/qwen3:8b -> su ventana son 8.192 tokens y el prompt real de Jarvis pasa
#       de 17.000. Nunca cabe: el gateway intentaba compactar TRES veces, fallaba
#       las tres y soltaba una rafaga de avisos a Telegram (7 mensajes en 6 s el
#       11/09 a las 19:16). Es la trampa que ya avisa la cabecera: un modelo en el
#       que la tarea no cabe no es red de seguridad.
#   claudecode/claude-opus -> NO se cae de la cadena, pero baja al final. Va por
#       el CLI oficial (proxy 18821): con una pregunta suelta contesta en 4,5 s,
#       pero con el prompt entero de Jarvis no suelta el primer byte antes de los
#       120 s del "LLM idle timeout". Estando el SEGUNDO, cada tropiezo del
#       primario le costaba a Pau dos minutos de silencio... y volvia a costarselos
#       en el siguiente turno. De ultima red sirve; de relevo inmediato, no.
# En su sitio entra openrouter/nvidia/nemotron-3-super-120b-a12b:free, que ese
# dia contesto en 1,0 s, y se mantiene el patron de no encadenar dos gstudio
# seguidos (comparten el mismo pool de claves).
#
# --- El timeout NO es la palanca -----------------------------------------------
# Medido en el codigo del gateway (dist/selection-*.js): el corte que mata los
# turnos es un "LLM idle timeout" fijo de 120 s, y sale de
#   min(120 s, agents.defaults.timeoutSeconds)
# O sea que bajar timeoutSeconds solo acelera el salto si lo dejas por DEBAJO de
# 120 s... y ese mismo numero es el tope del turno ENTERO, asi que cortaria en
# seco cualquier tarea larga (navegador, encargos). No compensa: la palanca de
# verdad es que el primario conteste, no que el silencio dure menos.
# Se deja el valor que ya estaba vivo.
TIMEOUT_SEGUNDOS=604800

echo "PRIMARIO:  $PRIMARIO"
echo "SUPLENTES: $SUPLENTES"
echo "timeoutSeconds: $TIMEOUT_SEGUNDOS"

[ "${1:-}" = "--aplicar" ] || { echo; echo "(en seco; usa --aplicar para escribirlo)"; exit 0; }

cp "$CFG" "$BAK"; echo "copia: $BAK"
sudo chattr -i "$CFG"
trap 'sudo chattr +i "$CFG" 2>/dev/null || true' EXIT

PRIMARIO="$PRIMARIO" SUPLENTES="$SUPLENTES" TIMEOUT_SEGUNDOS="$TIMEOUT_SEGUNDOS" python3 - "$CFG" <<'PY'
import json, os, sys
ruta = sys.argv[1]
c = json.load(open(ruta))

# El proveedor "vertex" (proxy 18790, de pago y fiable) tiene que existir antes
# de que la cadena lo nombre: una cadena que apunta a un proveedor que no esta
# declarado es un salto perdido, igual que un modelo que no resuelve.
prov = c.setdefault("models", {}).setdefault("providers", {})
prov["vertex"] = {
    "api": "openai-completions",
    "baseUrl": "http://127.0.0.1:18790/v1",
    "apiKey": "local",
    "models": [
        {"id": "qwen3-235b-instruct", "name": "qwen3-235b-instruct (Vertex MaaS)", "contextWindow": 262144},
        {"id": "deepseek-v3.2-maas", "name": "deepseek-v3.2 (Vertex MaaS)", "contextWindow": 163840},
        {"id": "qwen3-next-instruct", "name": "qwen3-next-instruct (Vertex MaaS)", "contextWindow": 262144},
        {"id": "minimax-m2", "name": "minimax-m2 (Vertex MaaS)", "contextWindow": 204800},
        {"id": "qwen3-coder", "name": "qwen3-coder (Vertex MaaS)", "contextWindow": 262144},
    ],
}

prov["asus-local"] = {
    "api": "openai-completions",
    "baseUrl": "http://127.0.0.1:11435/v1",
    "apiKey": "local",
    "timeoutSeconds": 110,
    "models": [
        {"id": "qwen3.6-35b-a3b", "name": "Qwen3.6 35B-A3B (local, ASUS RTX 5060 + RAM)", "contextWindow": 49152, "maxTokens": 4096},
    ],
}

# Alias de modelos que YA NO EXISTEN (11/09/2026). Estaban en la lista de
# modelos elegibles, asi que Jarvis los podia coger a mano con /modelo y comerse
# un 404 seco. Comprobado contra OpenRouter ese dia: los tres contestan
# "This model is unavailable for free. The paid version is available now".
MUERTOS = ("openrouter/minimax/minimax-m3:free",
           "openrouter/minimax/minimax-m2.7:free",
           "openrouter/z-ai/glm-5.2:free")
modelos = c.get("agents", {}).get("defaults", {}).get("models", {})
# Suplente codex barato: declarado con runtime codex y esfuerzo bajo (15/09/2026).
modelos["openai/gpt-5.6-luna"] = {"alias": "codex-barato",
                                   "agentRuntime": {"id": "codex"},
                                   "params": {"thinking": "low"}}
for m in MUERTOS:
    if modelos.pop(m, None) is not None:
        print(f"alias retirado (404 fijo): {m}")

d = c["agents"]["defaults"]
d["model"] = {"primary": os.environ["PRIMARIO"],
              "fallbacks": json.loads(os.environ["SUPLENTES"])}
d["timeoutSeconds"] = int(os.environ["TIMEOUT_SEGUNDOS"])
# OPENCLAW 9.x (8/10/2026): agents.defaults.modelPolicy.allow manda sobre /modelo y --model.
# doctor --fix la crea copiando el mapa de alias, asi que un eslabon sin alias (gemini-3.7,
# vertex, asus-local...) quedaba vetado para elegirlo a mano. Toda la cadena entra en la lista.
# (Lista vacia o ausente = todo permitido: no se crea si no existe.)
allow = d.get("modelPolicy", {}).get("allow")
if allow:
    for m in [d["model"]["primary"]] + d["model"]["fallbacks"]:
        if m not in allow:
            allow.append(m); print(f"modelPolicy.allow += {m}")
tmp = ruta + ".nuevo"
json.dump(c, open(tmp, "w"), indent=2, ensure_ascii=False)
json.load(open(tmp))          # no dejar el fichero a medias si el JSON sale roto
os.replace(tmp, ruta)
print("cadena escrita")
PY

# --- Cerrarlo ANTES de reiniciar (esto es lo que fallaba) -----------------------
# El gateway, al arrancar, reescribe ~/.openclaw/openclaw.json con la config que
# tenia en memoria. Si lo reiniciamos con el fichero aun abierto (sin el +i), se
# lleva por delante la cadena que acabamos de escribir: mtime del fichero =
# hora de arranque del gateway, y dentro la cadena VIEJA. Asi se revirtio sola
# cada vez (3/09/2026). El +i tiene que estar puesto ANTES del restart, no en el
# trap de salida, que corre despues.
sudo chattr +i "$CFG"
echo "fichero cerrado (+i) antes de reiniciar"

if [ "${2:-}" = "--reiniciar" ]; then
  EN_VUELO=$(pgrep -af "openclaw agent" | grep -v pgrep | grep -vc "bash -c" || true); EN_VUELO=${EN_VUELO:-0}
  if [ "$EN_VUELO" -gt 0 ]; then
    echo "OJO: $EN_VUELO turnos en vuelo, NO reinicio. Cuando esten a cero:"
    echo "  systemctl --user restart openclaw-gateway.service"
  else
    systemctl --user restart openclaw-gateway.service && echo "gateway reiniciado"
  fi
fi
