#!/usr/bin/env python3
"""espejo-chat.py - apunta en el espejo lo que se le manda a Pau por Telegram
SIN pasar por el agente, para que salga tambien en el chat de la bolita.

15/09/2026 - Pau: "hay mensajes de Jarvis que salen por Telegram y en la bolita
no; deberia ser el mismo chat". El chat de la bolita (y el del movil) se lee del
hub (movil-hub.py -> /historial), que lee la sesion `main` de OpenClaw. Lo que
dice el agente ya esta ahi (el hub sabe leer tambien su herramienta `message`).
Lo que NO esta en la sesion es lo que mandan los scripts directamente a la API
de Telegram con curl. Esos envios pasan todos por tres puertas -notify.sh,
notify-foto.sh y avisar.sh- y cada una, cuando Telegram dice OK, llama a esto.

  espejo-chat.py "<texto>" [--fichero /ruta] [--via notify]

Escribe una linea JSON en state/espejo-chat.jsonl:
  {"ts": "2026-09-15T14:02:03.123Z", "role": "assistant", "text": "...",
   "fichero": "/ruta" | null, "via": "notify"}
El hub la mezcla por hora con la sesion. Nunca falla hacia fuera: si no puede
escribir, el aviso ya ha salido por Telegram y eso es lo que manda.
"""
import datetime, json, os, re, sys

ESPEJO = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/espejo-chat.jsonl")
TOPE = 2 * 1024 * 1024          # si crece mas, se queda con la mitad nueva


def main(argv):
    texto, fichero, via = "", None, "script"
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--fichero" and i + 1 < len(argv):
            fichero = argv[i + 1]; i += 2; continue
        if a == "--via" and i + 1 < len(argv):
            via = argv[i + 1]; i += 2; continue
        texto = a if not texto else texto + "\n" + a
        i += 1
    # Telegram va en HTML; aqui texto pelado
    texto = re.sub(r"<br\s*/?>", "\n", texto or "")
    texto = re.sub(r"<[^>]+>", "", texto)
    for a, b in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"), ("&quot;", '"')):
        texto = texto.replace(a, b)
    texto = texto.strip()
    if fichero:
        fichero = os.path.realpath(os.path.expanduser(fichero))
    if not texto and not fichero:
        return 0
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    linea = json.dumps({"ts": ts, "role": "assistant", "text": texto,
                        "fichero": fichero, "via": via}, ensure_ascii=False)
    os.makedirs(os.path.dirname(ESPEJO), exist_ok=True)
    try:
        if os.path.exists(ESPEJO) and os.path.getsize(ESPEJO) > TOPE:
            with open(ESPEJO, encoding="utf-8", errors="replace") as f:
                resto = f.readlines()
            with open(ESPEJO + ".tmp", "w", encoding="utf-8") as f:
                f.writelines(resto[len(resto) // 2:])
            os.replace(ESPEJO + ".tmp", ESPEJO)
        with open(ESPEJO, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        sys.exit(0)
