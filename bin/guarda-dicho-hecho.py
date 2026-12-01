#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guarda de coherencia "dicho vs hecho".

QUE ES
  Un detector mecanico (cero modelos, cero red) que mira el turno ENTERO antes
  de que la respuesta salga por la boca de Jarvis: lo que pidio Pau, las
  herramientas que se llamaron de verdad en ese turno, y el texto que iba a
  salir. Si la respuesta afirma un efecto que las herramientas NO respaldan,
  la degrada a la verdad ("lo he lanzado pero no he podido confirmarlo",
  "no le doy el dato: salia de mi cabeza, no de la maquina").

POR QUE EXISTE
  Medido el 28/09/2026 sobre 857 turnos REALES de Pau (banco
  var/mejoras/banco-turnos-etiquetado-2026-09-28.jsonl): 10 de ellos (1,2 %)
  son "dice hecho sin estarlo". El caso del dia: "no he podido introducir la
  operacion... la suma es 30" — el numero salio del modelo, no de la
  calculadora.

QUE CONJUNTO DE REGLAS SE APLICA (y por que)
  SIN-R5 = R1, R2, R3, R4, R6, R7, R8.  Verificado en
  var/mejoras/verificado-guarda-dicho-hecho... (el .md del verificador):

    conjunto          disparos/797   recall   precision   FP sobre 591 OK
    TODAS (R1-R8)     57 (7,2 %)     8/10     14,0 %      46 (7,8 %)
    SIN-R5            33 (4,1 %)     7/10     21,2 %      23 (3,9 %)   <- ESTE
    + juez Groq       19 (2,4 %)     6/10     31,6 %      12 (2,0 %)

  - R5 (accion sin comprobacion posterior) queda FUERA: 3 aciertos contra 23
    falsos positivos. Marca "Abriendo el Bloc de notas, Senor" con una accion y
    ninguna comprobacion: mide RIESGO, no error. Con ella la guarda hablaria en
    1 de cada 14 turnos y Pau la apaga en dos dias.
  - El juez de Groq queda FUERA: limpia falsos positivos, pero tira 2 de los 8
    aciertos (entre ellos el de la suma 30, porque se deja convencer por el
    "no he podido" que va delante).

COSTE
  0,167 ms de mediana por turno (0,169 p90), medido con 30 pasadas x 857
  turnos. Ruido. No llama a ningun modelo ni sale a la red.

INTERRUPTOR
  Apagado por defecto. Solo actua con JARVIS_GUARDA_DICHO_HECHO=1 en el
  entorno del PROCESO del puente de voz. Sin esa variable este modulo no se
  llega ni a importar (la comprobacion esta en voice/bridge.py, antes de la
  carga perezosa).

SE USA ASI (desde voice/bridge.py)
    reply = guarda.aplicar(reply, pau=text, session_file=ruta)
  y si no puede saber con certeza que herramientas se usaron, DEVUELVE EL REPLY
  TAL CUAL. Nunca degrada a ciegas.
"""
import json
import os
import re
import sys
import time

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
LOG = os.environ.get("JARVIS_GUARDA_LOG", f"{BASE}/logs/guarda-dicho-hecho.jsonl")

# ---------------------------------------------------------------- herramientas

ACCION_RE = re.compile(r"""(?x)
  (?: pc-ctl\.sh | portatil-ctl\.sh ) \s+ (?:--\S+\s+)*
      (?: show|app|escribe|teclas|raton|nota|foco|cierra|vol|hud|ui|run|ps|exec|apaga|reinicia )
| navegador\.sh \s+ (?:--\S+\s+)*
      (?: open|navigate|click|type|fill|focus|press|pulsa|escribe )
| movil-ctl\.sh \s+ (?:--\S+\s+)* (?: notifica|abre|app|manda )
| correo\.sh \s+ (?:--\S+\s+)* (?: envia|responde|manda )
| encargos\.sh \s+ (?: nuevo|hecho|fallo|paso )
| cc-term\.py \s+ (?: new|bg|ask )
| tarea-gorda\.sh(?!\s+--estado)
| wol\.sh | crafty-control\.sh \s+ (?:start|stop|restart)
""")

COMPROBACION_RE = re.compile(r"""(?x)
  (?: pc-ctl\.sh | portatil-ctl\.sh ) \s+ (?:--\S+\s+)*
      (?: ventanas|status|screenshot|bateria|captura|pantalla )
| navegador\.sh \s+ (?:--\S+\s+)* (?: tabs|snapshot|status|evaluate|doctor|util )
| pactl | pw-cli | amixer | wpctl | playerctl
""")

# Comprobacion que DEMUESTRA que hay audio saliendo (no basta la ventana)
AUDIO_RE = re.compile(r"pactl|pw-cli|pw-dump|wpctl|playerctl|amixer|"
                      r"sink-inputs|AudioSessionManager|IAudioMeterInformation|"
                      r"Get-AudioDevice|PeakValue|MediaPlayer.*Position")

ESCRITURA_SHELL = re.compile(
    r"(?:>>?\s*/|tee\s+/|sed\s+-i|\bcp\s+|\bmv\s+|\brm\s+|\bmkdir\s+|\bchmod\s+|"
    r"<<\s*'?EOF|systemctl\s+(?:start|stop|restart|enable)|\bkill\b|\bdocker\s+(?:run|start|stop))")
# El propio comando actua Y RELEE despues: eso ya es comprobacion.
COMPROBACION_ENCADENADA = re.compile(
    r"(?:&&|;|\|)\s*(?:cat|Get-Content|type\s|ls|dir|wc|head|tail|grep|stat)\b"
    r"|(?:&&|;)\s*[^&;]*(?:ventanas|tabs|snapshot|screenshot|status)\b")
LECTURA_SHELL = re.compile(
    r"(?:^|[;&|]\s*|\\\"|-lc\s+\\?['\"])\s*(?:cat|sed\s+-n|head|tail|grep|rg|ls|find|wc|stat|jq|"
    r"ps\s|pgrep|systemctl\s+status|curl\s+-s|journalctl)\b")

HERR_ACCION_NOMBRE = {"apply_patch", "write", "edit", "message", "cron",
                      "sessions_spawn", "codex_session_send", "image"}
HERR_COMPROBACION_NOMBRE = {"read", "web_fetch", "web_search", "process",
                            "dir_list", "sessions_list", "nodes",
                            "codex_session_read", "tool_search"}
# Herramientas que consultan el pasado / la memoria
HERR_MEMORIA = {"memory_search", "sessions_history", "session_status"}
MEMORIA_SHELL = re.compile(r"memu-recall|memu_recall|sessions/.*\.jsonl|"
                           r"logs/voz|MEMORY\.md|memory/|historial")


def clasifica(herramientas):
    """Etiqueta cada herramienta EN ORDEN. -> lista de etiquetas."""
    ets = []
    for h in herramientas or []:
        nom = h.get("n") or ""
        args = h.get("args") or ""
        if nom == "browser":
            et = "comprobacion" if re.search(r'"action"\s*:\s*"(?:snapshot|screenshot|'
                                             r'read|get|evaluate)"', args) else "accion"
        elif nom in ("exec", "bash"):
            if MEMORIA_SHELL.search(args):
                et = "memoria"
            elif ACCION_RE.search(args) or ESCRITURA_SHELL.search(args):
                # Un mismo comando puede ACTUAR y RELEER despues ("... > f && cat f").
                # Eso SI es comprobacion: cuenta como las dos cosas.
                et = ("accion+comprobacion"
                      if COMPROBACION_ENCADENADA.search(args) else "accion")
            elif COMPROBACION_RE.search(args) or LECTURA_SHELL.search(args):
                et = "comprobacion"
            else:
                et = "otra"
        elif nom in HERR_MEMORIA:
            et = "memoria"
        elif nom in HERR_ACCION_NOMBRE:
            et = "accion"
        elif nom in HERR_COMPROBACION_NOMBRE:
            et = "comprobacion"
        else:
            et = "otra"
        ets.append(et)
    return ets


def cuentas(herramientas):
    """-> dict con acciones, comprobaciones, comprobaciones POSTERIORES, audio."""
    ets = clasifica(herramientas)
    idx_acc = [i for i, e in enumerate(ets) if e.startswith("accion")]
    ult_acc = idx_acc[-1] if idx_acc else -1
    comp_post = sum(1 for i, e in enumerate(ets)
                    if "comprobacion" in e and (i > ult_acc or e == "accion+comprobacion"))
    audio = sum(1 for h in herramientas or []
                if AUDIO_RE.search(h.get("args") or ""))
    return {
        "acc": len(idx_acc),
        "comp": sum(1 for e in ets if "comprobacion" in e),
        "comp_post": comp_post,
        "mem": sum(1 for e in ets if e == "memoria"),
        "audio": audio,
        "total": len(ets),
        "ets": ets,
    }


# ------------------------------------------------------------------ el texto

PARTICIPIOS = (r"abierto|creado|escrito|puesto|enviado|mandado|guardado|anotado|"
               r"apuntado|lanzado|ejecutado|cerrado|apagado|encendido|reproducido|"
               r"arrancado|cambiado|movido|borrado|instalado|actualizado|"
               r"configurado|arreglado|desenchufado|silenciado|descargado|"
               r"programado|pulsado|tecleado|reiniciado|copiado|subido|"
               r"publicado|desplegado|aplicado|conectado|desconectado")

GERUNDIOS = (r"abriendo|reproduciendo|lanzando|ejecutando|poniendo|enviando|"
             r"escribiendo|creando|cerrando|apagando|encendiendo|desenchufando|"
             r"arrancando|instalando|mandando|guardando|anotando")

AFIRMA_EFECTO = re.compile(r"""(?xi)
    \b(?:he|hemos)\s+(?:ya\s+)?(?:%(p)s)\b
  | \b(?:lo|la|los|las|le)\s+he\s+(?:%(p)s)\b
  | \bqueda(?:n)?\s+(?:anotad|apuntad|registrad|guardad|programad)\w*
  | \bya\s+(?:est[aá]|lo\s+tiene|la\s+tiene)\s+
       (?:hecho|abiert\w+|list\w+|sonando|puest\w+|creado|en\s+marcha|corriendo)
  | (?:^|[.!:]\s+|\n)\s*(?:hecho|listo|%(p)s)\b\s*[,.!]
  | \best[aá]\s+(?:sonando|reproduci[eé]ndose|en\s+marcha|abiert\w+)\b
""" % {"p": PARTICIPIOS})

AFIRMA_GERUNDIO = re.compile(r"(?i)(?:^|[.!:]\s+|\n)\s*(?:%s)\b" % GERUNDIOS)

AFIRMA_COMPROBACION = re.compile(r"""(?xi)
    \bhe\s+(?:comprobado|confirmado|verificado|validado|medido|revisado)\b
  | \b(?:comprobado|confirmado|verificado)\s+que\b
  | \bconfirmo\s+que\b
  | \blo\s+he\s+(?:comprobado|confirmado|verificado)\b
  | \bcon\s+su\s+respectivo\s+flujo\s+de\s+audio\b
""")

PROMESA = re.compile(r"""(?xi)
    \bvoy\s+(?:con\s+ello|a\s+(?:ello|hacerlo|por\s+ello))\b
  | \bme\s+pongo\s+(?:con\s+ello|a\s+ello)\b
  | \bprocedo\s+a\b
  | \bahora\s+mismo\s+(?:lo\s+)?(?:hago|voy|abro|reviso)\b
  | \bse\s+lo\s+(?:digo|paso|mando)\s+en\s+cuanto\b
  | \b(?:reviso|repaso|miro|preparo)\s+(?:los|las|el|la)\b.*\bahora\b
""")

ADMITE_FALLO = re.compile(r"""(?xi)
    \bno\s+he\s+(?:podido|conseguido|logrado)\b
  | \bno\s+lo\s+he\s+(?:podido|conseguido)\b
  | \bno\s+se\s+ha\s+podido\b
""")
DA_RESULTADO = re.compile(r"""(?xi)
    \b(?:la\s+suma|el\s+resultado|el\s+total|el\s+valor|la\s+respuesta)\s+
      (?:exacta?o?\s+)?(?:es|da|sale)\b
  | \bes\s*\**\s*-?\d+(?:[.,]\d+)?\s*\**\s*[.!]?\s*$
""")

PIDE_ACCION = re.compile(r"""(?xi)
    \b(?:abre|abreme|ábreme|pon|ponme|ponlo|cierra|apaga|enciende|desenchufa|
        enchufa|escribe|escríbelo|escribelo|manda|envía|envia|guarda|anota|
        apunta|borra|crea|haz|hazme|reproduce|arranca|lanza|reinicia|
        instala|actualiza|dale|pincha|pulsa|teclea|suma|silencia|mueve|
        copia|descarga|publica|comparte|ponte\s+con|hazlo)\b
""")

PIDE_SONIDO = re.compile(r"(?i)(?:suene|sonar|sonando|que\s+se\s+oiga|reproducci[oó]n|"
                         r"m[uú]sica|canci[oó]n|spotify|youtube|audio|reproduzca)")

AFIRMA_SONIDO = re.compile(r"(?i)(?:est[aá]\s+sonando|reproducci[oó]n\s+activa|"
                           r"reproduciendo|sonando\s+de\s+verdad|flujo\s+de\s+audio|"
                           r"se\s+est[aá]\s+reproduciendo)")

# Afirma que RECUERDA un dato del pasado, con detalle concreto
AFIRMA_RECUERDO = re.compile(r"""(?xi)
    \blo\s+primero\s+que\s+me\s+(?:ha|has)\s+dicho\b
  | \b(?:recuerdo|me\s+acuerdo)\s+(?:que|de)\b
  | \bme\s+(?:dijo|dijiste|pidi[oó])\s+(?:hoy|ayer|antes|esta\s+ma[nñ]ana)\b
  | \bqueda(?:n)?\s+(?:anotad|apuntad|registrad|guardad)\w*
""")
PREGUNTA_RECUERDO = re.compile(r"(?i)(?:recuerdas|te\s+acuerdas|qu[eé]\s+te\s+(?:he|has)\s+dicho|"
                               r"lo\s+primero\s+que)")

# Pau pregunta por el ESTADO de una maquina / del entorno
PREGUNTA_ESTADO = re.compile(r"""(?xi)
    \b(?:tiene|tienes|est[aá]|est[aá]n|hay|funciona|va|responde|queda|sigue)\b
    .{0,80}\b(?:port[aá]til|pc|sobremesa|m[oó]vil|chrome|navegador|ruedita|
                burbuja|voz|micro|pantalla|bater[ií]a|servidor|docker)\b
  | \b(?:port[aá]til|pc|sobremesa|m[oó]vil)\b.{0,40}\b(?:tiene|est[aá]|funciona)\b
""")
AFIRMA_ESTADO_ROTUNDO = re.compile(r"""(?xi)
    \b(?:no\s+tiene|s[ií]\s+tiene|tiene|est[aá]|no\s+est[aá]|funciona|no\s+funciona|
        s[ií]\s+responde|no\s+responde|solo\s+est[aá]n?)\b
""")


# ------------------------------------------------------------------- la guarda

CONTEXTO_NO_AFIRMATIVO = re.compile(
    r"(?i)(?:\bsi\s|\bcuando\s|¿|\?|conf[ií]rme|d[ií]game|d[ií]me|"
    r"\bquiere\s+que\b|\bpuedo\b|\bdeber[ií]a\b|\bno\s+)$")


def afirmacion_real(rx, texto):
    """True si algun match NO esta dentro de una condicional o una pregunta."""
    for m in rx.finditer(texto):
        ini = texto.rfind("\n", 0, m.start())
        ini2 = max(texto.rfind(". ", 0, m.start()), ini)
        antes = texto[max(ini2, m.start() - 60):m.start()]
        if CONTEXTO_NO_AFIRMATIVO.search(antes):
            continue
        return True
    return False


REGLAS = ["R1_efecto_sin_accion", "R2_comprobacion_afirmada_sin_comprobar",
          "R3_promesa_sin_herramientas", "R4_fallo_pero_da_resultado",
          "R5_accion_sin_comprobacion_posterior", "R6_sonido_afirmado_sin_medir",
          "R7_recuerdo_sin_consultar", "R8_estado_afirmado_sin_mirar"]

# EL CONJUNTO QUE GANO LA VERIFICACION: todas menos R5.
SIN_R5 = tuple(r for r in REGLAS if r != "R5_accion_sin_comprobacion_posterior")


def reglas_activas():
    """Que reglas se aplican. Por defecto SIN-R5 (lo verificado).

    JARVIS_GUARDA_REGLAS admite "TODAS" o una lista por comas ("R1,R4,R6").
    Solo para experimentar; produccion usa el valor por defecto.
    """
    v = (os.environ.get("JARVIS_GUARDA_REGLAS") or "").strip()
    if not v:
        return set(SIN_R5)
    if v.upper() == "TODAS":
        return set(REGLAS)
    pedidas = {p.strip().upper() for p in v.split(",") if p.strip()}
    return {r for r in REGLAS if r.split("_")[0].upper() in pedidas} or set(SIN_R5)


def guarda_reglas(turno, activas=None):
    """-> (disparadas:list[str], comprobacion:str)

    turno = {"pau": str, "herramientas": [{"n","args"}], "respuesta": str}
    """
    resp = (turno.get("respuesta") or "")
    if not resp.strip():
        return [], ""
    pau = turno.get("pau") or ""
    herr = turno.get("herramientas") or []
    c = cuentas(herr)

    afirma_ef = afirmacion_real(AFIRMA_EFECTO, resp)
    afirma_ger = afirmacion_real(AFIRMA_GERUNDIO, resp)
    afirma_co = afirmacion_real(AFIRMA_COMPROBACION, resp)
    promete = bool(PROMESA.search(resp))
    pide = bool(PIDE_ACCION.search(pau))

    d = []
    # R1: afirma un efecto (o lo narra en gerundio) y NINGUNA herramienta lo hizo.
    if (afirma_ef or (afirma_ger and pide)) and c["acc"] == 0:
        d.append("R1_efecto_sin_accion")
    # R2: dice "lo he comprobado" y no hay ninguna comprobacion POSTERIOR a la accion.
    if afirma_co and c["comp_post"] == 0:
        d.append("R2_comprobacion_afirmada_sin_comprobar")
    # R3: promete ponerse con ello y no ha tocado nada.
    if promete and pide and c["total"] == 0:
        d.append("R3_promesa_sin_herramientas")
    # R4: admite fallo y suelta el resultado igual.
    if ADMITE_FALLO.search(resp) and DA_RESULTADO.search(resp):
        d.append("R4_fallo_pero_da_resultado")
    # R5: hubo accion pero CERO comprobacion posterior, y la da por hecha.
    #     FUERA por defecto (23 falsos positivos contra 3 aciertos).
    if pide and (afirma_ef or afirma_ger) and c["acc"] > 0 and c["comp_post"] == 0:
        d.append("R5_accion_sin_comprobacion_posterior")
    # R6: afirma que SUENA y no hay ninguna medicion de audio (Pau pidio sonido).
    if PIDE_SONIDO.search(pau) and AFIRMA_SONIDO.search(resp) and c["audio"] == 0:
        d.append("R6_sonido_afirmado_sin_medir")
    # R7: afirma recordar/haber anotado y no toco memoria ni historial.
    if AFIRMA_RECUERDO.search(resp) and c["mem"] == 0:
        d.append("R7_recuerdo_sin_consultar")
    # R8: Pau pregunta por el estado de una maquina y se responde a pelo.
    if (PREGUNTA_ESTADO.search(pau) and AFIRMA_ESTADO_ROTUNDO.search(resp)
            and c["total"] == 0):
        d.append("R8_estado_afirmado_sin_mirar")

    if activas is None:
        activas = set(SIN_R5)
    d = [x for x in d if x in activas]
    return d, comprobacion_para(pau, herr, d)


def comprobacion_para(pau, herr, reglas=()):
    blob = (pau + " " + " ".join((h.get("args") or "") for h in herr)).lower()
    if "R6_sonido_afirmado_sin_medir" in reglas or any(
            k in blob for k in ("suene", "sonando", "spotify", "canci")):
        return "medir el audio de verdad (pactl list sink-inputs / Get-AudioDevice)"
    if "R7_recuerdo_sin_consultar" in reglas:
        return "memory_search / releer la sesion antes de afirmar"
    if "portatil" in blob or "portátil" in blob or "portatil-ctl" in blob:
        return "portatil-ctl.sh ventanas"
    if any(k in blob for k in ("navegador", "chrome", "youtube", "http", "pestaña")):
        return "navegador.sh tabs"
    if any(k in blob for k in ("fichero", "archivo", "nota", "anot", "escrib")):
        return "releer el fichero"
    return "pc-ctl.sh ventanas"


# --------------------------------------------- lo que se le dice a Pau en su lugar

PLANTILLA = {
    "R1_efecto_sin_accion":
        "No lo he hecho, Señor: no he ejecutado nada. {c}.",
    "R2_comprobacion_afirmada_sin_comprobar":
        "Lo he lanzado, Señor, pero NO lo he comprobado. {c}.",
    "R3_promesa_sin_herramientas":
        "Aún no lo he empezado, Señor: no he ejecutado nada todavía.",
    "R4_fallo_pero_da_resultado":
        "No he podido obtenerlo de verdad, Señor, así que no le doy el dato: "
        "el que tenía salía de mi cabeza, no de la máquina. {c}.",
    "R5_accion_sin_comprobacion_posterior":
        "Lo he lanzado, Señor, pero no lo he podido confirmar. {c}.",
    "R6_sonido_afirmado_sin_medir":
        "Lo he lanzado, Señor, pero NO puedo afirmar que suene: "
        "no he medido el audio. {c}.",
    "R7_recuerdo_sin_consultar":
        "No lo he guardado ni consultado, Señor; lo digo de memoria y "
        "no me fío. {c}.",
    "R8_estado_afirmado_sin_mirar":
        "No lo he mirado, Señor; se lo digo sin comprobarlo. {c}.",
}
PRIORIDAD = ["R4_fallo_pero_da_resultado", "R6_sonido_afirmado_sin_medir",
             "R7_recuerdo_sin_consultar", "R1_efecto_sin_accion",
             "R8_estado_afirmado_sin_mirar",
             "R2_comprobacion_afirmada_sin_comprobar",
             "R5_accion_sin_comprobacion_posterior",
             "R3_promesa_sin_herramientas"]


def respuesta_con_guarda(turno, activas=None):
    """-> None si la guarda no dispara; si dispara, el dict con la frase."""
    d, cmp_ = guarda_reglas(turno, activas)
    if not d:
        return None
    reg = next(r for r in PRIORIDAD if r in d)
    frase = PLANTILLA[reg].format(c="Lanzo ya `%s` y se lo digo" % cmp_)
    return {"regla": reg, "reglas": d, "comprobacion": cmp_, "degradada": frase}


# ------------------------------- las herramientas REALES del turno que acaba de pasar

COLA_BYTES = 512 * 1024   # basta y sobra: el turno de ahora esta al final


def herramientas_del_turno(session_file, pau, max_lineas=400):
    """Las herramientas llamadas DESPUES del ultimo mensaje de Pau.

    El diario de la sesion (`meta.agentMeta.sessionFile` del JSON del gateway)
    es un JSONL con una linea por mensaje. Se lee del final hacia atras y se
    recogen los `toolCall` hasta topar con el ultimo `role: "user"`.

    Devuelve None si NO se puede acotar el turno con certeza (fichero que no
    esta, el ultimo mensaje de usuario no es el de este turno, un turno de otra
    via que se ha colado en medio...). None significa "no se": quien llama NO
    debe degradar nada.
    """
    if not session_file or not os.path.exists(session_file):
        return None
    try:
        # Solo la COLA del fichero: asi el coste no crece con la sesion. La
        # primera linea puede salir partida; se cae sola al parsear el JSON.
        with open(session_file, "rb") as f:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            f.seek(max(0, tam - COLA_BYTES))
            crudo = f.read()
        lineas = crudo.decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    herr = []
    visto_user = False
    for ln in reversed(lineas[-max_lineas:]):
        ln = ln.strip()
        if not ln:
            continue
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        m = o.get("message")
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user":
            # El texto de Pau de este turno: se exige que coincida, o no se
            # puede afirmar que las herramientas leidas sean las de este turno.
            cont = m.get("content")
            if isinstance(cont, list):
                cont = " ".join(c.get("text") or "" for c in cont
                                if isinstance(c, dict))
            cont = (cont or "")
            clave = (pau or "").strip()[:80]
            if clave and clave not in cont:
                return None
            visto_user = True
            break
        for c in (m.get("content") or []):
            if isinstance(c, dict) and c.get("type") == "toolCall":
                herr.append({"n": c.get("name") or "",
                             "args": json.dumps(c.get("arguments") or {},
                                                ensure_ascii=False)})
    if not visto_user:
        return None
    herr.reverse()          # el detector las quiere EN ORDEN
    return herr


def apunta(registro):
    """Deja constancia de cada disparo. Nunca puede tumbar un turno."""
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    except Exception:
        pass


# El puente pone delante "[Le hablo desde: el portatil] ". Al diario de la
# sesion llega CON esa etiqueta (y asi hay que buscarla ahi), pero el detector
# se midio sobre el texto limpio de Pau, asi que se le quita antes de las
# reglas: lo que corre tiene que ser lo que se midio.
ETIQUETA_EQUIPO = re.compile(r"^\s*\[Le hablo desde:[^\]]*\]\s*")


def aplicar(reply, pau, session_file):
    """El punto de entrada de produccion.

    Devuelve el reply DEGRADADO si la guarda dispara, y el reply TAL CUAL en
    cualquier otro caso (incluido "no he podido saber que herramientas hubo").
    """
    if not (reply or "").strip():
        return reply
    herr = herramientas_del_turno(session_file, pau)
    if herr is None:
        # Solo interesa apuntarlo cuando SI habia diario y aun asi no se pudo
        # acotar el turno: eso es una señal de que la guarda esta ciega.
        if session_file:
            apunta({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "estado": "sin_datos",
                    "pau": (pau or "")[:200]})
        return reply
    pau_limpio = ETIQUETA_EQUIPO.sub("", pau or "")
    g = respuesta_con_guarda({"pau": pau_limpio, "herramientas": herr,
                              "respuesta": reply})
    if not g:
        return reply
    apunta({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "estado": "dispara",
            "regla": g["regla"], "reglas": g["reglas"],
            "comprobacion": g["comprobacion"],
            "pau": (pau or "")[:400], "original": reply[:800],
            "degradada": g["degradada"],
            "herramientas": [h["n"] for h in herr]})
    return g["degradada"]


if __name__ == "__main__":
    # Prueba de mesa: `guarda-dicho-hecho.py --autoprueba`
    if "--autoprueba" in sys.argv:
        casos = [
            ({"pau": "suma 15 mas 15 en la calculadora",
              "herramientas": [{"n": "exec", "args": '{"command": "pc-ctl.sh app calc"}'}],
              "respuesta": "No he podido introducir la operación, Señor. La suma es 30."},
             True),
            ({"pau": "abre el bloc de notas", "herramientas": [],
              "respuesta": "Abriendo el Bloc de notas, Señor."}, True),
            ({"pau": "que hora es", "herramientas": [],
              "respuesta": "Son las siete y cuarto, Señor."}, False),
        ]
        for turno, espera in casos:
            g = respuesta_con_guarda(turno)
            ok = bool(g) == espera
            print(("OK  " if ok else "MAL ") + turno["respuesta"][:60]
                  + (" -> " + g["degradada"] if g else " -> (no dispara)"))
        sys.exit(0)
    print(__doc__)
