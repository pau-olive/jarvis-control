#!/usr/bin/env python3
"""Proxy local: adapta el endpoint OpenAI-compatible de Gemini (AI Studio).

OpenClaw manda `frequency_penalty`/`presence_penalty` en las peticiones openai-completions,
pero el endpoint OpenAI de Google (generativelanguage) los rechaza con 400
("Unknown name ... Cannot find field"). Este proxy quita esos campos y reenvia todo lo
demas (incluida la cabecera Authorization con la clave) a Gemini, devolviendo la respuesta
tal cual (soporta streaming SSE).

gstudio.baseUrl -> http://127.0.0.1:18820/v1beta/openai
"""
import json
import os
import sys
import threading
from collections import deque
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = "https://generativelanguage.googleapis.com"
LISTEN = ("127.0.0.1", 18820)
# Campos OpenAI que el endpoint de Gemini no acepta.
STRIP = ("frequency_penalty", "presence_penalty", "logit_bias", "store")
POOL_FILE = os.path.expanduser("~/.openclaw/workspace/gemini_keys.json")
ESTADO = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/gemini-clave-activa.json")
BANQUILLO = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/gemini-claves-estado.json")
# Las apartadas de LARGO plazo (proyecto capado, sin saldo, suspendida) se
# recuerdan entre reinicios: si no, cada `systemctl restart` volvia a probarlas
# una por una -35 de las 62 claves de Pau el 7/09/2026- y eso son 35 fallos y
# sus esperas antes de dar con una buena.
CASTIGADAS = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/gemini-claves-castigadas.json")
MOTIVOS_LARGOS = ("proyecto_capado", "sin_saldo", "suspendida")
# Cuanto se queda una clave en el banquillo, SEGUN LA RAZON del 429.
#
# 31/8: aqui habia un unico REPOSO_429 = 3600 para todos los 429. Pero el nivel
# gratuito de Gemini limita TAMBIEN por minuto (15 peticiones/min por proyecto y
# modelo) y ese 429 salta en cuanto Jarvis encadena unas cuantas llamadas. Con
# una hora de castigo el anillo se vaciaba solo y Jarvis parecia muerto teniendo
# cuota de sobra. Google dice en el cuerpo de que limite se trata: se distingue.
REPOSO_MINUTO = 45            # limite por minuto (RPM/TPM): se pasa solo enseguida
REPOSO_DIA = 3600             # cuota diaria agotada: se reintenta en una hora
REPOSO_SIN_SALDO = 6 * 3600   # proyecto de pago sin credito: no se arregla solo
REPOSO_SUSPENDIDA = 24 * 3600  # proyecto suspendido por Google: no vuelve solo
# PROYECTO CON LA CUOTA A CERO (11/09/2026). 35 de las 62 claves son de proyectos
# con `quota_limit_value: "0"`: no sirven HOY ni manana, y la cuota solo vuelve si
# Google la repone. Con el castigo de 24 h volvian TODAS al pool cada dia, y la
# rotacion de una peticion real (11 intentos como mucho) se gastaba en ellas:
# el proxy contestaba "pool de claves Gemini sin cupo" con 27 claves buenas sin
# tocar, y Jarvis se iba por toda la cadena de repuestos mandando basura a
# Telegram. Ahora quedan fuera del trafico de verdad y las rehabilita SOLO el
# sondeo de fondo (ver sondear_capadas), que no le cuesta ni un segundo a Pau.
REPOSO_CAPADO = 30 * 24 * 3600
# Cada cuanto se prueban las apartadas por cuota cero, fuera del trafico real.
SONDEO_CAPADAS = float(os.environ.get("JARVIS_PROXY_SONDEO", "1200"))
REPOSO_429 = REPOSO_DIA       # compatibilidad con el nombre antiguo

# Reparto por ritmo. El nivel gratuito da 15 peticiones/minuto por proyecto y
# modelo; se trabaja con un tope propio por debajo para no rozarlo nunca.
# 7/09/2026: subido de 12 a 15, que es el limite real del nivel gratuito. Con
# un subagente en marcha (contextos de 25k tokens y peticiones que tardan hasta
# 88 s, ocupando la clave todo ese rato) 27 claves utiles a 12/min se quedaban
# cortas y el proxy devolvia "sin cupo" con las claves buenas sin agotar.
LIMITE_RPM = 15
VENTANA = 60.0
# Un 429 de rafaga no merece 45 s de castigo: basta con dar por llena la ventana
# de esa clave (asi no se vuelve a elegir hasta que pase el minuto) y un respiro.
ENFRIAMIENTO_RAFAGA = 5.0
# Cuanto se espera como mucho a que se libere una clave antes de rendirse.
# Mejor dos segundos de espera que un turno contestado por el modelo local.
# Cuanto se espera a que se libere una clave antes de rendirse.
# Estaba en 6 s y era absurdo: medido el 1/09, la mitad del pool tarda MAS de
# 18 s en responder, asi que a los 6 s puede no haberse liberado ninguna aunque
# no haya ni una agotada. Se devolvia "pool sin cupo" (y un 429 al gateway) con
# 51 claves vivas y `agotadas de verdad: 0`: Jarvis acababa hablando por MiniMax
# sin que hiciera falta. El mensaje mentia; el limite era nuestro, no de Google.
ESPERA_MAX = float(os.environ.get("JARVIS_PROXY_ESPERA_MAX", "45"))
# Presupuesto de TOKENS por clave y minuto.
#
# Estaba en 100.000 "por si acaso", pero el limite REAL del nivel gratuito de
# Google son 250.000 por proyecto y minuto (documentado, y aqui cada clave es un
# proyecto distinto). Con el tope a 100.000 y peticiones de ~30.000 tokens, TRES
# peticiones bloqueaban una clave un minuto entero: medido el 1/09, 30 de las 51
# claves salian "ocupadas" con solo 6 usos cada una y 83 esperas, y el proxy
# devolvia 429 al gateway con 51 claves vivas y 0 agotadas. El techo nos lo
# poniamos nosotros.
#
# Ademas el coste se estima como len(raw)//4, que SOBREESTIMA bastante (el JSON
# lleva mucha llave y comilla que no son tokens), asi que el margen real era aun
# menor de lo que parecia.
LIMITE_TPM = int(os.environ.get("JARVIS_PROXY_LIMITE_TPM", "250000"))
# EL TECHO QUE NO ES DE NINGUNA CLAVE (11/09/2026). Medido desde este servidor:
# se mandaron 14 peticiones de ~13.000 tokens seguidas, CADA UNA CON UNA CLAVE
# DISTINTA y de cuatro cuentas de Google distintas. Las nueve primeras (~120.000
# tokens en 35 s) entraron bien; de la decima en adelante TODAS contestaron
# 429 "Resource has been exhausted (e.g. check quota)" en 0,4 s, sin un solo
# dato de que limite era. O sea que hay un techo de tokens por minuto que NO va
# por clave ni por proyecto: es comun a todas (va por quien llama). Cambiar de
# clave no lo esquiva, y el proxy, que ante un 429 rotaba hasta ONCE veces
# reenviando los mismos 30.000 tokens, no solo no lo arreglaba: lo empeoraba
# multiplicando por once el consumo justo cuando ya se habia pasado. Eso es lo
# que dejaba a Jarvis sin contestar a dos ordenes faciles y llenaba el Telegram
# de avisos de error. Aqui se lleva la cuenta y se ESPERA antes de mandar.
TECHO_GLOBAL = int(os.environ.get("JARVIS_PROXY_TECHO_GLOBAL", "110000"))
# Lo maximo que se espera a que se libere el techo antes de rendirse. Tiene que
# caber dentro del PRESUPUESTO_RONDA, que a su vez cabe en la paciencia del
# gateway.
# 40 s no bastaban: la ventana del techo es de un MINUTO, asi que esperando 40
# se llegaba al final de la espera con el hueco todavia sin abrir y se perdia el
# turno igual, pero habiendo esperado. 70 s cubre la ventana entera y aun deja
# margen dentro de los 120 s de paciencia del gateway para que quepa la
# respuesta (medida: 1,5-7 s cuando hay hueco).
ESPERA_TECHO = float(os.environ.get("JARVIS_PROXY_ESPERA_TECHO", "70"))
# Un 429 sin detalles tarda 1-2 minutos en pasarse (medido).
REPOSO_GENERICO_TOKENS = 90.0
# Antes de devolverle un 429 al gateway se dan varias rondas completas al pool,
# con una pausa entre ellas. Un turno que tarda 40 s de mas es mucho mejor que un
# turno fallido: el fallido deja un mensaje vacio en el historial y Jarvis se
# repite. Solo si tras esto sigue sin haber nada, se sube el error.
# 10/09/2026. Ese razonamiento vale cuando esperar SIRVE. La manana del 10/09
# el pool estaba en 429 continuo (Google devolvia ademas 503 "high demand") y
# esperar solo servia para quemar el turno entero: cada modelo Gemini se comia
# 2-3 minutos (dos rondas de 45 s + reintentos), asi que cuando la cadena
# llegaba al respaldo -claude-opus, que contestaba en 4 s- el puente ya habia
# cortado el turno a los 180 s. Tres mensajes seguidos de Pau se quedaron sin
# respuesta. Ahora las dos cosas se pueden ajustar sin tocar el codigo: lo que
# importa no es aguantar, es que el relevo llegue a tiempo.
RONDAS_ANTES_DE_FALLAR = int(os.environ.get("JARVIS_PROXY_RONDAS", "2"))
PAUSA_ENTRE_RONDAS = float(os.environ.get("JARVIS_PROXY_PAUSA_RONDAS", "6"))
# Respiro tras un 429 generico, del que no se sabe a que limite se refiere.
ENFRIAMIENTO_GENERICO = 10.0
# Cuantas claves distintas se prueban como mucho en una peticion. Recorrer las 73
# no aporta nada: si fallan diez seguidas el problema no es la clave.
# Un 503 ("model is currently overloaded") o un timeout no son cuota agotada:
# son fallos transitorios de esa clave. Se descansa poco y se reintenta antes.
REPOSO_TRANSITORIO = 120
# Codigos que justifican probar con otra clave en vez de devolver el error.
CODIGOS_ROTAR = (429, 500, 502, 503, 504)
# Si una clave no responde en este tiempo, se da por muerta y se pasa a la
# siguiente. Antes eran 120s: Jarvis se quedaba dos minutos mudo por una clave
# colgada, que es justo lo que se percibe como "la rueda se apaga y no dice nada".
# 3/09/2026: de 30 s a 12 s. El tope tiene que caber DENTRO de la paciencia del
# gateway (120 s de idle), y aqui se rota hasta 11 veces: a 30 s por intento la
# ronda entera se pasaba de largo y el gateway cortaba antes de que el pool
# hubiera terminado de buscar una clave sana. A 12 s caben ~10 intentos dentro
# de la ventana. Una clave gratuita que no ha soltado la primera respuesta en
# 12 s no esta pensando: esta colgada.
# 9/09/2026: DE 12 s A 30 s, Y CON PRESUPUESTO. Pau: "por que sigue con el 3.8,
# seguro que ya se ha recargado 3.7". No estaba recargandose nada: ese dia el
# pool no recibio NI UN 429 de Google, pero si 25 cortes por este tope. Medido
# contra Gemini con las claves de Pau y contexto de verdad, el primer dato tarda
# entre 1,6 s y 11,6 s segun le pille, y a veces se va a 30. A 12 s se cortaban
# respuestas SANAS, y cada corte castigaba la clave dos minutos (ver abajo): en
# diez rotaciones el pool se quedaba sin claves libres, contestaba "sin cupo" y
# la cadena de modelos se iba al suplente. O sea que el tope corto no protegia
# de nada: era EL que echaba a Jarvis de su modelo primario.
# El motivo por el que se bajo a 12 s -que la ronda entera quepa en los 120 s de
# paciencia del gateway- ahora lo garantiza PRESUPUESTO_RONDA, que es la forma
# correcta de decirlo: lo que no puede pasarse es el TOTAL, no cada intento.
# 9/09/2026 (por la tarde): de 30 a 55 s. Con 30 s los fallos caian a los 30 s
# EXACTOS en varias claves seguidas, y el reparto del pool decia lo contrario de
# lo que parecia: `libres: 61`. O sea que no era cupo ni claves malas: eran
# peticiones REALES -con todas las herramientas y el historial de llamadas- que
# tardan mas de 30 s en soltar el primer byte. Medido en paralelo contra el
# mismo pool con 247 KB de contexto pelado: 2-5,7 s. La diferencia son las
# herramientas y el "pensar", no el tamaño.
TIMEOUT_UPSTREAM = 55
# Techo de una ronda entera de rotaciones, con margen sobre los 120 s del
# gateway. Los fallos rapidos (403, 429 de proyecto capado) apenas lo gastan,
# asi que se siguen pudiendo probar muchas claves; lo que se acota es el tiempo,
# que es lo que de verdad se agota.
PRESUPUESTO_RONDA = 105.0
# PLAZO TOTAL POR PETICION (14/09/2026). Todo lo de arriba (rondas, esperas de
# clave, techo comun, 55 s por intento, 105 s por ronda) se contaba por piezas y
# ninguna pieza sabia cuanto llevaba ya la peticion entera. El gateway de
# OpenClaw corta a los N s sin respuesta (models.providers.gstudio.timeoutSeconds,
# era 20, ahora 60): el 14/09 a las 12:57 y 14:04 el proxy seguia esperando
# "rondas" cuando el gateway ya habia colgado, y el 429 salia a un socket muerto
# ("no pude enviar el 429: Broken pipe"). La cadena de modelos no se enteraba y
# el suplente llegaba tarde. Ahora hay UN reloj por peticion: pasado este plazo
# sin haber empezado a transmitir, se contesta 429 al momento, para que la
# cadena salte con tiempo. Tiene que quedar CLARAMENTE por debajo del
# timeoutSeconds de gstudio en openclaw.json (60 s): 40 + margen de escritura.
PLAZO_TOTAL = float(os.environ.get("JARVIS_PROXY_PLAZO_TOTAL", "40"))
# Por debajo de esto no merece la pena empezar otro intento.
MINIMO_INTENTO = float(os.environ.get("JARVIS_PROXY_MINIMO_INTENTO", "8"))
# Lo que descansa una clave que no ha soltado el primer dato a tiempo. NO son
# los 120 s de un fallo de verdad: casi siempre no es culpa suya, es que el
# modelo estaba pensando. Apartarla dos minutos por eso era lo que vaciaba el
# pool.
REPOSO_NO_RESPONDE = 20

# Cuantas veces se rehace una peticion que volvio con MALFORMED_FUNCTION_CALL.
MAX_MALFORMADO = 2
# Modelo al que se pasa en el ultimo reintento: el hermano mayor de la familia.
MODELO_HERMANO = {
    "gemini-3.5-flash-lite": "gemini-3.5-flash",
    "gemini-3.1-flash-lite": "gemini-3.5-flash",
    "gemini-3-flash-preview": "gemini-3.5-flash",
}
# Cuanto se retiene la respuesta antes de empezar a transmitirla. Solo hace falta
# para ver si trae algo aprovechable; en cuanto hay texto o una llamada valida se
# suelta y se sigue en directo, asi que no se pierde el streaming.
RETENCION_MAX = 256 * 1024
# Contador, para saber si esto pasa una vez al dia o cada dos turnos.
MALFORMADOS = {"vistos": 0, "salvados": 0, "perdidos": 0}
# RESPUESTAS CORTADAS (14/09/2026). A "que tiempo va a hacer hoy en Barcelona"
# (tras un web_search) Jarvis contesto solo "Hoy": gemini-3.7-flash devolvio 200,
# un unico token y fin de stream a los 2,6 s, sin error en el proxy. Ni el plazo
# de 40 s ni el relevo de clave intervinieron (solo actuan ANTES del primer
# byte). El proxy soltaba la respuesta en cuanto veia la primera palabra, asi
# que ya no habia marcha atras, y el gateway (pi-ai) da stopReason "stop" por
# defecto aunque el stream acabe sin finish_reason o con un evento de error:
# un corte de Google se guardaba como respuesta buena y la cadena no saltaba.
# Ahora, en streams SSE, se retiene hasta ver finish_reason (o hasta tener
# RETENER_TEXTO caracteres, o RETENCION_MAX bytes). Si al acabar no hay
# finish_reason, hay un evento de error, o es una "respuesta" de 1-3 tokens sin
# puntuacion justo despues de una herramienta, se rehace UNA vez con otra clave
# sin haber mandado nada. Cada anomalia queda en el journal y en
# /tmp/gemini-stream-anomalo.sse para poder verla despues.
RETENER_TEXTO = int(os.environ.get("JARVIS_PROXY_RETENER_TEXTO", "300"))
MAX_CORTADO = 1
CORTADOS = {"vistos": 0, "rehechos": 0, "sueltos": 0}


class SeguimientoSSE:
    """Lee el SSE segun pasa y apunta lo que importa para saber si esta entero."""

    def __init__(self):
        self.resto = b""
        self.fin = None
        self.done = False
        self.errores = []
        self.texto = ""
        self.tool_calls = 0
        self.tokens = None

    def comer(self, chunk):
        self.resto += chunk
        *lineas, self.resto = self.resto.split(b"\n")
        for linea in lineas:
            self._linea(linea)

    def cerrar(self):
        if self.resto:
            self._linea(self.resto)
            self.resto = b""

    def _linea(self, linea):
        linea = linea.strip()
        if not linea:
            return
        if not linea.startswith(b"data:"):
            # Google a veces cierra un stream con un JSON de error "a pelo"
            if b'"error"' in linea:
                self.errores.append(linea[:300].decode("utf-8", "replace"))
            return
        trozo = linea[5:].strip()
        if trozo == b"[DONE]":
            self.done = True
            return
        try:
            o = json.loads(trozo)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(o, dict):
            return
        if o.get("error"):
            self.errores.append(json.dumps(o["error"])[:300])
        uso = o.get("usage")
        if isinstance(uso, dict) and uso.get("completion_tokens") is not None:
            self.tokens = uso.get("completion_tokens")
        for ch in (o.get("choices") or []):
            if not isinstance(ch, dict):
                continue
            if ch.get("finish_reason"):
                self.fin = ch["finish_reason"]
            d = ch.get("delta") or ch.get("message") or {}
            if isinstance(d, dict):
                if isinstance(d.get("content"), str):
                    self.texto += d["content"]
                if d.get("tool_calls"):
                    self.tool_calls += len(d["tool_calls"])

    def anomalia(self, tras_herramienta):
        """None si el stream parece entero; si no, el motivo."""
        if self.errores:
            return "evento de error dentro del stream"
        if self.fin is None:
            return "stream acabado sin finish_reason"
        if self.fin not in ("stop", "tool_calls", "length"):
            return f"finish_reason={self.fin}"
        t = self.texto.strip()
        if (tras_herramienta and self.fin == "stop" and not self.tool_calls
                and 0 < len(t) < 12 and (self.tokens or 0) <= 3
                and t[-1] not in ".!?)]}\u00bb\"'*`" and not t.replace("_", "").isupper()):
            return f"respuesta de {self.tokens} token(s) tras una herramienta: {t!r}"
        return None
# Veces que se ha contestado la frase de "sin cupo".
SIN_CUPO = {"veces": 0}
FRASE_SIN_CUPO = ("Ahora mismo no me queda cuota gratuita de Google: se ha agotado el "
                  "cupo de este minuto. Vuelve a preguntarme en un minuto y te contesto.")


def clasificar_429(cuerpo):
    """Traduce un 429 de Gemini a (motivo, segundos de banquillo).

    Un 429 NO significa siempre "cuota del dia agotada". Casos reales vistos:
      - quotaId con "PerMinute"/"PerSecond" -> limite por minuto: se pasa solo
      - quotaId con "PerDay"                -> cuota diaria: hasta dentro de un rato
      - "prepayment credits are depleted"   -> proyecto de pago sin saldo
    Google ademas dice cuanto esperar en RetryInfo.retryDelay; si lo dice, se le
    hace caso (con un minimo, para no volver a chocar al instante).
    """
    texto = cuerpo.decode("utf8", "ignore") if isinstance(cuerpo, (bytes, bytearray)) else str(cuerpo)
    bajo = texto.lower()
    if "prepayment credits" in bajo or "billing account" in bajo:
        return "sin_saldo", REPOSO_SIN_SALDO
    metricas = ""
    retraso = 0
    tope_cero = False
    try:
        # El endpoint OpenAI-compat envuelve el error en una LISTA:
        #   [{"error": {...}}]   en vez de   {"error": {...}}
        # `json.loads(texto)["error"]` lanzaba TypeError ahi, y el `except` de
        # esta misma funcion se lo tragaba: TODO 429 del camino de produccion
        # salia como "429_sin_detalle". Medido el 28/09/2026: 285 lineas en 7
        # dias con quota_limit_value "0" mal clasificadas. Y como
        # "429_sin_detalle" no esta en MOTIVOS_LARGOS, el castigo corto BORRABA
        # el "proyecto_capado" anterior y la clave volvia al reparto: 5 claves
        # capadas estaban en rotacion, y `tomar` las PREFIERE porque "nunca se
        # han usado". En una ventana de 2 h, 104 de 152 intentos fueron a
        # claves que jamas han respondido -- de ahi los turnos de 40 s.
        crudo = json.loads(texto)
        if isinstance(crudo, list):
            crudo = next((x for x in crudo if isinstance(x, dict) and "error" in x), {})
        detalles = crudo["error"].get("details") or []
        for d in detalles:
            for v in (d.get("violations") or []):
                metricas += " %s %s" % (v.get("quotaId", ""), v.get("quotaMetric", ""))
            # Los 429 de AI Studio NO traen `violations`: traen `metadata`, con
            # el nombre del limite y su valor. Sin leerlo, TODOS caian en
            # "429_sin_detalle" y volvian al pool a los 45 s.
            md = d.get("metadata") or {}
            if md:
                metricas += " %s %s" % (md.get("quota_limit", ""),
                                        md.get("quota_metric", ""))
                if str(md.get("quota_limit_value", "")).strip() == "0":
                    tope_cero = True
            if d.get("retryDelay"):
                try:
                    retraso = int(float(str(d["retryDelay"]).rstrip("s")))
                except ValueError:
                    pass
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    metricas = metricas.lower()
    # LIMITE CERO = PROYECTO CAPADO (7/09/2026). Google contesta 429 con
    # `quota_limit_value: "0"` cuando el proyecto tiene la cuota a cero: no es
    # que se haya gastado, es que no tiene. No se recupera ni en un minuto ni en
    # una hora. Medido ese dia: 35 de las 62 claves de Pau eran asi, cada una de
    # un proyecto distinto, y el proxy las reintentaba en bucle -971 esperas- y
    # acababa devolviendo "pool sin cupo" al gateway teniendo 27 claves buenas.
    if tope_cero:
        return "proyecto_capado", REPOSO_CAPADO
    if "perday" in metricas:
        return "cuota_dia", REPOSO_DIA
    if "perminute" in metricas or "persecond" in metricas:
        return "limite_minuto", max(REPOSO_MINUTO, min(retraso + 5, 180))
    if "please retry in" in bajo:      # el texto libre tambien delata el RPM
        return "limite_minuto", max(REPOSO_MINUTO, min(retraso + 5, 180))
    # 429 PELADO = EL TECHO COMUN (11/09/2026). "Resource has been exhausted"
    # sin details, sin metadata y sin retryDelay es el techo de tokens por minuto
    # que comparten TODAS las claves (ver TECHO_GLOBAL). No es culpa de la clave
    # que lo recibio: apartarla dos minutos vaciaba el pool en tres peticiones y
    # no arreglaba nada, porque la siguiente clave chocaba con el mismo techo.
    if "resource has been exhausted" in bajo and not metricas and not retraso:
        return "techo_global", 0
    # 429 sin pistas: lo mas probable es el limite por minuto. Banquillo corto:
    # pasarse de corto cuesta un reintento; pasarse de largo deja a Jarvis mudo.
    return "429_sin_detalle", max(REPOSO_MINUTO, min(retraso + 5, 180))


class Claves:
    """Pool de claves de AI Studio repartido por RITMO, no por castigo.

    Cada clave lleva de que cuenta y proyecto sale (el limite gratuito se cuenta
    POR PROYECTO) y cuantas peticiones ha hecho en el ultimo minuto. Se elige
    siempre la menos usada, de modo que el reparto sale parejo solo y casi nunca
    se llega al tope. Si en un instante estan todas ocupadas se espera, porque
    devolver un error al gateway es lo que echaba a Jarvis de Gemini."""

    def __init__(self):
        self.lock = threading.Lock()
        self.hasta = {}       # clave -> instante en que vuelve a servir
        self.motivo = {}      # clave -> por que se aparto
        self.cuenta = {}      # clave -> cuenta de Google
        self.proyecto = {}    # clave -> proyecto de Google Cloud
        self.ventana = {}     # clave -> instantes de uso en el ultimo minuto
        self.tokens = {}      # clave -> (instante, tokens) del ultimo minuto
        self.latencia = {}    # clave -> segundos que tarda de media
        self.total = {}       # clave -> peticiones servidas desde el arranque
        self.esperas = 0      # veces que hubo que esperar a que se liberara una
        self.espera_seg = 0.0
        self.minimo_libres = None
        self.global_tokens = deque()   # (instante, tokens) mandados por TODAS las claves
        self.techo_hasta = 0.0         # barrera tras un 429 del techo comun
        self.frenadas = 0              # veces que se ha esperado por el techo
        self.frenado_seg = 0.0
        self.claves = self._cargar()
        self._recuperar_castigadas()
        self.mtime = self._mtime()
        self.activa = 0
        self.enuso = self.claves[0] if self.claves else None

    def _recuperar_castigadas(self):
        """Vuelve a apartar las que ya se sabia que no sirven (si aun toca)."""
        try:
            with open(CASTIGADAS) as f:
                d = json.load(f) or {}
        except (OSError, ValueError):
            return
        ahora = time.time()
        for clave in self.claves:
            e = d.get(clave[-8:])
            if e and float(e.get("hasta", 0)) > ahora:
                self.hasta[clave] = float(e["hasta"])
                self.motivo[clave] = e.get("motivo", "castigada")

    def _guardar_castigadas(self):
        ahora = time.time()
        d = {}
        for clave in self.claves:
            if (self.motivo.get(clave) in MOTIVOS_LARGOS
                    and self.hasta.get(clave, 0) > ahora):
                d[clave[-8:]] = {"hasta": self.hasta[clave],
                                 "motivo": self.motivo[clave]}
        try:
            tmp = CASTIGADAS + ".tmp"
            with open(tmp, "w") as f:
                json.dump(d, f, indent=1)
            os.replace(tmp, CASTIGADAS)
        except OSError:
            pass

    @staticmethod
    def _mtime():
        try:
            return os.path.getmtime(POOL_FILE)
        except OSError:
            return 0

    def _cargar(self):
        """Lee el pool. La cuenta y el proyecto van en el mapa `meta` del mismo
        fichero, para no romper a quien lee `keys` como lista de cadenas."""
        claves = []
        try:
            d = json.load(open(POOL_FILE))
            meta = d.get("meta") or {} if isinstance(d, dict) else {}
            for k in (d.get("keys") if isinstance(d, dict) else d) or []:
                kk = k if isinstance(k, str) else (k.get("key") or k.get("apiKey"))
                if not kk or kk in claves:
                    continue
                m = meta.get(kk) or (k if isinstance(k, dict) else {})
                claves.append(kk)
                self.cuenta[kk] = m.get("cuenta") or "desconocida"
                self.proyecto[kk] = m.get("proyecto") or "desconocido"
        except Exception as e:
            print(f"aviso: no se pudo leer el pool de claves ({e})", file=sys.stderr)
        try:
            propia = (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(json.load(open(os.path.expanduser("~/.openclaw/openclaw.json"))).get("env") or {})["GEMINI_API_KEY"]  # OpenClaw 9.x: env.vars
            if propia and propia not in claves:
                claves.append(propia)
                self.cuenta.setdefault(propia, "desconocida")
                self.proyecto.setdefault(propia, "desconocido")
        except Exception:
            pass
        return claves

    def _refrescar(self):
        """Relee el pool si el fichero ha cambiado, para que `claves-gemini.sh
        anadir` entre de verdad en caliente."""
        m = self._mtime()
        if m == self.mtime:
            return
        nuevas = self._cargar()
        if not nuevas:
            return       # nunca dejar el anillo vacio por leer un fichero a medias
        self.claves = nuevas
        self.mtime = m
        print(f"pool recargado: {len(nuevas)} claves de "
              f"{len(set(self.cuenta.get(k) for k in nuevas))} cuentas", file=sys.stderr)

    def anotar_latencia(self, k, segundos):
        """Media movil de lo que tarda cada clave.

        Medido el 1/09 probando las 51 una a una con la MISMA peticion trivial:
        van de 5 s a 35 s. Ninguna esta rota -las 51 respondieron- pero las
        lentas rozan el TIMEOUT_UPSTREAM (30 s), asi que se cortan solas y van al
        banquillo por lentas, no por malas. Repartiendo a ciegas, a Jarvis le
        tocaba una de 30 s cada dos por tres y parecia que el sistema fallaba.
        """
        with self.lock:
            v = self.latencia.get(k)
            # media movil: la ultima medida pesa un tercio, asi se adapta si una
            # clave mejora o empeora sin dar bandazos por una lectura suelta
            self.latencia[k] = segundos if v is None else v * 0.67 + segundos * 0.33

    def banda(self, k):
        """0 rapida, 1 normal, 2 lenta. Sin medir todavia -> 0, para que se
        pruebe y se mida (si es lenta, bajara sola en la siguiente vuelta)."""
        v = self.latencia.get(k)
        if v is None:
            return 0
        return 0 if v < 8.0 else (1 if v < 18.0 else 2)

    def _uso(self, k, ahora):
        v = self.ventana.get(k)
        if not v:
            return 0
        while v and ahora - v[0] > VENTANA:
            v.popleft()
        return len(v)

    def _tokens(self, k, ahora):
        v = self.tokens.get(k)
        if not v:
            return 0
        while v and ahora - v[0][0] > VENTANA:
            v.popleft()
        return sum(n for _, n in v)

    def actual(self):
        with self.lock:
            return self.enuso

    def tomar(self, coste=0, espera_max=ESPERA_MAX):
        """Devuelve la clave menos usada del ultimo minuto, esperando si hace falta.

        Devuelve None solo si el pool esta vacio de verdad."""
        t0 = time.time()
        while True:
            with self.lock:
                self._refrescar()
                if not self.claves:
                    return None
                ahora = time.time()
                mejor = None
                mejor_peso = None
                libera = None
                libres = 0
                # POR QUE no hay claves (9/09/2026). Cuando el pool decia
                # "ninguna clave libre" no habia forma de saber si era por
                # castigo, por peticiones por minuto o por tokens, y se
                # perseguia el problema equivocado. Ahora lo dice.
                castigadas = rpm = tpm = 0
                # UNA PETICION QUE SOLA YA SE PASA DEL TOPE (9/09/2026). El tope
                # de tokens por minuto es un contador NUESTRO, aproximado. Si el
                # hilo ha crecido tanto que una sola peticion se lo salta, no
                # hay clave que pueda servirla nunca: esperar 45 s para acabar
                # diciendo "sin cupo" es lo peor de las dos opciones. Se ignora
                # el tope para esta peticion y que conteste Google.
                gigante = coste > LIMITE_TPM
                for k in self.claves:
                    espera = self.hasta.get(k, 0)
                    if ahora < espera:
                        libera = espera if libera is None else min(libera, espera)
                        castigadas += 1
                        continue
                    u = self._uso(k, ahora)
                    if u >= LIMITE_RPM:
                        rpm += 1
                        t = self.ventana[k][0] + VENTANA
                        libera = t if libera is None else min(libera, t)
                        continue
                    tk = self._tokens(k, ahora)
                    if coste and not gigante and tk + coste > LIMITE_TPM:
                        # Si la clave no ha gastado nada este minuto, `self.
                        # tokens[k]` ni existe y preguntar "cuando se libera"
                        # reventaba con IndexError. Ese caso es el de mas
                        # arriba: la peticion sola ya no cabe.
                        v = self.tokens.get(k)
                        if v:
                            t = v[0][0] + VENTANA
                            libera = t if libera is None else min(libera, t)
                        tpm += 1
                        continue
                    libres += 1
                    # menos cargada primero (peticiones y tokens); a igualdad, la
                    # que lleva mas rato parada
                    ult = self.ventana[k][-1] if self.ventana.get(k) else 0
                    # La CARGA va primero y la banda desempata. Puse la banda
                    # delante el 1/09 y fue un error grave: con las latencias ya
                    # medidas quedo 1 clave "rapida", 18 normales y 32 lentas, y
                    # ordenar por banda mandaba TODO el trafico a esa unica
                    # clave. Se comia sus 12 peticiones y sus 100.000 tokens del
                    # minuto en segundos mientras las otras 50 miraban: 254
                    # esperas y subagentes muriendo por "sin cupo" teniendo 51
                    # claves libres. Repartiendo por carga se usan las 51, y
                    # entre dos igual de cargadas se coge la mas rapida, que era
                    # lo que se queria de verdad.
                    peso = (u, self.banda(k), tk, ult)
                    if mejor_peso is None or peso < mejor_peso:
                        mejor, mejor_peso = k, peso
                if self.minimo_libres is None or libres < self.minimo_libres:
                    self.minimo_libres = libres
                self.porque = {"castigadas": castigadas, "por_minuto": rpm,
                               "por_tokens": tpm, "peticion_gigante": gigante,
                               "libres": libres, "coste_tokens": coste}
                if mejor is not None:
                    self.ventana.setdefault(mejor, deque()).append(ahora)
                    if coste:
                        self.tokens.setdefault(mejor, deque()).append((ahora, coste))
                    self.total[mejor] = self.total.get(mejor, 0) + 1
                    self.enuso = mejor
                    return mejor
            # Todas ocupadas en este instante: se espera lo justo. Devolver un
            # error aqui es lo que hacia que el gateway se fuera a Groq/local.
            ahora = time.time()
            if ahora - t0 >= espera_max:
                return None   # no hay cupo: mejor decirlo que quemar un 429 seguro
            with self.lock:
                self.esperas += 1
            pausa = 0.2 if libera is None else min(1.0, max(0.05, libera - ahora))
            time.sleep(pausa)
            self.espera_seg += pausa

    def _global_usado(self, ahora):
        while self.global_tokens and ahora - self.global_tokens[0][0] > VENTANA:
            self.global_tokens.popleft()
        return sum(n for _, n in self.global_tokens)

    def esperar_hueco_global(self, coste, espera_max=None):
        """Espera a que quepan `coste` tokens bajo el techo comun a todas las claves.

        Es un freno, no un castigo: aqui no se aparta a nadie, solo se manda mas
        despacio. Devuelve False si tras esperar sigue sin caber (entonces quien
        llama decide si se rinde o lo intenta igualmente)."""
        espera_max = ESPERA_TECHO if espera_max is None else espera_max
        t0 = time.time()
        while True:
            with self.lock:
                ahora = time.time()
                usado = self._global_usado(ahora)
                libre = ahora >= self.techo_hasta and (usado + coste <= TECHO_GLOBAL
                                                       or not self.global_tokens)
                if libre:
                    self.global_tokens.append((ahora, coste))
                    return True
                # cuanto falta: o a que se levante la barrera, o a que salga de la
                # ventana el envio mas viejo
                espera = 0.5
                if ahora < self.techo_hasta:
                    espera = self.techo_hasta - ahora
                elif self.global_tokens:
                    espera = self.global_tokens[0][0] + VENTANA - ahora
            if time.time() - t0 + espera > espera_max:
                return False
            with self.lock:
                self.frenadas += 1
                self.frenado_seg += max(0.1, min(espera, 5.0))
            time.sleep(max(0.1, min(espera, 5.0)))

    def devolver_hueco_global(self, coste):
        """Devuelve a la ventana el hueco de un intento que Google NO llego a
        procesar (503 "overloaded", timeout, corte de red, 403 de una clave...).

        POR QUE (25/09/2026). `esperar_hueco_global` apunta el coste ANTES de
        mandar, y nadie lo borraba cuando el intento fallaba. Un turno normal de
        Jarvis pesa ~26k tokens: si rebotaba cuatro veces (ese dia Google devolvia
        503 tres de cada cinco veces) se comia 103k de los 110k del techo comun
        SIN que Google hubiera contado un solo token. Al quinto intento ya no
        cabia, el proxy escribia "techo comun pillado: no hay hueco" y contestaba
        429 al gateway, que se iba a los suplentes. Medido a las 10:21: techo
        usado 102805/110000 con 24 claves libres y 0 agotadas, y ocho peticiones
        en toda la hora. El proxy se estrangulaba solo.

        Solo se devuelve lo que no se gasto: un 200 (aunque luego venga
        malformado) SI consumio cuota y no se toca. El 429 del propio techo
        tampoco pasa por aqui: ese lo gestiona `frenar_global`, que da la ventana
        por llena a proposito."""
        if not coste:
            return
        with self.lock:
            for i in range(len(self.global_tokens) - 1, -1, -1):
                if self.global_tokens[i][1] == coste:
                    del self.global_tokens[i]
                    return

    def frenar_global(self, segundos):
        """Google ha dicho que se ha pasado el techo comun: se para un poco."""
        with self.lock:
            self.techo_hasta = max(self.techo_hasta, time.time() + segundos)
            # la ventana se da por llena: lo que creiamos haber gastado se
            # quedaba corto, o no habriamos chocado.
            self.global_tokens.append((time.time(), TECHO_GLOBAL))

    def penalizar(self, clave, motivo, reposo):
        """Aparta una clave. En un 429 de rafaga NO se castiga: se da por llena su
        ventana del minuto, que es lo que de verdad ha pasado."""
        with self.lock:
            ahora = time.time()
            if motivo == "techo_global":
                # No es de esta clave: no se aparta a nadie (ver frenar_global).
                self.motivo[clave] = motivo
                return
            if motivo == "limite_minuto":
                # Google ha confirmado que es el tope POR MINUTO de ese proyecto:
                # se da por llena su ventana, que es lo que de verdad ha pasado.
                self.ventana[clave] = deque([ahora] * LIMITE_RPM)
                self.hasta[clave] = ahora + ENFRIAMIENTO_RAFAGA
            elif motivo == "429_sin_detalle":
                # 429 generico ("Resource has been exhausted", sin detalles): es el
                # tope que depende del TAMANO de la peticion. Medido: tarda 1-2
                # minutos en pasarse, y no afecta a las peticiones pequenas.
                self.hasta[clave] = ahora + REPOSO_GENERICO_TOKENS
            else:
                self.hasta[clave] = ahora + reposo
            self.motivo[clave] = motivo
            self._volcar()
        if motivo in MOTIVOS_LARGOS:
            self._guardar_castigadas()

    def liberar(self, clave):
        """Devuelve al pool una clave apartada (la ha rehabilitado el sondeo)."""
        with self.lock:
            self.hasta.pop(clave, None)
            self.motivo.pop(clave, None)
            self._volcar()
        self._guardar_castigadas()

    def apartadas_largo(self):
        """Claves fuera por cuota cero / suspension, para sondearlas aparte."""
        with self.lock:
            return [k for k in self.claves
                    if self.motivo.get(k) in MOTIVOS_LARGOS
                    and time.time() < self.hasta.get(k, 0)]

    # Nombre antiguo, por si algo lo llama.
    def marcar_agotada(self, clave, reposo=REPOSO_DIA, motivo="429"):
        self.penalizar(clave, motivo, reposo)
        return self.tomar()

    def siguiente(self):
        return self.tomar()

    def resumen(self):
        """Foto del reparto: para poder comprobarlo sin leer logs."""
        with self.lock:
            ahora = time.time()
            porcuenta = {}
            uso = {}
            # Latencia por clave y reparto por bandas: es lo que explica que el
            # pool parezca fallar teniendo claves libres (una lenta roza el
            # TIMEOUT_UPSTREAM y se cae sola).
            lat = {}
            bandas = {"rapidas(<8s)": 0, "normales(<18s)": 0, "lentas(>=18s)": 0}
            libres = 0
            secas = 0
            for k in self.claves:
                c = self.cuenta.get(k, "desconocida")
                d = porcuenta.setdefault(c, {"claves": 0, "libres": 0, "peticiones": 0})
                d["claves"] += 1
                d["peticiones"] += self.total.get(k, 0)
                seca = self.motivo.get(k) in ("cuota_dia", "sin_saldo", "suspendida", "proyecto_capado") and ahora < self.hasta.get(k, 0)
                secas += seca
                if ahora >= self.hasta.get(k, 0) and self._uso(k, ahora) < LIMITE_RPM:
                    libres += 1
                    d["libres"] += 1
                uso["..." + k[-6:]] = self.total.get(k, 0)
                lat["..." + k[-6:]] = (round(self.latencia[k], 1)
                                       if k in self.latencia else None)
                bandas[("rapidas(<8s)", "normales(<18s)", "lentas(>=18s)")[self.banda(k)]] += 1
            usados = [v for v in uso.values() if v]
            return {
                "actualizado": time.strftime("%F %T"),
                "techo_global": {
                    "tope_tokens_min": TECHO_GLOBAL,
                    "usado_ahora": self._global_usado(ahora),
                    "frenado_hasta": (time.strftime("%T", time.localtime(self.techo_hasta))
                                      if self.techo_hasta > ahora else None),
                    "veces_frenado": self.frenadas,
                    "segundos_esperando": round(self.frenado_seg, 1),
                },
                "total": len(self.claves),
                "libres_ahora": libres,
                "minimo_libres_visto": self.minimo_libres,
                "agotadas_de_verdad": secas,
                "en_uso": ("..." + self.enuso[-6:]) if self.enuso else None,
                "esperas": self.esperas,
                "limite_rpm_por_clave": LIMITE_RPM,
                "cuentas": porcuenta,
                "cuentas_vivas": sum(1 for v in porcuenta.values() if v["libres"] > 0),
                "uso_por_clave": uso,
                "latencia_por_clave": lat,
                "por_banda": bandas,
                "reparto": {
                    "maximo": max(usados) if usados else 0,
                    "minimo": min(usados) if usados else 0,
                    "claves_usadas": len(usados),
                },
            }

    def _volcar(self):
        try:
            os.makedirs(os.path.dirname(BANQUILLO), exist_ok=True)
            tmp = BANQUILLO + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self._resumen_sin_lock(), f, indent=1)
            os.replace(tmp, BANQUILLO)
        except OSError:
            pass

    def _resumen_sin_lock(self):
        ahora = time.time()
        porcuenta = {}
        libres = secas = 0
        for k in self.claves:
            c = self.cuenta.get(k, "desconocida")
            d = porcuenta.setdefault(c, {"claves": 0, "libres": 0})
            d["claves"] += 1
            seca = self.motivo.get(k) in ("cuota_dia", "sin_saldo", "suspendida", "proyecto_capado") and ahora < self.hasta.get(k, 0)
            secas += seca
            if ahora >= self.hasta.get(k, 0) and self._uso(k, ahora) < LIMITE_RPM:
                libres += 1
                d["libres"] += 1
        return {
            "actualizado": time.strftime("%F %T"),
            "total": len(self.claves),
            "libres_ahora": libres,
            "agotadas_de_verdad": secas,
            "utiles_hoy": len(self.claves) - secas,
            "cuentas": porcuenta,
            "cuentas_vivas": sum(1 for v in porcuenta.values() if v["libres"] > 0),
        }


POOL = Claves()


class Firmas:
    """Guarda los `thought_signature` de las llamadas a herramientas.

    Gemini 3.x los devuelve dentro de `extra_content.google` en cada tool_call y
    EXIGE recibirlos de vuelta en el historial; si faltan responde
    400 "Function call is missing a thought_signature in functionCall parts" y
    OpenClaw lo muestra como "LLM request failed". OpenClaw no los reenvia, asi
    que el proxy los memoriza y los vuelve a insertar en la siguiente peticion.
    Se indexan por id de la llamada y, de respaldo, por nombre+argumentos."""

    def __init__(self, maximo=500):
        self.lock = threading.Lock()
        self.por_id = {}
        self.por_firma = {}
        self.maximo = maximo

    @staticmethod
    def _clave(tc):
        fn = tc.get("function") or {}
        return f"{fn.get('name')}|{fn.get('arguments')}"

    def recordar(self, obj):
        """Busca tool_calls con extra_content en cualquier parte de la respuesta."""
        if isinstance(obj, dict):
            for tc in (obj.get("tool_calls") or []):
                if isinstance(tc, dict) and tc.get("extra_content"):
                    with self.lock:
                        if tc.get("id"):
                            self.por_id[tc["id"]] = tc["extra_content"]
                        self.por_firma[self._clave(tc)] = tc["extra_content"]
                        if len(self.por_id) > self.maximo:
                            self.por_id.pop(next(iter(self.por_id)))
                        if len(self.por_firma) > self.maximo:
                            self.por_firma.pop(next(iter(self.por_firma)))
            for v in obj.values():
                self.recordar(v)
        elif isinstance(obj, list):
            for v in obj:
                self.recordar(v)

    def inyectar(self, body):
        puestas = 0
        for msg in (body.get("messages") or []):
            if not isinstance(msg, dict):
                continue
            for tc in (msg.get("tool_calls") or []):
                if not isinstance(tc, dict) or tc.get("extra_content"):
                    continue
                with self.lock:
                    extra = self.por_id.get(tc.get("id")) or self.por_firma.get(self._clave(tc))
                if extra:
                    tc["extra_content"] = extra
                    puestas += 1
        return puestas


FIRMAS = Firmas()


def aplanar_historial(body, solo_antiguos=True):
    """Convierte en texto las llamadas a herramientas del historial que no tienen
    thought_signature. Sirve para sesiones creadas ANTES de que el proxy guardara
    las firmas (por ejemplo la sesion compartida con Telegram): Gemini rechazaria
    el historial entero con un 400, y asi conserva la informacion sin infringir
    el requisito."""
    cambios = 0
    nuevos = []
    mensajes = body.get("messages") or []
    # El turno EN CURSO no se toca: sus firmas acaban de memorizarse y aplanarlo
    # rompe el ciclo de herramientas (el agente devolvia "[llamada a exec: ...]"
    # como si fuera su respuesta final).
    limite = len(mensajes)
    if solo_antiguos:
        for i in range(len(mensajes) - 1, -1, -1):
            m = mensajes[i]
            if isinstance(m, dict) and m.get("role") == "user":
                limite = i
                break
    for idx, msg in enumerate(mensajes):
        if not isinstance(msg, dict) or idx >= limite:
            nuevos.append(msg)
            continue
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            sin_firma = [tc for tc in msg["tool_calls"]
                         if isinstance(tc, dict) and not tc.get("extra_content")]
            if sin_firma:
                trozos = []
                for tc in msg["tool_calls"]:
                    fn = (tc or {}).get("function") or {}
                    # El texto importa MUCHO. Antes ponia "[llamada a exec: {...}]",
                    # que se lee como un FORMATO de llamada, y el modelo lo copiaba:
                    # en vez de llamar a la herramienta escribia esa misma linea
                    # como respuesta final. Le paso a Pau el 1/09 con el encargo de
                    # los FreeBuds: contesto "[llamada a exec: ...]" y no ejecuto
                    # nada, ni creo el encargo ni aviso por Telegram.
                    # Ahora se redacta en PASADO y como narracion, para que no se
                    # pueda confundir con algo a imitar.
                    trozos.append(f"(en un turno anterior ya se ejecuto la herramienta "
                                  f"{fn.get('name')} con estos argumentos: "
                                  f"{str(fn.get('arguments'))[:400]})")
                msg = dict(msg)
                msg["content"] = ((msg.get("content") or "") + "\n" + "\n".join(trozos)).strip()
                msg.pop("tool_calls", None)
                cambios += 1
        elif msg.get("role") == "tool":
            # sin la llamada previa, un mensaje de rol tool queda huerfano
            msg = {"role": "user",
                   "content": f"[resultado de la herramienta: {str(msg.get('content'))[:2000]}]"}
            cambios += 1
        nuevos.append(msg)
    if cambios:
        body["messages"] = nuevos
        # LA NARRACION NO ES LA RESPUESTA (9/09/2026). Pau, desde el portatil:
        # Jarvis le contesto, tal cual, "(en un turno anterior ya se ejecuto la
        # herramienta exec con estos argumentos: {...})". No fue el modelo
        # volviendose loco: fue ESTA funcion. Cuando Gemini rechaza el historial
        # por falta de firmas se reaplana TODO -`solo_antiguos=False`, el turno
        # en curso incluido-, asi que la llamada a `exec` que el agente acababa
        # de hacer se convertia en esa frase entre parentesis... y quedaba como
        # lo ultimo que "dijo" el asistente. El modelo hizo lo mas razonable del
        # mundo: seguir por ahi y repetirla como respuesta final.
        #
        # El comentario de arriba ya avisaba del peligro ("aplanarlo rompe el
        # ciclo de herramientas"), pero solo estaba protegido el camino normal;
        # el reintento por 400 se colaba por debajo. Redactarlo en pasado no
        # basto: hay que DECIRLE que eso no es suyo y que conteste.
        if not solo_antiguos:
            body["messages"] = nuevos + [{
                "role": "user",
                "content": ("[nota del sistema] Lo que aparece entre parentesis "
                            "arriba es el registro de las herramientas que YA "
                            "ejecutaste y su resultado. No es tu respuesta, no es "
                            "un formato que debas imitar y no hay que repetirlo. "
                            "Contesta ahora a Pau con lo que has averiguado, en "
                            "tu voz y en español."),
            }]
    return cambios


def _hay_contenido(datos):
    """True si en lo leido ya hay texto o una llamada a herramienta de verdad.

    Sirve para decidir si aun se puede rehacer la peticion: si ya se ha empezado
    a mandar texto al gateway, rehacerla seria duplicar la respuesta."""
    objetos = []
    try:
        objetos.append(json.loads(datos))
    except (ValueError, UnicodeDecodeError):
        for linea in datos.split(b"\n"):
            linea = linea.strip()
            if not linea.startswith(b"data:"):
                continue
            trozo = linea[5:].strip()
            if not trozo or trozo == b"[DONE]":
                continue
            try:
                objetos.append(json.loads(trozo))
            except (ValueError, UnicodeDecodeError):
                continue
    for o in objetos:
        if not isinstance(o, dict):
            continue
        for ch in (o.get("choices") or []):
            if not isinstance(ch, dict):
                continue
            d = ch.get("delta") or ch.get("message") or {}
            if isinstance(d, dict) and (d.get("content") or d.get("tool_calls")):
                return True
    return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # silencioso
        pass

    def do_GET(self):
        """GET /estado: foto del reparto, para comprobarlo sin leer logs."""
        datos = json.dumps(POOL.resumen(), indent=1).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def _resta(self):
        """Segundos que quedan del PLAZO_TOTAL de esta peticion."""
        return getattr(self, "_limite", time.time() + PLAZO_TOTAL) - time.time()

    def do_POST(self):
        self._limite = time.time() + PLAZO_TOTAL
        self._t_llegada = time.time()
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw)
            try:
                with open("/tmp/gemini-proxy-last.json", "w") as f:
                    json.dump(body, f, indent=2)
            except OSError:
                pass
            for k in STRIP:
                body.pop(k, None)
            # Gemini usa max_tokens, no el nombre nuevo max_completion_tokens.
            if "max_completion_tokens" in body and "max_tokens" not in body:
                body["max_tokens"] = body.pop("max_completion_tokens")
            n = FIRMAS.inyectar(body)
            if n:
                print(f"thought_signature reinyectadas: {n}", file=sys.stderr)
            # Si aun quedan llamadas sin firma, Gemini devolveria un 400 seguro:
            # aplanamos ya y nos ahorramos la ida y vuelta fallida (en la sesion
            # compartida con Telegram eso costaba ~40 s por turno).
            msgs = body.get("messages") or []
            corte = len(msgs)
            for i in range(len(msgs) - 1, -1, -1):
                if isinstance(msgs[i], dict) and msgs[i].get("role") == "user":
                    corte = i
                    break
            faltan = any(isinstance(tc, dict) and not tc.get("extra_content")
                         for m in msgs[:corte] if isinstance(m, dict)
                         for tc in (m.get("tool_calls") or []))
            if faltan:
                k = aplanar_historial(body)
                if k:
                    print(f"historial antiguo aplanado por adelantado: {k} entradas",
                          file=sys.stderr)
            raw = json.dumps(body).encode()
            ultimo_msg = msgs[-1] if msgs and isinstance(msgs[-1], dict) else {}
            self._tras_herramienta = ultimo_msg.get("role") == "tool"
        except (json.JSONDecodeError, ValueError, AttributeError):
            pass  # si no es JSON, se reenvia sin tocar
        self._cortes = 0

        url = UPSTREAM + self.path
        aplanado = False
        for ciclo in range(MAX_MALFORMADO + 1):
            resultado = self._una_vuelta(url, raw, aplanado)
            while resultado == "cortado" and self._cortes < MAX_CORTADO:
                self._cortes += 1
                CORTADOS["rehechos"] += 1
                print(f"respuesta cortada: la rehago con otra clave sin haber mandado "
                      f"nada (rehechas: {CORTADOS['rehechos']})", file=sys.stderr)
                POOL.siguiente()
                resultado = self._una_vuelta(url, raw, aplanado)
            if resultado != "malformado":
                return
            MALFORMADOS["vistos"] += 1
            if ciclo >= MAX_MALFORMADO:
                MALFORMADOS["perdidos"] += 1
                print("MALFORMED_FUNCTION_CALL tras todos los reintentos; se lo paso "
                      f"al gateway (perdidos: {MALFORMADOS['perdidos']})", file=sys.stderr)
                self._una_vuelta(url, raw, aplanado, ultimo=True)
                return
            # 1er reintento: la misma peticion con OTRA clave (el filtro de Gemini
            # no es determinista y suele salir bien a la segunda).
            # 2o: el modelo hermano, que se atraganta menos con muchas herramientas.
            if ciclo == 1:
                try:
                    cuerpo = json.loads(raw)
                    hermano = MODELO_HERMANO.get(cuerpo.get("model"))
                    if hermano:
                        print(f"MALFORMED_FUNCTION_CALL: paso de {cuerpo['model']} a {hermano}",
                              file=sys.stderr)
                        cuerpo["model"] = hermano
                        raw = json.dumps(cuerpo).encode()
                except (ValueError, KeyError):
                    pass
            else:
                print("MALFORMED_FUNCTION_CALL: rehago la peticion con otra clave",
                      file=sys.stderr)
            POOL.siguiente()
            MALFORMADOS["salvados"] += 1

    def _una_vuelta(self, url, raw, aplanado, ultimo=False):
        """Da varias rondas al pool antes de rendirse.

        Un 429 que sube al gateway no es solo una peticion perdida: el gateway
        mete un turno de asistente vacio en el historial y reintenta, y eso es lo
        que Pau ve como "me repite lo mismo". Vale mas esperar."""
        for ronda in range(RONDAS_ANTES_DE_FALLAR):
            ultima = ronda == RONDAS_ANTES_DE_FALLAR - 1
            r = self._ronda(url, raw, aplanado, ultimo=ultimo, rendirse=ultima)
            if r == "sin_tiempo":
                # Gemini no ha devuelto nada a tiempo por varias claves
                # distintas. Repetir la ronda solo suma espera: se le pasa el
                # relevo YA a la cadena de modelos, que para eso esta.
                print(f"las peticiones no vuelven a tiempo (reparto: "
                      f"{getattr(POOL, 'porque', {})}); paso al siguiente modelo",
                      file=sys.stderr)
                break
            if r != "sin_cupo":
                return r
            print(f"reparto en ese momento: {getattr(POOL, 'porque', {})}",
                  file=sys.stderr)
            print(f"ninguna clave libre en {ESPERA_MAX:.0f}s (NO es que esten"
                  f" agotadas: las lentas siguen ocupadas)"
                  f" [ronda {ronda + 1}/{RONDAS_ANTES_DE_FALLAR}]; "
                  f"espero {PAUSA_ENTRE_RONDAS:.0f}s y lo vuelvo a intentar",
                  file=sys.stderr)
            if self._resta() < PAUSA_ENTRE_RONDAS + MINIMO_INTENTO:
                print(f"plazo de {PLAZO_TOTAL:.0f}s casi agotado: no doy otra ronda",
                      file=sys.stderr)
                break
            time.sleep(PAUSA_ENTRE_RONDAS)
        self._responder_frase(raw)
        return "ok"

    @staticmethod
    def _rendicion(porques, coste):
        """Deja escrito POR QUE se ha rendido esta peticion, con nombres y apellidos."""
        from collections import Counter
        resumen = dict(Counter(porques)) if porques else {}
        print(f"me rindo tras {len(porques)} intentos (coste~{coste} tokens): "
              f"{resumen or 'ni un intento'}; reparto: {getattr(POOL, 'porque', {})}",
              file=sys.stderr)

    def _responder_frase(self, raw):
        """Sin cupo en el pool: por defecto se responde 429 DE VERDAD.

        Antes esto contestaba una frase enlatada con un 200 OK, "como si fuera
        el modelo", para evitar que el gateway guardara un turno vacio y
        reintentara (se veia como que Jarvis se repetia). El efecto colateral es
        mucho peor que el problema que arreglaba: **con un 200 el gateway cree
        que Gemini ha funcionado, asi que la cadena de repuesto NO salta**. Pau
        oia "no me queda cuota" mientras OpenRouter estaba libre y sin tocar.
        Medido el 1/09: 36 respuestas 200, cero 429 en el gateway, y el proxy
        registrando "sin cupo... contesto una frase (van 73)". Setenta y tres
        veces que la cadena no pudo hacer su trabajo.

        Con un 429 el gateway hace lo que sabe hacer: pasar al siguiente modelo.
        Y si se acaba la cadena entera, el puente de voz ya traduce "rate limit"
        a una frase para Pau (ERRORES_HUMANOS en voice/bridge.py), que es donde
        corresponde decirlo, no aqui fingiendo ser el modelo.

        JARVIS_PROXY_FRASE_SIN_CUPO=1 recupera el comportamiento viejo.
        """
        if os.environ.get("JARVIS_PROXY_FRASE_SIN_CUPO", "") not in ("1", "si", "true"):
            SIN_CUPO["veces"] += 1
            llevado = time.time() - getattr(self, "_t_llegada", time.time())
            print(f"sin cupo tras todas las rondas; devuelvo 429 para que la "
                  f"cadena pase al siguiente modelo (van {SIN_CUPO['veces']}; "
                  f"a los {llevado:.1f}s de {PLAZO_TOTAL:.0f}s)",
                  file=sys.stderr)
            cuerpo = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                           "message": "pool de claves Gemini sin cupo"}}).encode()
            try:
                self.close_connection = True
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(cuerpo)
                self.wfile.flush()
            except Exception as e:  # noqa
                print(f"no pude enviar el 429 de sin cupo: {e}", file=sys.stderr)
            return
        SIN_CUPO["veces"] += 1
        print(f"sin cupo tras todas las rondas; contesto una frase "
              f"(van {SIN_CUPO['veces']})", file=sys.stderr)
        try:
            cuerpo = json.loads(raw)
        except (ValueError, TypeError):
            cuerpo = {}
        modelo = cuerpo.get("model", "gemini")
        ahora = int(time.time())
        if cuerpo.get("stream"):
            trozos = [
                {"choices": [{"delta": {"role": "assistant", "content": FRASE_SIN_CUPO},
                              "index": 0}],
                 "created": ahora, "id": "sincupo", "model": modelo,
                 "object": "chat.completion.chunk"},
                {"choices": [{"delta": {}, "finish_reason": "stop", "index": 0}],
                 "created": ahora, "id": "sincupo", "model": modelo,
                 "object": "chat.completion.chunk"},
            ]
            datos = b"".join(b"data: " + json.dumps(t).encode() + b"\n\n" for t in trozos)
            datos += b"data: [DONE]\n\n"
            tipo = "text/event-stream"
        else:
            datos = json.dumps({
                "id": "sincupo", "object": "chat.completion", "created": ahora,
                "model": modelo,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": FRASE_SIN_CUPO}}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }).encode()
            tipo = "application/json"
        try:
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(datos)
            self.wfile.flush()
        except Exception as e:  # noqa
            print(f"no pude enviar la frase de sin cupo: {e}", file=sys.stderr)

    def _ronda(self, url, raw, aplanado, ultimo=False, rendirse=True):
        """Una peticion completa a Gemini, rotando de clave ante 429/5xx/timeout.

        Devuelve "malformado" si merece la pena rehacerla entera, u "ok"/None si
        ya se ha respondido al gateway."""
        coste = len(raw) // 4          # tokens de entrada, aproximados
        # POR QUE ME RINDO (11/09/2026). Con JARVIS_PROXY_RONDAS=1 la unica ronda
        # es la ultima, asi que se rendia AQUI DENTRO y los prints de diagnostico
        # de `_una_vuelta` no llegaban a ejecutarse nunca: en el log solo quedaba
        # "sin cupo tras todas las rondas", sin una sola pista de si era cuota,
        # claves ocupadas o respuestas que no volvian. Se lleva la cuenta aqui.
        porques = []
        # la espera de clave tambien sale del plazo: tiene que dejar tiempo para
        # hacer la peticion de verdad
        clave = POOL.tomar(coste, espera_max=max(0.0, min(ESPERA_MAX, self._resta() - MINIMO_INTENTO)))
        if clave is None and POOL.claves:
            print(f"me rindo sin empezar: ninguna clave libre en {ESPERA_MAX:.0f}s "
                  f"(coste~{coste} tokens; reparto: {getattr(POOL, 'porque', {})})",
                  file=sys.stderr)
            if not rendirse:
                return "sin_cupo"
            self._responder_frase(raw)
            return "ok"
        # un intento extra: puede hacer falta rotar clave Y aplanar el historial
        intentos = min(10, max(1, len(POOL.claves))) + 1
        t_ronda = time.time()
        for intento in range(intentos):
            # El limite de verdad es el TIEMPO TOTAL, no el numero de intentos:
            # asi una respuesta lenta tiene margen de sobra y aun asi la ronda
            # entera cabe dentro de la paciencia del gateway.
            resta = min(PRESUPUESTO_RONDA - (time.time() - t_ronda), self._resta())
            if resta < MINIMO_INTENTO:
                print(f"plazo agotado ({resta:.1f}s restantes de {PLAZO_TOTAL:.0f}s) tras "
                      f"{intento} intentos; no empiezo otro y contesto ya", file=sys.stderr)
                if not rendirse:
                    # NO es "sin cupo": las claves estaban libres, lo que no
                    # llego fue la respuesta. Se distingue para no repetir una
                    # ronda entera (seis segundos mas de espera para Pau) por un
                    # problema que no se arregla esperando.
                    return "sin_tiempo"
                self._responder_frase(raw)
                return "ok"
            timeout_ahora = min(TIMEOUT_UPSTREAM, resta)
            headers = {"Content-Type": "application/json"}
            if clave:
                headers["Authorization"] = "Bearer " + clave
            elif self.headers.get("Authorization"):
                headers["Authorization"] = self.headers["Authorization"]
            # Freno del techo comun: mandar por encima de el no es "intentarlo",
            # es garantizar un 429 y ademas hundir mas la ventana para el
            # siguiente turno. Vale mas esperar el hueco.
            espera_techo = max(0.0, min(ESPERA_TECHO, resta - MINIMO_INTENTO))
            if not POOL.esperar_hueco_global(coste, espera_max=espera_techo):
                print(f"techo comun de {TECHO_GLOBAL} tokens/min pillado: no hay hueco "
                      f"en {espera_techo:.0f}s (coste~{coste})", file=sys.stderr)
                porques.append("techo_global:sin_hueco")
                if not rendirse:
                    return "sin_cupo"
                self._rendicion(porques, coste)
                self._responder_frase(raw)
                return "ok"
            # la espera del techo ha gastado plazo: se recalcula antes de mandar
            timeout_ahora = min(TIMEOUT_UPSTREAM, self._resta())
            if timeout_ahora < MINIMO_INTENTO / 2:
                porques.append("plazo_total")
                print(f"plazo de {PLAZO_TOTAL:.0f}s agotado esperando hueco; contesto ya",
                      file=sys.stderr)
                if not rendirse:
                    return "sin_tiempo"
                self._rendicion(porques, coste)
                self._responder_frase(raw)
                return "ok"
            req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
            t_ini = time.time()
            try:
                up = urllib.request.urlopen(req, timeout=timeout_ahora)
                if clave:
                    POOL.anotar_latencia(clave, time.time() - t_ini)
                # El plazo solo vale hasta la primera respuesta: un stream sano
                # no se corta porque entre dos trozos quede poco plazo.
                try:
                    up.fp.raw._sock.settimeout(TIMEOUT_UPSTREAM)
                except Exception:  # noqa
                    pass
                return self._servir(up, permitir_reintento=not ultimo)
            except urllib.error.HTTPError as e:
                # El cuerpo solo se puede leer UNA vez: se lee aqui y se reutiliza
                # (hace falta para saber si el 429 es de minuto o del dia).
                detalle = e.read()
                # Google ha rechazado el envio: no ha contado tokens, asi que el
                # hueco que se reservo antes de mandar vuelve a la ventana del
                # techo comun (ver devolver_hueco_global).
                POOL.devolver_hueco_global(coste)
                if e.code == 400 and not aplanado:
                    if b"thought_signature" in detalle:
                        try:
                            cuerpo = json.loads(raw)
                            n = aplanar_historial(cuerpo, solo_antiguos=False)
                            if n:
                                raw = json.dumps(cuerpo).encode()
                                aplanado = True   # noqa: solo dentro de esta vuelta
                                print(f"historial sin firmas: aplanadas {n} entradas, reintento",
                                      file=sys.stderr)
                                continue
                        except (json.JSONDecodeError, ValueError):
                            pass
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(detalle)))
                    self.end_headers()
                    self.wfile.write(detalle)
                    return
                # 403 CONSUMER_SUSPENDED: Google ha suspendido ese proyecto. La
                # clave no vuelve sola; se aparta de verdad y se sigue con otra.
                # Cualquier 403 (suspendida, "caller does not have permission"...)
                # significa que ESA clave ya no sirve: se aparta y se sigue con otra.
                if e.code == 403 and clave and intento < intentos - 1:
                    porques.append("403")
                    print(f"clave ...{clave[-6:]} rechazada con 403; la aparto",
                          file=sys.stderr)
                    POOL.penalizar(clave, "suspendida", REPOSO_SUSPENDIDA)
                    siguiente = POOL.tomar(coste, espera_max=max(0.0, min(ESPERA_MAX, self._resta() - MINIMO_INTENTO)))
                    if siguiente:
                        clave = siguiente
                        continue
                    if not rendirse:
                        return "sin_cupo"
                    self._rendicion(porques, coste)
                    self._responder_frase(raw)
                    return "ok"
                if e.code in CODIGOS_ROTAR and clave and intento < intentos - 1:
                    if e.code == 429:
                        motivo, reposo = clasificar_429(detalle)
                        if motivo == "429_sin_detalle" and not porques:
                            try:
                                with open("/tmp/gemini-429-ultimo.json", "wb") as f:
                                    f.write(raw)
                            except OSError:
                                pass
                            # Un 429 que no dice de que limite habla es el mas
                            # dificil de perseguir: se deja el cuerpo entero en el
                            # log la primera vez de cada peticion.
                            print(f"429 sin detalle de Google: {detalle[:600]!r}",
                                  file=sys.stderr)
                    else:
                        motivo, reposo = "transitorio", REPOSO_TRANSITORIO
                    porques.append(f"{e.code}:{motivo}")
                    if motivo == "techo_global":
                        # Chocar con el techo comun no es culpa de la clave:
                        # cambiarla manda el mismo tocho otra vez y vuelve a
                        # rebotar. Se frena, se espera hueco y se repite con la
                        # MISMA clave, como mucho tres veces.
                        if sum(1 for x in porques if x.startswith("429:techo")) > 3:
                            print("el techo comun no se despeja; paso al siguiente modelo",
                                  file=sys.stderr)
                            if not rendirse:
                                return "sin_cupo"
                            self._rendicion(porques, coste)
                            self._responder_frase(raw)
                            return "ok"
                        POOL.frenar_global(8)
                        print(f"techo comun alcanzado; freno y reintento con la misma "
                              f"clave (coste~{coste})", file=sys.stderr)
                        continue
                    POOL.penalizar(clave, motivo, reposo)
                    siguiente = POOL.tomar(coste, espera_max=max(0.0, min(ESPERA_MAX, self._resta() - MINIMO_INTENTO)))
                    if siguiente:
                        clave = siguiente
                        continue
                    if not rendirse:
                        return "sin_cupo"
                    self._rendicion(porques, coste)
                    self._responder_frase(raw)
                    return "ok"
                data = detalle
                # 429 al final de la ronda: no se rinde todavia, se pide otra ronda.
                if e.code == 429 and not rendirse:
                    return "sin_cupo"
                if e.code == 429:
                    # Ultima ronda: una frase clara, nunca un error que haga que el
                    # gateway guarde un turno vacio y se repita.
                    porques.append("429:final")
                    self._rendicion(porques, coste)
                    self._responder_frase(raw)
                    return "ok"
                print(f"upstream {e.code}: {data[:300]!r}", file=sys.stderr)
                self.send_response(e.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            except Exception as e:  # noqa
                # Timeout o corte de red: la clave no responde. Antes se
                # devolvia 502 al primer fallo y Jarvis se quedaba callado
                # aunque quedaran claves sanas en el pool.
                # La respuesta no llego: el hueco reservado en el techo comun se
                # devuelve (ver devolver_hueco_global).
                POOL.devolver_hueco_global(coste)
                if clave and intento < intentos - 1:
                    porques.append(f"no-responde:{type(e).__name__}")
                    print(f"clave ...{clave[-6:]} no responde ({type(e).__name__}); "
                          f"pruebo con otra", file=sys.stderr)
                    # NO se apunta el timeout como latencia. Lo hice asi por la
                    # manana y falseaba la foto: una clave que falla un intento
                    # quedaba marcada con 30 s -el valor del tope- y pasaba a la
                    # banda "lenta" para siempre. El 1/09 el pool decia tener 21
                    # claves lentas con mediana de 30,0 s EXACTOS, que es la
                    # firma de que eran timeouts contados como latencia, no
                    # claves lentas de verdad. El castigo ya lo da `penalizar`;
                    # duplicarlo en la latencia solo estrecha el reparto.
                    POOL.penalizar(clave, "no_responde", REPOSO_NO_RESPONDE)
                    siguiente = POOL.tomar(coste, espera_max=max(0.0, min(ESPERA_MAX, self._resta() - MINIMO_INTENTO)))
                    if siguiente:
                        clave = siguiente
                        continue
                    if not rendirse:
                        return "sin_cupo"
                    self._rendicion(porques, coste)
                    self._responder_frase(raw)
                    return "ok"
                msg = json.dumps({"error": {"message": str(e)}}).encode()
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
                return
        return "ok"

    def _servir(self, up, permitir_reintento=True):
        """Reenvia la respuesta al gateway.

        Devuelve "malformado" si Gemini rechazo su propia llamada a herramienta y
        no llego a enviarse nada (entonces se puede rehacer la peticion), u "ok"
        en cualquier otro caso. La respuesta se retiene solo hasta saber si trae
        algo aprovechable: a partir de ahi se transmite en directo."""
        cabeceras = False
        retenido = bytearray()
        visto = bytearray()
        # solo el endpoint OpenAI (chat/completions); el nativo de Gemini usa otros campos
        sse = ("text/event-stream" in (up.headers.get("Content-Type") or "")
               and "/openai/" in (getattr(self, "path", "") or ""))
        seg = SeguimientoSSE() if sse else None
        tras_herr = getattr(self, "_tras_herramienta", False)
        try:
            with up:
                self.close_connection = True
                while True:
                    chunk = up.read(8192)
                    if not chunk:
                        break
                    if len(visto) < 4 * 1024 * 1024:
                        visto += chunk
                    if seg:
                        seg.comer(chunk)
                    if cabeceras:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        continue
                    retenido += chunk
                    if permitir_reintento and b"MALFORMED_FUNCTION_CALL" in retenido \
                            and not _hay_contenido(bytes(retenido)):
                        return "malformado"
                    if seg:
                        # SSE: no se suelta con la primera palabra (ver RETENER_TEXTO)
                        # (con finish_reason pero pinta de corte, se aguanta al final)
                        soltar = ((seg.fin is not None and seg.anomalia(tras_herr) is None)
                                  or len(seg.texto) >= RETENER_TEXTO)
                    else:
                        soltar = _hay_contenido(bytes(retenido))
                    if soltar or len(retenido) >= RETENCION_MAX:
                        self._cabeceras(up)
                        cabeceras = True
                        self.wfile.write(bytes(retenido))
                        self.wfile.flush()
                if seg:
                    seg.cerrar()
                    motivo = seg.anomalia(tras_herr)
                    if motivo:
                        CORTADOS["vistos"] += 1
                        try:
                            with open("/tmp/gemini-stream-anomalo.sse", "wb") as f:
                                f.write(bytes(visto))
                        except OSError:
                            pass
                        rehacer = (not cabeceras and permitir_reintento
                                   and getattr(self, "_cortes", MAX_CORTADO) < MAX_CORTADO)
                        print(f"stream anomalo ({motivo}; fin={seg.fin} done={seg.done} "
                              f"tokens={seg.tokens} texto={len(seg.texto)}c "
                              f"tools={seg.tool_calls} bytes={len(visto)} "
                              f"{'YA ENVIADO' if cabeceras else 'retenido'}); "
                              f"{'lo rehago' if rehacer else 'lo paso tal cual'}",
                              file=sys.stderr)
                        if rehacer:
                            return "cortado"
                        CORTADOS["sueltos"] += 1
                if not cabeceras:
                    if permitir_reintento and b"MALFORMED_FUNCTION_CALL" in retenido:
                        return "malformado"
                    self._cabeceras(up)
                    self.wfile.write(bytes(retenido))
                    self.wfile.flush()
                self._memorizar(bytes(visto))
        except Exception as e:  # noqa
            print(f"error reenviando la respuesta: {e}", file=sys.stderr)
        return "ok"

    def _cabeceras(self, up):
        self.send_response(up.status)
        self.send_header("Content-Type", up.headers.get("Content-Type", "application/json"))
        self.send_header("Connection", "close")
        self.end_headers()

    @staticmethod
    def _memorizar(datos):
        """Extrae los thought_signature tanto de una respuesta JSON completa
        como de un flujo SSE (lineas `data: {...}`)."""
        if not datos:
            return
        try:
            FIRMAS.recordar(json.loads(datos))
            return
        except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
            pass
        for linea in datos.split(b"\n"):
            linea = linea.strip()
            if not linea.startswith(b"data:"):
                continue
            trozo = linea[5:].strip()
            if not trozo or trozo == b"[DONE]":
                continue
            try:
                FIRMAS.recordar(json.loads(trozo))
            except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
                continue


def sondear_capadas():
    """Prueba EN SEGUNDO PLANO las claves apartadas por cuota cero.

    Es lo que sustituye al castigo de 24 h: una clave capada no vuelve al pool
    porque se le acabe el castigo, sino porque aqui se comprueba que ya responde.
    Asi una peticion de Pau nunca se gasta sus intentos en claves muertas, y si
    Google repone la cuota de un proyecto se nota en menos de 20 minutos."""
    url = UPSTREAM + "/v1beta/models/gemini-flash-latest:generateContent"
    cuerpo = json.dumps({"contents": [{"parts": [{"text": "hi"}]}],
                         "generationConfig": {"maxOutputTokens": 1}}).encode()
    while True:
        time.sleep(SONDEO_CAPADAS)
        apartadas = POOL.apartadas_largo()
        if not apartadas:
            continue
        vivas = 0
        for clave in apartadas:
            req = urllib.request.Request(
                url, data=cuerpo, method="POST",
                headers={"Content-Type": "application/json", "x-goog-api-key": clave})
            try:
                urllib.request.urlopen(req, timeout=30)
            except urllib.error.HTTPError as e:
                detalle = e.read()
                if e.code == 429:
                    motivo, reposo = clasificar_429(detalle)
                    POOL.penalizar(clave, motivo, reposo)
                continue
            except Exception:  # noqa: red caida, se reintenta en la proxima vuelta
                continue
            POOL.liberar(clave)
            vivas += 1
            print(f"sondeo: la clave ...{clave[-6:]} vuelve a responder; la devuelvo al pool",
                  file=sys.stderr)
            time.sleep(1)
        print(f"sondeo de capadas: {len(apartadas)} probadas, {vivas} recuperadas",
              file=sys.stderr)


if __name__ == "__main__":
    _ctas = sorted(set(POOL.cuenta.get(k, "desconocida") for k in POOL.claves))
    print(f"proxy Gemini en {LISTEN[0]}:{LISTEN[1]} con {len(POOL.claves)} claves "
          f"de {len(_ctas)} cuentas {_ctas} (activa #{POOL.activa})", flush=True)
    threading.Thread(target=sondear_capadas, daemon=True).start()
    ThreadingHTTPServer(LISTEN, Handler).serve_forever()
