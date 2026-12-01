# RAG de Jarvis (conocimiento de Pau) — 8/10/2026

Búsqueda híbrida (vectorial + palabras clave) con reranking sobre lo que Pau y Claude han dejado escrito.
Independiente del agente: hoy lo usa OpenClaw (skill `buscar-conocimiento`), mañana Hermes (MCP o HTTP).

## Piezas (todo en el servidor de casa, usuario normal, units de systemd --user)
| Pieza | Dónde | Unit |
|---|---|---|
| Embeddings bge-m3 (Q8, CPU, 1024 dims) | llama.cpp b11499 `127.0.0.1:18850/v1/embeddings` | `jarvis-rag-embed.service` |
| Reranker bge-reranker-v2-m3 (Q8, CPU), opcional y PARADO | `127.0.0.1:18851/v1/rerank` | `jarvis-rag-rerank.service` (disabled) |
| API de búsqueda | `127.0.0.1:18852/buscar?q=&k=&fuente=&formato=texto` · `/health` | `jarvis-rag-api.service` |
| Reindexado incremental (mtime+sha1, solo cambiados, borra los desaparecidos) | cada 15 min | `jarvis-rag-index.timer` |
| Índice | `~/jarvis-control/rag/var/rag.sqlite` (SQLite + sqlite-vec + FTS5) | — |
| Modelos y binarios | `/mnt/datos/jarvis-rag/{models,llamacpp}` | — |

Código: `~/jarvis-control/rag/rag.py` (index | buscar | serve | stats | redact), fuentes en `fuentes.json` (plantilla: `fuentes.example.json`),
CLI `~/jarvis-control/bin/buscar-conocimiento`, servidor MCP `mcp_server.py` (herramienta `buscar_conocimiento`),
skill de OpenClaw `~/.openclaw/workspace/skills/buscar-conocimiento/SKILL.md`.

## Cómo busca
1. Pregunta → embedding bge-m3 → 40 vecinos (coseno, sqlite-vec).
2. Pregunta → términos (sin palabras vacías, sin tildes) → FTS5 bm25 (40).
3. Fusión RRF (k=60) → máx. 3 trozos por fichero → k resultados con fichero, fecha y sección (~0,1 s).
4. Reranker OPCIONAL (`rerank=1` o `"rerank_por_defecto": true`): bge-reranker-v2-m3 reordena los 10 primeros. En este servidor
   (CPU compartida, carga ~10) tarda 5-9 s y solo ganó 1 acierto de 22 → APAGADO por defecto y la unit `jarvis-rag-rerank` parada
   (`systemctl --user enable --now jarvis-rag-rerank` para usarlo). Si no responde en 8 s o el indexador está en marcha, se omite.
Trozos de ~1400 caracteres por títulos/párrafos; cada trozo se embebe con título + descripción del fichero.

## Secretos
No se indexan ficheros con nombre de credenciales/tokens/.env (lista en `EXCL_NOMBRE` y `excluir_global`), y en el resto
se tapan con `[SECRETO]`: claves conocidas (prefijos de OpenAI/Anthropic, JWT, tokens de GitHub y Google, sbp_, vcp_, bots de Telegram…), `clave=valor`,
`sshpass -p`, contraseñas entre comillas y cadenas largas de alta entropía. Probar: `echo texto | venv/bin/python rag.py redact`.

## Añadir una fuente
Editar `fuentes.json` (nombre, rutas, incluir/excluir) y `systemctl --user start jarvis-rag-index`.
Cambiar de modelo de embeddings = borrar `var/rag.sqlite` y reindexar (`rag.py index --force`).

## Usarlo desde otro agente
- HTTP: `curl -s '127.0.0.1:18852/buscar?q=...&formato=texto'`
- MCP (stdio, SDK `mcp<2` fijado: la 2.x renombró FastMCP): `~/jarvis-control/rag/venv/bin/python ~/jarvis-control/rag/mcp_server.py`
  (Hermes: `mcp_servers: {conocimiento: {command: ..., args: [...]}}`; OpenClaw: `openclaw mcp add` → `mcp.servers`).
