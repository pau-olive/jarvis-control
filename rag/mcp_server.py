#!/usr/bin/env python3
"""Servidor MCP (stdio) del RAG de Jarvis: herramienta `buscar_conocimiento`.
Sirve para OpenClaw (mcp.servers), Hermes Agent, Claude Code… Habla con la API HTTP local
(RAG_URL, por defecto http://127.0.0.1:18852)."""
import json, os, urllib.parse, urllib.request
from mcp.server.fastmcp import FastMCP

URL = os.environ.get("RAG_URL", "http://127.0.0.1:18852")
mcp = FastMCP("conocimiento-pau")


@mcp.tool()
def buscar_conocimiento(pregunta: str, k: int = 5, fuente: str = "") -> str:
    """Busca en la base de conocimiento de Pau: memorias de Claude (trabajo, proyectos, máquinas,
    Jarvis, decisiones y reglas de Pau), manual de Jarvis y documentación de los proyectos
    (trabajo y proyectos propios). Úsala ANTES de contestar preguntas sobre
    su trabajo, sus proyectos, las máquinas de Pau (HP, ASUS, PC, servidor), Jarvis o decisiones pasadas.
    Devuelve trozos con su fichero de origen: cítalo en la respuesta.
    fuente (opcional): claude-memoria | jarvis-manual | trabajo-docs | proyectos-docs."""
    qs = {"q": pregunta, "k": max(1, min(int(k), 10)), "formato": "texto"}
    if fuente:
        qs["fuente"] = fuente
    with urllib.request.urlopen(f"{URL}/buscar?{urllib.parse.urlencode(qs)}", timeout=90) as r:
        return r.read().decode()


if __name__ == "__main__":
    mcp.run()
