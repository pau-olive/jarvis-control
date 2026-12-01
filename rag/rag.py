#!/usr/bin/env python3
"""Jarvis RAG: conocimiento de Pau (memorias de Claude, manual de Jarvis, docs de proyectos).

Independiente del agente (OpenClaw hoy, Hermes mañana):
  rag.py index [--force]         reindexado incremental (solo ficheros cambiados)
  rag.py buscar "pregunta" [-k 5] [--fuente X] [--json]
  rag.py serve                   API HTTP 127.0.0.1:18852  (GET /buscar?q=..&k=..&fuente=..)
  rag.py stats
Embeddings: llama-server bge-m3 (18850). Reranker: llama-server bge-reranker-v2-m3 (18851).
Índice: SQLite + sqlite-vec (vectorial) + FTS5 (palabras clave), fusión RRF + rerank.
"""
import argparse, fnmatch, hashlib, json, math, os, re, sqlite3, sys, time, urllib.request, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import sqlite_vec  # solo hace falta para indexar y buscar; `redact` funciona sin el
except ImportError:  # pragma: no cover
    sqlite_vec = None

BASE = os.path.dirname(os.path.abspath(__file__))
_CFG_PATH = os.environ.get("RAG_FUENTES") or next((p for p in (os.path.join(BASE, "fuentes.json"), os.path.join(BASE, "fuentes.example.json")) if os.path.exists(p)), os.path.join(BASE, "fuentes.json"))
CFG = json.load(open(_CFG_PATH))
DB = os.path.expanduser(CFG.get("db", os.path.join(BASE, "var", "rag.sqlite")))
EMB_URL = CFG.get("embed_url", "http://127.0.0.1:18850/v1/embeddings")
RR_URL = CFG.get("rerank_url", "http://127.0.0.1:18851/v1/rerank")
DIM = 1024
RR_N = int(CFG.get("rerank_candidatos", 10))
RR_CHARS = int(CFG.get("rerank_chars", 800))
RR_TIMEOUT = float(CFG.get("rerank_timeout_s", 8))
LOCK = "/tmp/jarvis-rag-index.lock"
RR_DEFECTO = bool(CFG.get("rerank_por_defecto", False))
CHUNK_CHARS = 1400
OVERLAP_CHARS = 200

# ---------------------------------------------------------------- secretos
EXCL_NOMBRE = re.compile(r"(credencial|secret|access-token|token-local|token-system|password|passwd|dos-claves|ssh-acceso|sunshine-acceso|\.env|cookie|apikey|api-key|keys?\.json)", re.I)
SECRET_RES = [
    re.compile(r"\b(sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,})"),
    re.compile(r"\b(eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}(?:\.[A-Za-z0-9_\-]+)?)"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})"),
    re.compile(r"\b(AIza[0-9A-Za-z_\-]{30,})"),
    re.compile(r"\b(sbp_[A-Za-z0-9]{20,})"),
    re.compile(r"\b(vcp_[A-Za-z0-9]{16,})"),
    re.compile(r"\b(xox[abposr]-[A-Za-z0-9\-]{10,})"),
    re.compile(r"\b(\d{8,10}:AA[A-Za-z0-9_\-]{30,})"),          # bot de Telegram
    re.compile(r"\b(re_[A-Za-z0-9]{20,}|SG\.[A-Za-z0-9_\-\.]{20,})"),
    re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----)"),
]
# clave = valor / password: valor / sshpass -p valor
KV_RE = re.compile(r"(?i)((?:pass(?:word)?|contraseña|passwd|pwd|secret|token|api[_-]?key|apikey|clave|bearer)[\w\-]*\s*[:=]\s*[`'\"]?)([^\s`'\"<>]{4,})")
SSHPASS_RE = re.compile(r"(sshpass\s+-p\s*)(\S+)")
QUOTED_RE = re.compile(r"(?i)((?:contraseña|password|clave)[^\n`'\"«]{0,40}?[`'\"«])([^`'\"»\n]{4,60})([`'\"»])")
ENTROPY_RE = re.compile(r"(?<![\w/\.])([A-Za-z0-9_\-\+=]{32,})(?![\w/\.])")


def redact(text):
    for r in SECRET_RES:
        text = r.sub("[SECRETO]", text)
    text = SSHPASS_RE.sub(r"\1[SECRETO]", text)
    text = KV_RE.sub(lambda m: m.group(1) + ("[SECRETO]" if not m.group(2).startswith("[") else m.group(2)), text)
    text = QUOTED_RE.sub(r"\1[SECRETO]\3", text)

    def ent(m):
        s = m.group(1)
        if re.search(r"[a-z]", s) and re.search(r"[A-Z]", s) and re.search(r"\d", s) and not re.fullmatch(r"[0-9a-fA-F\-]+", s):
            return "[SECRETO]"
        return s
    return ENTROPY_RE.sub(ent, text)


# ---------------------------------------------------------------- BD
def db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.enable_load_extension(True)
    if sqlite_vec is None:
        sys.exit("falta sqlite-vec: pip install -r rag/requirements.txt")
    sqlite_vec.load(c)
    c.enable_load_extension(False)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(f"""
    CREATE TABLE IF NOT EXISTS docs(path TEXT PRIMARY KEY, fuente TEXT, titulo TEXT, descr TEXT,
        mtime REAL, sha TEXT, nchunks INT, indexado REAL);
    CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, path TEXT, fuente TEXT, titulo TEXT,
        seccion TEXT, texto TEXT, ord INT);
    CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(titulo, seccion, texto,
        tokenize='unicode61 remove_diacritics 2');
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0(embedding float[{DIM}] distance_metric=cosine);
    """)
    return c


def http_json(url, payload, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def embed(texts, lote_max=8):
    out = []
    for i in range(0, len(texts), lote_max):
        lote = texts[i:i + lote_max]
        try:
            r = http_json(EMB_URL, {"input": lote})
            out += [d["embedding"] for d in sorted(r["data"], key=lambda d: d["index"])]
        except Exception:  # algún trozo demasiado largo para el lote: de uno en uno, recortando
            for t in lote:
                for lim in (2400, 1600, 900):
                    try:
                        out.append(http_json(EMB_URL, {"input": [t[:lim]]})["data"][0]["embedding"])
                        break
                    except Exception:
                        continue
                else:
                    raise
    return out


def rerank(query, docs):
    r = http_json(RR_URL, {"query": query, "documents": docs, "top_n": len(docs)}, timeout=RR_TIMEOUT)
    return {d["index"]: d["relevance_score"] for d in r["results"]}


# ---------------------------------------------------------------- ficheros
def iter_files():
    for f in CFG["fuentes"]:
        excl = f.get("excluir", []) + CFG.get("excluir_global", [])
        for raiz in f["rutas"]:
            raiz = os.path.expanduser(raiz)
            if os.path.isfile(raiz):
                cands = [raiz]
            elif os.path.isdir(raiz):
                cands = []
                for dp, dns, fns in os.walk(raiz):
                    dns[:] = [d for d in dns if not d.startswith(".") and d not in ("node_modules", "dist", ".next", "venv", "__pycache__", "build")]
                    for fn in fns:
                        cands.append(os.path.join(dp, fn))
            else:
                continue
            for p in cands:
                fn = os.path.basename(p)
                if not any(fnmatch.fnmatch(fn, pat) for pat in f.get("incluir", ["*.md"])):
                    continue
                rel = os.path.relpath(p, raiz) if os.path.isdir(raiz) else fn
                if any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(fn, pat) for pat in excl):
                    continue
                if EXCL_NOMBRE.search(fn):
                    continue
                try:
                    if os.path.getsize(p) > f.get("max_bytes", 400_000):
                        continue
                except OSError:
                    continue
                yield f["nombre"], p


FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)


def parse_doc(path, raw):
    titulo, descr, body = os.path.splitext(os.path.basename(path))[0], "", raw
    m = FM_RE.match(raw)
    if m:
        body = raw[m.end():]
        for line in m.group(1).splitlines():
            if line.startswith("name:"):
                titulo = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("description:"):
                descr = line.split(":", 1)[1].strip().strip('"')
    if not descr:
        h = re.search(r"^#\s+(.+)$", body, re.M)
        if h:
            descr = h.group(1).strip()
    return titulo, descr, body


def chunk_md(body):
    """Trocea por títulos y luego por párrafos (~1400 car., solape 200). Devuelve [(seccion, texto)]."""
    secciones, actual, buf = [], "", []
    for line in body.splitlines():
        h = re.match(r"^(#{1,4})\s+(.*)", line)
        if h:
            if "".join(buf).strip():
                secciones.append((actual, "\n".join(buf).strip()))
            actual, buf = h.group(2).strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        secciones.append((actual, "\n".join(buf).strip()))
    out = []
    for sec, txt in secciones:
        if len(txt) <= CHUNK_CHARS:
            out.append((sec, txt))
            continue
        paras, cur = re.split(r"\n\s*\n|\n(?=- |\* |\d+\. )", txt), ""
        for p in paras:
            if len(cur) + len(p) > CHUNK_CHARS and cur:
                out.append((sec, cur.strip()))
                cur = cur[-OVERLAP_CHARS:] + "\n" + p
            else:
                cur += "\n" + p
            while len(cur) > CHUNK_CHARS * 1.5:
                out.append((sec, cur[:CHUNK_CHARS].strip()))
                cur = cur[CHUNK_CHARS - OVERLAP_CHARS:]
        if cur.strip():
            out.append((sec, cur.strip()))
    # fusiona trozos diminutos con el anterior
    fus = []
    for sec, t in out:
        if fus and len(t) < 200 and len(fus[-1][1]) + len(t) < CHUNK_CHARS * 1.3:
            fus[-1] = (fus[-1][0], fus[-1][1] + "\n" + t)
        else:
            fus.append((sec, t))
    return fus


def borrar_doc(c, path):
    ids = [r[0] for r in c.execute("SELECT id FROM chunks WHERE path=?", (path,))]
    for i in ids:
        c.execute("DELETE FROM chunks_fts WHERE rowid=?", (i,))
        c.execute("DELETE FROM chunks_vec WHERE rowid=?", (i,))
    c.execute("DELETE FROM chunks WHERE path=?", (path,))
    c.execute("DELETE FROM docs WHERE path=?", (path,))


def index(force=False, verbose=True):
    c = db()
    t0 = time.time()
    vistos, nuevos, cambiados, trozos = set(), 0, 0, 0
    conocidos = {r[0]: (r[1], r[2]) for r in c.execute("SELECT path, mtime, sha FROM docs")}
    for fuente, p in iter_files():
        vistos.add(p)
        try:
            mt = os.path.getmtime(p)
        except OSError:
            continue
        if not force and p in conocidos and abs(conocidos[p][0] - mt) < 1e-6:
            continue
        raw = open(p, encoding="utf-8", errors="replace").read()
        sha = hashlib.sha1(raw.encode()).hexdigest()
        if not force and p in conocidos and conocidos[p][1] == sha:
            c.execute("UPDATE docs SET mtime=? WHERE path=?", (mt, p))
            continue
        titulo, descr, body = parse_doc(p, raw)
        piezas = chunk_md(redact(body))
        if not piezas:
            continue
        descr = redact(descr)
        # contexto que viaja con cada trozo: título + descripción + sección
        textos_emb = [f"{titulo}. {descr}\n{sec}\n{t}"[:2400] for sec, t in piezas]
        vecs = embed(textos_emb, lote_max=1)   # de uno en uno: las búsquedas nunca esperan a un lote entero
        if p in conocidos:
            cambiados += 1
        else:
            nuevos += 1
        borrar_doc(c, p)
        for o, ((sec, t), v) in enumerate(zip(piezas, vecs)):
            cur = c.execute("INSERT INTO chunks(path, fuente, titulo, seccion, texto, ord) VALUES(?,?,?,?,?,?)",
                            (p, fuente, titulo, sec, t, o))
            i = cur.lastrowid
            c.execute("INSERT INTO chunks_fts(rowid, titulo, seccion, texto) VALUES(?,?,?,?)", (i, f"{titulo} {descr}", sec, t))
            c.execute("INSERT INTO chunks_vec(rowid, embedding) VALUES(?, ?)", (i, sqlite_vec.serialize_float32(v)))
        c.execute("INSERT INTO docs VALUES(?,?,?,?,?,?,?,?)", (p, fuente, titulo, descr, mt, sha, len(piezas), time.time()))
        trozos += len(piezas)
        c.commit()
        if verbose:
            print(f"  + {fuente}: {p} ({len(piezas)} trozos)", flush=True)
    borrados = 0
    for p in list(conocidos):
        if p not in vistos:
            borrar_doc(c, p)
            borrados += 1
    c.commit()
    n = c.execute("SELECT count(*), (SELECT count(*) FROM docs) FROM chunks").fetchone()
    msg = f"{time.strftime('%F %T')} index: nuevos={nuevos} cambiados={cambiados} borrados={borrados} trozos_nuevos={trozos} total={n[1]} docs/{n[0]} trozos en {time.time()-t0:.1f}s"
    print(msg, flush=True)
    return msg


# ---------------------------------------------------------------- búsqueda
STOP = set("""a al algo como con cual cuando de del donde el ella en es esta este esto fue ha hay la las le lo los me mi mas más
no o para pero por que qué quien se si sí sin sobre su sus te tiene tu un una uno y ya yo dime dame cómo cuál dónde cuándo
quién hace hacer está están son ser the of to and is in""".split())


def fts_query(q):
    toks = [t for t in re.findall(r"[\wÀ-ÿ\-\.]+", q.lower()) if len(t) > 1 and t not in STOP]
    toks = [t.strip(".-") for t in toks if t.strip(".-")]
    return " OR ".join('"' + t.replace('"', "") + '"' for t in toks[:16])


def indexando():
    import fcntl
    try:
        with open(LOCK) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(f, fcntl.LOCK_UN)
                return False
            except OSError:
                return True
    except OSError:
        return False


def buscar(q, k=5, fuente=None, usar_rerank=True):
    t0 = time.time()
    c = db()
    N = 40
    filtro = " AND c.fuente=?" if fuente else ""
    args = [fuente] if fuente else []
    # vectorial
    qv = embed([q])[0]
    vec = c.execute("SELECT rowid, distance FROM chunks_vec WHERE embedding MATCH ? AND k=? ORDER BY distance",
                    [sqlite_vec.serialize_float32(qv), N * (4 if fuente else 1)]).fetchall()
    if fuente:
        ok = {r[0] for r in c.execute(f"SELECT id FROM chunks WHERE fuente=? AND id IN ({','.join(str(i) for i, _ in vec) or '0'})", [fuente])}
        vec = [x for x in vec if x[0] in ok]
    vec = vec[:N]
    # palabras clave
    fq = fts_query(q)
    kw = []
    if fq:
        kw = c.execute(f"""SELECT f.rowid, bm25(chunks_fts, 2.0, 1.5, 1.0) s FROM chunks_fts f JOIN chunks c ON c.id=f.rowid
            WHERE chunks_fts MATCH ? {filtro} ORDER BY s LIMIT ?""", [fq] + args + [N]).fetchall()
    # fusión RRF
    sc = {}
    for rank, (i, _) in enumerate(vec):
        sc[i] = sc.get(i, 0) + 1 / (60 + rank)
    for rank, (i, _) in enumerate(kw):
        sc[i] = sc.get(i, 0) + 1 / (60 + rank)
    cand = sorted(sc, key=sc.get, reverse=True)[:24]
    if not cand:
        return {"pregunta": q, "resultados": [], "ms": int((time.time() - t0) * 1000)}
    rows = {r[0]: r for r in c.execute(f"SELECT c.id, c.path, c.fuente, c.titulo, c.seccion, c.texto, d.descr, d.mtime FROM chunks c JOIN docs d ON d.path=c.path WHERE c.id IN ({','.join('?'*len(cand))})", cand)}
    t1 = time.time()
    if usar_rerank and indexando():
        usar_rerank = False   # con el indexador en marcha la CPU va justa: basta la fusión
    if usar_rerank:
        try:
            top = cand[:RR_N]   # el reranker reordena solo la cabeza; la cola sigue por RRF
            docs = [f"{rows[i][3]}. {rows[i][6]}\n{rows[i][4]}\n{rows[i][5]}"[:RR_CHARS] for i in top]
            rr = rerank(q, docs)
            final = sorted(range(len(top)), key=lambda j: rr.get(j, -99), reverse=True)
            puntos = {top[j]: rr.get(j, -99) for j in range(len(top))}
            puntos.update({i: -99 + sc[i] for i in cand[RR_N:]})
            orden = [top[j] for j in final] + cand[RR_N:]
        except Exception as e:  # sin reranker: se queda la fusión
            print("rerank falló:", e, file=sys.stderr)
            orden, puntos = cand, {i: sc[i] for i in cand}
    else:
        orden, puntos = cand, {i: sc[i] for i in cand}
    res, por_doc = [], {}
    for i in orden:
        r = rows[i]
        if por_doc.get(r[1], 0) >= 3:      # máx. 3 trozos por fichero
            continue
        por_doc[r[1]] = por_doc.get(r[1], 0) + 1
        res.append({"fuente": r[2], "fichero": r[1], "titulo": r[3], "descripcion": r[6], "seccion": r[4],
                    "fecha_fichero": time.strftime("%Y-%m-%d", time.localtime(r[7])),
                    "puntuacion": round(puntos[i], 3), "texto": r[5]})
        if len(res) >= k:
            break
    return {"pregunta": q, "resultados": res, "ms": int((time.time() - t0) * 1000), "ms_rerank": int((time.time() - t1) * 1000)}


def formatea(r, max_txt=900):
    out = [f"Búsqueda: {r['pregunta']}  ({r['ms']} ms)"]
    if not r["resultados"]:
        out.append("Sin resultados en la base de conocimiento.")
    for n, x in enumerate(r["resultados"], 1):
        out.append(f"\n[{n}] {x['titulo']} — {x['fuente']} · {x['fichero']} (fichero del {x['fecha_fichero']}, relevancia {x['puntuacion']})")
        if x["descripcion"]:
            out.append(f"    {x['descripcion'][:300]}")
        if x["seccion"]:
            out.append(f"    § {x['seccion']}")
        t = x["texto"].strip()
        out.append("    " + (t[:max_txt] + (" […]" if len(t) > max_txt else "")).replace("\n", "\n    "))
    out.append("\nCita la fuente ([n] + fichero). Si dos resultados se contradicen, manda el más reciente (fecha del fichero/nombre). "
               "Si el dato no sale en el trozo pero el fichero encaja, ábrelo entero con cat (está en este mismo servidor).")
    return "\n".join(out)


def stats():
    c = db()
    out = {"db": DB, "docs": c.execute("SELECT count(*) FROM docs").fetchone()[0],
           "trozos": c.execute("SELECT count(*) FROM chunks").fetchone()[0],
           "por_fuente": {f: [d, t] for f, d, t in c.execute(
               "SELECT fuente, count(*), sum(nchunks) FROM docs GROUP BY fuente")},
           "ultimo_indexado": time.strftime("%F %T", time.localtime(c.execute("SELECT max(indexado) FROM docs").fetchone()[0] or 0))}
    return out


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    def _send(self, code, obj, ctype="application/json"):
        b = (json.dumps(obj, ensure_ascii=False) if ctype == "application/json" else obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/health":
                return self._send(200, {"ok": True, **stats()})
            if u.path in ("/buscar", "/search"):
                q = (qs.get("q") or [""])[0].strip()
                if not q:
                    return self._send(400, {"error": "falta q"})
                rr = (qs.get("rerank") or [""])[0]
                r = buscar(q, int((qs.get("k") or ["5"])[0]), (qs.get("fuente") or [None])[0],
                           RR_DEFECTO if rr == "" else rr != "0")
                if (qs.get("formato") or [""])[0] == "texto":
                    return self._send(200, formatea(r), "text/plain")
                return self._send(200, r)
            return self._send(404, {"error": "rutas: /buscar?q=&k=&fuente=&formato=texto, /health"})
        except Exception as e:
            return self._send(500, {"error": str(e)})

    def log_message(self, *a):
        pass


def serve():
    port = int(CFG.get("api_port", 18852))
    s = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"API en 127.0.0.1:{port}", flush=True)
    s.serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["index", "buscar", "serve", "stats", "redact"])
    ap.add_argument("q", nargs="?")
    ap.add_argument("-k", type=int, default=5)
    ap.add_argument("--fuente")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--rerank", action="store_true")
    a = ap.parse_args()
    if a.cmd == "index":
        index(a.force)
    elif a.cmd == "buscar":
        r = buscar(a.q, a.k, a.fuente, a.rerank or RR_DEFECTO)
        print(json.dumps(r, ensure_ascii=False, indent=1) if a.json else formatea(r))
    elif a.cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=1))
    elif a.cmd == "redact":
        print(redact(sys.stdin.read()))
    else:
        serve()
