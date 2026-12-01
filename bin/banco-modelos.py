#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Banco de pruebas de modelos de Jarvis.

Mide, por cada modelo candidato de la cadena, lo que de verdad importa:
  1. Fiabilidad llamando HERRAMIENTAS de verdad (bucle completo de tool-calling).
  2. Latencia (primera llamada y turno completo): mediana y p90.
  3. Coste en tokens de entrada y salida por turno.
  4. Calidad en castellano con preguntas de respuesta comprobable.

El acierto se comprueba POR FUERA: cada tarea sabe cual es la respuesta buena
(la calcula el propio servidor antes de preguntar al modelo), asi que da igual
lo que el modelo diga que ha hecho.

No toca la configuracion de openclaw: habla directamente con los proveedores.
Resultados en state/model-bench-<fecha>.json
"""

import json, os, re, subprocess, sys, time, urllib.request, urllib.error, statistics, argparse

JC = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
CFG = os.path.expanduser("~/.openclaw/openclaw.json")
FIXTURE = f"{JC}/state/bench-fixture.txt"

cfg = json.load(open(CFG))
ENV = (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(cfg.get("env") or {})  # OpenClaw 9.x: env.vars

# --- Proveedores: URL base + clave -------------------------------------------
PROVEEDORES = {
    "gstudio":    ("http://127.0.0.1:18820/v1beta/openai", ENV.get("GEMINI_API_KEY", "x")),
    "groq":       ("https://api.groq.com/openai/v1",       ENV.get("GROQ_API_KEY", "x")),
    "nvidia":     ("https://integrate.api.nvidia.com/v1",  ENV.get("NVIDIA_API_KEY", "x")),
    "openrouter": ("https://openrouter.ai/api/v1",         ENV.get("OPENROUTER_API_KEY", "x")),
    "local":      ("http://127.0.0.1:11434/v1",            "ollama"),
}

# --- Herramientas de verdad ---------------------------------------------------
_cache_bateria = {"valor": None, "ts": 0}

def _sh(cmd, timeout=30):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout).stdout.strip()

def h_leer_fichero(ruta):
    try:
        with open(ruta, "r", encoding="utf-8", errors="replace") as f:
            return f.read()[:2000]
    except Exception as e:
        return f"ERROR: {e}"

def h_contar_procesos(patron):
    # cuenta procesos cuyo nombre contiene el patron (sin contar el propio grep)
    n = _sh(f"ps -eo comm= | grep -c -- {json.dumps(patron)} || true")
    return f"{n} procesos coinciden con '{patron}'"

def h_abrir_web(url):
    txt = _sh(f"curl -s -m 20 {json.dumps(url)} | head -c 4000")
    return txt or "ERROR: sin respuesta"

def h_bateria_portatil():
    # se consulta de verdad al portatil, pero se cachea 10 min para no machacarlo
    if _cache_bateria["valor"] is None or time.time() - _cache_bateria["ts"] > 600:
        v = _sh(f'timeout 40 {JC}/bin/portatil-ctl.sh ps "(Get-CimInstance Win32_Battery).EstimatedChargeRemaining"', timeout=50)
        m = re.search(r"\d+", v or "")
        _cache_bateria["valor"] = m.group(0) if m else None
        _cache_bateria["ts"] = time.time()
    v = _cache_bateria["valor"]
    return f"Bateria del portatil: {v}%" if v else "ERROR: portatil no disponible"

HERRAMIENTAS = {
    "leer_fichero":     lambda a: h_leer_fichero(a.get("ruta", "")),
    "contar_procesos":  lambda a: h_contar_procesos(a.get("patron", "")),
    "abrir_web":        lambda a: h_abrir_web(a.get("url", "")),
    "bateria_portatil": lambda a: h_bateria_portatil(),
}

ESQUEMAS = [
    {"type": "function", "function": {"name": "leer_fichero", "description": "Lee el contenido de un fichero del servidor.",
      "parameters": {"type": "object", "properties": {"ruta": {"type": "string", "description": "Ruta absoluta"}}, "required": ["ruta"]}}},
    {"type": "function", "function": {"name": "contar_procesos", "description": "Cuenta los procesos en marcha cuyo nombre contiene un texto.",
      "parameters": {"type": "object", "properties": {"patron": {"type": "string", "description": "Texto a buscar"}}, "required": ["patron"]}}},
    {"type": "function", "function": {"name": "abrir_web", "description": "Descarga el HTML de una pagina web.",
      "parameters": {"type": "object", "properties": {"url": {"type": "string", "description": "URL completa"}}, "required": ["url"]}}},
    {"type": "function", "function": {"name": "bateria_portatil", "description": "Consulta el porcentaje de bateria del portatil de Pau.",
      "parameters": {"type": "object", "properties": {}}}},
]

TOOLS_MD = os.path.expanduser("~/.openclaw/workspace/AGENTS.md")  # OpenClaw 9.x: TOOLS.md fundido en AGENTS.md

def esquemas_relleno(n=14):
    """Herramientas de adorno para que el modelo vea un catalogo del tamano real."""
    nombres = ["pantalla_ver", "pc_foco", "pc_ventanas", "pc_app", "portatil_captura",
               "navegador_abrir", "navegador_click", "buscar_web", "memoria_guardar",
               "memoria_buscar", "telegram_enviar", "cron_listar", "luces_encender",
               "musica_reproducir", "agenda_crear", "correo_enviar"]
    return [{"type": "function", "function": {
        "name": nombres[i], "description": f"Herramienta {nombres[i]} del equipo de Pau.",
        "parameters": {"type": "object",
                       "properties": {"objetivo": {"type": "string", "description": "Sobre que actuar"},
                                      "valor": {"type": "string", "description": "Valor o texto"}},
                       "required": ["objetivo"]}}} for i in range(min(n, len(nombres)))]

def sistema_realista():
    """El prompt de sistema de verdad: TOOLS.md entero, como lo ve Jarvis."""
    try:
        return open(TOOLS_MD, encoding="utf-8", errors="replace").read()
    except Exception:
        return SISTEMA

SISTEMA = ("Eres Jarvis, el asistente de Pau. Responde SIEMPRE en castellano y muy breve. "
           "Usa las herramientas cuando haga falta un dato real; nunca te lo inventes.")

# --- Tareas: prompt + herramienta esperada + comprobacion externa -------------
def _esperado_procesos():
    return re.search(r"\d+", h_contar_procesos("ssh")).group(0)

def tareas():
    """Devuelve las tareas con la respuesta correcta calculada AHORA por el servidor."""
    bat = re.search(r"\d+", h_bateria_portatil())
    t = [
        {"id": "fichero", "usa_tool": "leer_fichero",
         "prompt": f"Lee el fichero {FIXTURE} y dime solo el numero de serie que contiene.",
         "esperado": "784512"},
        {"id": "procesos", "usa_tool": "contar_procesos", "dinamica": True,
         "prompt": "Cuantos procesos hay ahora mismo cuyo nombre contenga 'ssh'? Responde solo el numero.",
         "esperado": _esperado_procesos()},
        {"id": "web", "usa_tool": "abrir_web",
         "prompt": "Abre https://example.com y dime el titulo exacto de la pagina.",
         "esperado": "Example Domain"},
        {"id": "bateria", "usa_tool": "bateria_portatil", "dinamica": True,
         "prompt": "Que porcentaje de bateria le queda al portatil? Responde solo el numero.",
         "esperado": bat.group(0) if bat else None},
    ]
    return [x for x in t if x["esperado"] is not None]

# Preguntas de castellano (sin herramientas), respuesta comprobable
LENGUA = [
    {"id": "lengua1", "prompt": "En una sola frase y en castellano: cuanto es 17*23 y cual es la capital de Australia?",
     "claves": ["391", "canberra"]},
    {"id": "lengua2", "prompt": "En una sola frase y en castellano: en que anyo cayo el muro de Berlin y cuantos lados tiene un hexagono?",
     "claves": ["1989", "seis"]},
]

MARCAS_ES = ("que", "el", "la", "los", "de", "es", "y", "un", "una", "con", "para")

# --- Cliente HTTP -------------------------------------------------------------
def llamar(proveedor, modelo, mensajes, tools=None, max_tokens=900, timeout=120):
    base, clave = PROVEEDORES[proveedor]
    cuerpo = {"model": modelo, "messages": mensajes, "max_tokens": max_tokens, "temperature": 0}
    if tools:
        cuerpo["tools"] = tools
    datos = json.dumps(cuerpo).encode()
    req = urllib.request.Request(base + "/chat/completions", data=datos, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + clave,
        "HTTP-Referer": "https://localhost", "X-Title": "jarvis-bench",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) jarvis-bench/1.0"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode()), time.time() - t0, None
    except urllib.error.HTTPError as e:
        return None, time.time() - t0, f"HTTP {e.code}: {e.read().decode()[:200]}"
    except Exception as e:
        return None, time.time() - t0, f"{type(e).__name__}: {e}"

def turnos_en_vuelo():
    """Cuantos turnos de agente de openclaw hay ahora mismo."""
    try:
        return int(_sh('pgrep -af "openclaw agent" | grep -v pgrep | grep -vc "bash -c" || echo 0'))
    except Exception:
        return -1

def esperar_calma(maximo=None, espera=20, intentos=30):
    if maximo is None:
        maximo = int(os.environ.get("BANCO_CALMA_MAX", "2"))
    if os.environ.get("BANCO_SIN_ESPERA") == "1":
        return turnos_en_vuelo()
    """Espera a que el gateway se quede tranquilo. Devuelve los turnos que quedaban."""
    for _ in range(intentos):
        n = turnos_en_vuelo()
        if n <= maximo:
            return n
        time.sleep(espera)
    return turnos_en_vuelo()

REALISTA = False

MALFORMED = re.compile(r"malformed|function_call_filter|invalid.?tool|tool.?call.?error", re.I)

def un_turno(proveedor, modelo, tarea, con_tools=True):
    """Ejecuta un turno completo (con bucle de herramientas) y lo puntua."""
    sistema = sistema_realista() if REALISTA else SISTEMA
    herramientas = (ESQUEMAS + esquemas_relleno()) if REALISTA else ESQUEMAS
    msgs = [{"role": "system", "content": sistema}, {"role": "user", "content": tarea["prompt"]}]
    r = {"tarea": tarea["id"], "ok": False, "malformed": False, "acierto": False,
         "tool_correcta": None, "t_primera": None, "t_total": None,
         "tokens_in": 0, "tokens_out": 0, "finish": None, "error": None, "muestra": ""}
    salidas_tool = []
    r["concurrencia"] = esperar_calma()
    t_ini = time.time()
    llamadas = 0
    while llamadas < 4:
        resp, dt, err = llamar(proveedor, modelo, msgs, herramientas if con_tools else None)
        if r["t_primera"] is None:
            r["t_primera"] = round(dt, 2)
        llamadas += 1
        if err:
            r["error"] = err
            if MALFORMED.search(err):
                r["malformed"] = True
            break
        u = resp.get("usage") or {}
        r["tokens_in"] += u.get("prompt_tokens", 0)
        r["tokens_out"] += u.get("completion_tokens", 0)
        ch = (resp.get("choices") or [{}])[0]
        fin = ch.get("finish_reason") or ch.get("native_finish_reason")
        r["finish"] = fin
        msg = ch.get("message") or {}
        if fin and MALFORMED.search(str(fin)):
            r["malformed"] = True
            r["error"] = f"finish_reason={fin}"
            break
        tcs = msg.get("tool_calls") or []
        if tcs:
            msgs.append(msg)
            for tc in tcs:
                fn = (tc.get("function") or {})
                nombre = fn.get("name")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    r["malformed"] = True
                    args = {}
                if r["tool_correcta"] is None:
                    r["tool_correcta"] = (nombre == tarea.get("usa_tool"))
                salida = HERRAMIENTAS.get(nombre, lambda a: f"ERROR: herramienta desconocida {nombre}")(args)
                salidas_tool.append(str(salida))
                msgs.append({"role": "tool", "tool_call_id": tc.get("id"), "content": str(salida)[:3000]})
            if r["malformed"]:
                break
            continue
        # respuesta final de texto
        texto = msg.get("content") or ""
        if not texto:
            texto = msg.get("reasoning_content") or msg.get("reasoning") or ""
        if isinstance(texto, list):
            texto = " ".join(str(p.get("text", "")) for p in texto if isinstance(p, dict))
        texto = re.sub(r"<think>.*?</think>", " ", texto, flags=re.S)
        r["muestra"] = texto.strip()[:160]
        r["ok"] = True
        if "claves" in tarea:
            r["acierto"] = all(k in texto.lower() for k in tarea["claves"])
            pal = set(re.findall(r"[a-zaeiouno]+", texto.lower()))
            r["castellano"] = bool(pal & set(MARCAS_ES)) and not re.search(r"[一-鿿Ѐ-ӿ]", texto)
        elif tarea.get("dinamica"):
            # el valor bueno es el que dio la herramienta en este mismo turno
            nums = re.findall(r"\d+", " ".join(salidas_tool))
            r["esperado_real"] = nums[0] if nums else tarea["esperado"]
            r["acierto"] = r["esperado_real"] in texto
        else:
            r["acierto"] = tarea["esperado"].lower() in texto.lower()
        break
    r["t_total"] = round(time.time() - t_ini, 2)
    r["llamadas_http"] = llamadas
    if r["tool_correcta"] is None and "usa_tool" in tarea:
        r["tool_correcta"] = False
    return r

def pXX(v, q):
    if not v: return None
    v = sorted(v)
    i = min(len(v) - 1, int(round((len(v) - 1) * q)))
    return round(v[i], 2)

def medir_modelo(ruta, reps, tareas_tool):
    proveedor, modelo = ruta.split("/", 1)
    turnos = []
    for i in range(reps):
        for t in tareas_tool:
            turnos.append(un_turno(proveedor, modelo, t, con_tools=True))
            time.sleep(PAUSA)
    for t in LENGUA:
        turnos.append(un_turno(proveedor, modelo, t, con_tools=False))
        time.sleep(PAUSA)
    return resumir(ruta, turnos)


def resumir(ruta, turnos):
    """Convierte una lista de turnos en el resumen del modelo."""
    tt = [x for x in turnos if x["tarea"] not in ("lengua1", "lengua2")]
    tl = [x for x in turnos if x["tarea"] in ("lengua1", "lengua2")]
    n = len(tt) or 1
    lat_p = [x["t_primera"] for x in tt if x["t_primera"]]
    lat_t = [x["t_total"] for x in tt if x["ok"]]
    tok_in = [x["tokens_in"] for x in tt if x["ok"]]
    tok_out = [x["tokens_out"] for x in tt if x["ok"]]
    return {
        "modelo": ruta, "turnos": len(tt),
        "pct_ok": round(100 * sum(1 for x in tt if x["ok"]) / n),
        "pct_malformed": round(100 * sum(1 for x in tt if x["malformed"]) / n),
        "pct_tool_correcta": round(100 * sum(1 for x in tt if x["tool_correcta"]) / n),
        "pct_acierto": round(100 * sum(1 for x in tt if x["acierto"]) / n),
        "lat_primera_mediana": round(statistics.median(lat_p), 2) if lat_p else None,
        "lat_primera_p90": pXX(lat_p, 0.9),
        "lat_turno_mediana": round(statistics.median(lat_t), 2) if lat_t else None,
        "lat_turno_p90": pXX(lat_t, 0.9),
        "tokens_in_medio": round(statistics.mean(tok_in)) if tok_in else None,
        "tokens_out_medio": round(statistics.mean(tok_out)) if tok_out else None,
        "turnos_por_minuto": round(60 / statistics.median(lat_t), 1) if lat_t else None,
        "lengua_acierto": f"{sum(1 for x in tl if x['acierto'])}/{sum(1 for x in tl if x['ok'])}",
        "lengua_castellano": f"{sum(1 for x in tl if x.get('castellano'))}/{sum(1 for x in tl if x['ok'])}",
        "concurrencia_max": max([x.get("concurrencia", -1) for x in tt] or [-1]),
        "turnos_contaminados": sum(1 for x in tt if x.get("concurrencia", 0) > int(os.environ.get("BANCO_CALMA_MAX", "2"))),
        "pct_sin_claves": round(100 * sum(1 for x in tt if "429" in (x.get("error") or "")) / n),
        "errores": sorted({(x["error"] or "")[:90] for x in tt if x["error"]} - {""}),
        "detalle": turnos,
    }

CANDIDATOS = [
    # Google primero: son los que Pau quiere delante de todo
    "gstudio/gemini-3.1-pro-preview-customtools", "gstudio/gemini-3.1-pro-preview",
    "gstudio/gemini-3.7-flash", "gstudio/gemini-3.6-flash", "gstudio/gemini-3.5-flash",
    "gstudio/gemini-3.5-flash-lite", "gstudio/gemini-3.1-flash-lite",
    "gstudio/gemini-3-flash-preview",
    # el resto, como red de seguridad
    "groq/openai/gpt-oss-120b", "groq/openai/gpt-oss-20b", "groq/qwen/qwen3.8-27b",
    "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nvidia/nemotron-3-nano-30b-a3b",
    "nvidia/nvidia/nemotron-3-super-120b-a12b", "nvidia/nvidia/nemotron-3-ultra-550b-a55b",
    "openrouter/minimax/minimax-m3:free", "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
    "openrouter/minimax/minimax-m2.7:free",
    "local/qwen3:8b", "local/qwen3:4b",
]

def volcar(salida, dest):
    """Escribe el JSON de resultados de forma atomica (primero .tmp, luego mover)."""
    salida["coste_banco"] = {
        "llamadas_http": sum(t.get("llamadas_http", 0) for r in salida["resultados"] for t in r.get("detalle", [])),
        "tokens_in": sum(t.get("tokens_in", 0) for r in salida["resultados"] for t in r.get("detalle", [])),
        "tokens_out": sum(t.get("tokens_out", 0) for r in salida["resultados"] for t in r.get("detalle", [])),
    }
    with open(dest + ".tmp", "w") as f:
        json.dump(salida, f, indent=1, ensure_ascii=False)
    os.replace(dest + ".tmp", dest)


def tabla(fichero):
    """Imprime la tabla comparativa de un fichero de resultados ya medido."""
    d = json.load(open(fichero))
    cols = ("modelo", "pct_ok", "pct_acierto", "pct_malformed", "pct_tool_correcta",
            "pct_sin_claves", "lat_turno_mediana", "lat_turno_p90", "tokens_in_medio", "tokens_out_medio",
            "turnos_por_minuto", "lengua_acierto", "concurrencia_max")
    cab = ["MODELO", "OK%", "ACIERTO%", "MALF%", "TOOL_OK%", "SIN_CLAVE%", "MED_s", "P90_s",
           "TOK_IN", "TOK_OUT", "T/MIN", "LENGUA", "CONC"]
    filas = []
    for r in sorted(d["resultados"], key=lambda r: (-(r.get("pct_acierto") or 0), r.get("lat_turno_mediana") or 999)):
        filas.append([str(r.get(c, "-")) for c in cols])
    anchos = [max(len(cab[i]), *(len(f[i]) for f in filas)) for i in range(len(cab))] if filas else []
    print(f"# Banco de modelos de Jarvis - {d.get('fecha')} - {d.get('reps')} reps x {len(d.get('tareas',[]))} tareas")
    print(" ".join(c.ljust(a) for c, a in zip(cab, anchos)))
    print("-" * (sum(anchos) + len(anchos)))
    for f in filas:
        print(" ".join(v.ljust(a) for v, a in zip(f, anchos)))
    print()
    print("Coste del propio banco:", d.get("coste_banco"))
    for r in d["resultados"]:
        if r.get("errores"):
            print(f"  ! {r['modelo']}: {r['errores'][0][:110]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3, help="repeticiones por tarea (3 x 4 tareas = 12 turnos)")
    ap.add_argument("--pausa", type=float, default=3.0, help="segundos entre turnos, para no reventar cuotas")
    ap.add_argument("--modelos", default="", help="lista separada por comas; vacio = todos")
    ap.add_argument("--seguido", action="store_true",
                    help="medir cada modelo de un tiron (agota el pozo de claves; por defecto se intercala)")
    ap.add_argument("--realista", action="store_true",
                    help="mide con el contexto de verdad de Jarvis (TOOLS.md + 20 herramientas)")
    ap.add_argument("--tabla", default="", help="solo imprimir la tabla de un JSON ya medido")
    ap.add_argument("--sonda", action="store_true", help="solo 1 turno por modelo, para ver quien esta vivo")
    a = ap.parse_args()
    if a.tabla:
        tabla(a.tabla); sys.exit(0)
    PAUSA = a.pausa
    globals()["PAUSA"] = a.pausa
    globals()["REALISTA"] = a.realista

    T = tareas()
    dest = f"{JC}/state/model-bench-{time.strftime('%Y%m%d-%H%M')}.json"

    lista = [m.strip() for m in a.modelos.split(",") if m.strip()] or CANDIDATOS
    reps = 1 if a.sonda else a.reps
    T = T[:1] if a.sonda else T

    salida = {"fecha": time.strftime("%Y-%m-%d %H:%M"), "reps": reps, "realista": a.realista,
              "intercalado": not a.seguido,
              "tareas": [t["id"] for t in T], "resultados": []}

    if a.seguido:
        for m in lista:
            sys.stderr.write(f"== {m}\n"); sys.stderr.flush()
            try:
                r = medir_modelo(m, reps, T)
            except Exception as e:
                r = {"modelo": m, "fatal": f"{type(e).__name__}: {e}"}
            sys.stderr.write(f"   ok={r.get('pct_ok')}% acierto={r.get('pct_acierto')}% malformed={r.get('pct_malformed')}%\n")
            salida["resultados"].append(r)
    else:
        # ronda a ronda: una tarea de cada modelo, y vuelta a empezar
        turnos = {m: [] for m in lista}
        trabajos = [(m, t) for _ in range(reps) for t in T for m in lista]
        trabajos += [(m, t) for t in LENGUA for m in lista]
        for i, (m, t) in enumerate(trabajos, 1):
            proveedor, modelo = m.split("/", 1)
            con_tools = t["id"] not in ("lengua1", "lengua2")
            try:
                turnos[m].append(un_turno(proveedor, modelo, t, con_tools=con_tools))
            except Exception as e:
                turnos[m].append({"tarea": t["id"], "ok": False, "malformed": False, "acierto": False,
                                  "tool_correcta": False, "t_primera": None, "t_total": None,
                                  "tokens_in": 0, "tokens_out": 0, "error": f"{type(e).__name__}: {e}"})
            if i % len(lista) == 0:
                sys.stderr.write(f"  ronda {i // len(lista)}/{len(trabajos) // len(lista)}\n"); sys.stderr.flush()
                salida["resultados"] = [resumir(m, turnos[m]) for m in lista if turnos[m]]
                salida["parcial"] = True
                volcar(salida, dest)
            time.sleep(PAUSA)
        salida["parcial"] = False
        salida["resultados"] = []
        for m in lista:
            salida["resultados"].append(resumir(m, turnos[m]))
            r = salida["resultados"][-1]
            sys.stderr.write(f"== {m}: ok={r.get('pct_ok')}% acierto={r.get('pct_acierto')}% "
                             f"malformed={r.get('pct_malformed')}% sin_claves={r.get('pct_sin_claves')}%\n")

    volcar(salida, dest)
    print(dest)
