<p align="center"><img src="docs/cover.png" alt="jarvis-control" width="100%"></p>

# jarvis-control

Asistente personal autoalojado: un servidor Debian 24/7 que enciende, mira y maneja los PCs Windows, el portátil y el móvil de casa, y reparte cada petición entre varios modelos de IA con relevo automático.

![Licencia MIT](https://img.shields.io/badge/licencia-MIT-blue)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Bash](https://img.shields.io/badge/Bash-scripts-4EAA25?logo=gnubash&logoColor=white)
![PowerShell](https://img.shields.io/badge/PowerShell-Windows-5391FE?logo=powershell&logoColor=white)
![Estado](https://img.shields.io/badge/estado-en%20uso%20diario-brightgreen)

Es la capa de "manos" de un asistente que vive en un servidor de casa y se habla por Telegram, por voz o desde una app. El agente conversacional es [OpenClaw](https://github.com/openclaw/openclaw); este repositorio es todo lo que lo conecta con el mundo físico: encender el PC solo cuando hace falta, controlarlo por SSH y UI Automation, hablarle por voz, mover ficheros del móvil, avisar sin dar la lata y no gastar tokens en lo que no los necesita.

## Qué hace

- **Router multi-modelo con relevo** (`ai/router.py`): cada tarea tiene un perfil (`fast`, `smart`, `long`, `code`, `vision`, `pro`) con una cadena ordenada de proveedores (Groq, Gemini, OpenRouter, NVIDIA, Codex). Ante un 429, un corte o un error salta al siguiente sin que el usuario se entere.
- **Router de peticiones** (`bin/router-peticion.py`): decide quién atiende cada mensaje. "sube el volumen" no pasa por ningún modelo (lo resuelve un script en milisegundos); lo trivial va al modelo más barato y solo lo complejo llega al grande.
- **Control de los Windows desde Linux** (`bin/pc-ctl.sh`, `bin/portatil-ctl.sh`, `bin/cua.sh`, `windows/`): PowerShell por OpenSSH, capturas, abrir programas en la sesión interactiva, UI Automation, Chrome por CDP, gestión de pantallas.
- **Encendido seguro** (`bin/wake-pc.sh`): Wake-on-LAN y, solo si *todas* las señales independientes dicen que el PC sigue apagado, pulsa un enchufe inteligente Tuya. Con `--simulacro` se prueba sin tocar nada.
- **Voz** (`voice/`, `windows/voice/`): palabra de activación en el PC (openWakeWord + Vosk en español), verificación de locutor, y un puente en el servidor que transcribe, piensa y habla, para que ninguna clave de API viaje al PC. Incluye un HUD flotante en Tkinter.
- **Móvil** (`movil-hub/`, `bin/movil-ctl.sh`): hub HTTP + WebSocket escrito solo con la librería estándar; el móvil abre la conexión hacia fuera, así funciona detrás de cualquier NAT.
- **Fiabilidad**: autorreparación con catálogo de sondas y recetas (`bin/autorepara.sh`), vigía de turnos que detecta mensajes sin respuesta (`bin/turno-vigia.py`), guarda "dicho vs hecho" que pilla respuestas que afirman haber hecho algo que no se hizo (`bin/guarda-dicho-hecho.py`) y un único punto de avisos con franja de silencio y antirrepetición (`bin/avisar.sh`).
- **RAG** (`rag/`): búsqueda híbrida (vectorial + palabras clave) sobre notas propias con `sqlite-vec`, que tapa secretos antes de indexar nada.

## Capturas

Salida real de `./demo.sh` (sin hardware, sin claves y sin red):

| | |
|---|---|
| ![Router con relevo](docs/screenshots/demo-router.png) | ![Router de peticiones](docs/screenshots/demo-peticiones.png) |
| Router multi-modelo: dos proveedores "sin cuota" simulados y relevo al tercero; si todos caen, error controlado. | Router de peticiones: la capa léxica resuelve las órdenes directas sin llamar a ningún modelo. |
| ![Encendido seguro](docs/screenshots/demo-wake.png) | ![Hub del móvil](docs/screenshots/demo-hub.png) |
| Encendido seguro en simulacro: WoL, espera, revisión de señales y solo entonces "pulsaría" la Tuya. | Hub del móvil: `/health` y `/devices` con token. |

![RAG tapa secretos](docs/screenshots/demo-secretos.png)

## Arquitectura

```mermaid
flowchart LR
    TG[Telegram / app / voz] --> OC[OpenClaw<br/>agente conversacional]
    subgraph SRV[Servidor Debian 24/7]
        OC --> RP[router-peticion.py<br/>quién atiende]
        RP -->|directo| BIN[scripts bin/<br/>volumen, música, WoL...]
        RP -->|trivial / normal / compleja| AR[ai/router.py<br/>relevo entre proveedores]
        VB[voice/bridge.py<br/>STT + agente + TTS]
        HUB[movil-hub.py<br/>HTTP + WebSocket]
        VIG[autorepara / turno-vigia<br/>avisar.sh]
        RAG[(rag/ sqlite-vec)]
    end
    AR --> APIS[Groq / Gemini / OpenRouter / NVIDIA / Codex]
    BIN -->|WoL + Tuya| PC
    BIN -->|OpenSSH + PowerShell| PC[PC Windows<br/>windows/*.ps1, Chrome CDP]
    BIN -->|túnel SSH inverso| PORT[Portátil WSL2]
    PC -->|"wake word"| VB
    MOV[Móvil Android] -->|WebSocket saliente| HUB
    PORT -. jarvis-sync pull .-> SRV
```

- **Servidor**: la fuente de la verdad. Todo lo que se puede resolver con APIs se queda aquí; el PC solo se enciende cuando la tarea lo necesita, y se apaga solo por inactividad (`bin/idle-watchdog.sh`).
- **Windows**: `windows/Install-Jarvis.ps1` prepara el PC una vez (OpenSSH, clave del servidor, WoL, tarea de arranque). Los scripts `Jarvis-*.ps1` corren en la sesión del usuario para poder abrir ventanas y leer la interfaz.
- **Máquinas detrás de NAT** (portátil, móvil, PC de un evento): abren ellas un túnel SSH inverso o un WebSocket hacia el servidor; nunca al revés. `sync/` les lleva los scripts que les tocan según su rol, en modo *pull* y sin borrar nada.

## Tecnologías

- Python 3.11 (solo librería estándar en las piezas de red: router, hub, puente de voz)
- Bash, systemd `--user` (servicios y timers), OpenSSH, rsync
- PowerShell, UI Automation, Chrome DevTools Protocol, Cua Driver
- openWakeWord, Vosk, Groq Whisper, Edge TTS, Tkinter (HUD)
- `sqlite-vec` + embeddings bge-m3 en llama.cpp (RAG), MCP
- Wake-on-LAN, Tuya (API cloud), ADB inalámbrico, Termux, ntfy
- pytest

## Puesta en marcha

### Probarlo sin hardware (modo demo)

Requisitos: Python 3.10+, Bash y `curl`. No hace falta instalar nada más para la demo.

```bash
git clone https://github.com/pau-olive/jarvis-control.git
cd jarvis-control
./demo.sh              # recorre las cinco demos
./demo.sh router       # o solo una: router | peticiones | secretos | wake | hub
```

`demo.sh` trabaja sobre una carpeta temporal como `JC_HOME`, así que no toca nada de tu sistema. El router tiene su propio modo demo con proveedores simulados:

```bash
JARVIS_DEMO=1 python3 ai/router.py --status
JARVIS_DEMO=1 python3 ai/router.py --profile smart --json "hola"
JARVIS_DEMO=1 JARVIS_DEMO_FALLAN=groq,gemini python3 ai/router.py "hola"   # fuerza relevos
```

### Tests

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q
```

Cubren el relevo del router (modo demo), la capa léxica del router de peticiones, el filtro de secretos del RAG, el hub del móvil (incluido que exija token desde fuera), el recorrido completo de `demo.sh` y la sintaxis de todos los scripts Python y Bash.

### Instalación real

1. Copia `config.env.example` a `config.env` y `secrets.env.example` a `secrets.env` (permisos 600). Rellena IP y MAC del PC, usuario de Windows, puertos de los túneles, chat de Telegram y claves de los proveedores que quieras usar (con una basta: el router salta los que no tienen clave).
2. Genera una clave SSH para el servidor (`~/.ssh/jarvis_pc`) y, en el PC, copia la carpeta `windows\` a `C:\Jarvis\` y ejecuta como administrador:
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\Jarvis\Install-Jarvis.ps1
   ```
3. Comprueba desde el servidor: `bin/pc-ctl.sh status` (debe decir `ready`).
4. Opcional: voz (`voice/README.md`), RAG (`rag/README.md`, `pip install -r rag/requirements.txt`), portátil y móvil (`sync/manifiesto.conf`, `bin/movil-ctl.sh`).

## Uso

```bash
bin/wake-pc.sh                         # enciende el PC y espera a que esté listo
bin/pc-ctl.sh exec 'Get-Process | Sort CPU -desc | Select -First 5'
bin/pc-ctl.sh screenshot /tmp/pc.png --ancho 1600
bin/pc-ctl.sh show "https://www.youtube.com"   # lo abre en la pantalla del PC
bin/cua.sh pc herramientas             # Cua Driver: leer y pulsar ventanas en segundo plano
bin/musica.sh "lofi para estudiar"     # busca y reproduce en el PC
python3 ai/router.py --profile code "explica este error: ..."
python3 bin/router-peticion.py "apaga el PC"   # -> {"clase": "directo", "comando": "PC_APAGAR", ...}
bin/avisar.sh tarea "Copia terminada" # respeta silencio y antirrepetición
bin/jarvis estado                      # estado de la voz y el HUD
```

## Estructura del repositorio

```
ai/            router multi-modelo con relevo y banco de pruebas de modelos
bin/           scripts del servidor: control de PCs, portátil y móvil, navegador, voz,
               avisos, autorreparación, vigías, proxy OpenAI-compatible para Gemini
lib/           utilidades compartidas (API de Gmail, PowerShell de audio y ventanas)
windows/       lado Windows: instalación, acciones en sesión, CDP, pantallas, enrolado
  voice/       cliente de voz: wake word, verificación de locutor, HUD
voice/         puente de voz del servidor (STT, agente, TTS, voz en vivo)
movil-hub/     hub HTTP + WebSocket para la app del móvil
rag/           RAG híbrido con sqlite-vec y servidor MCP
triaje/        bancos de frases y evaluación de los clasificadores
ahorro/        medición de tokens y "puerta de ahorro" (propuesta, no activa)
sync/          sincronización por roles hacia portátil y otras máquinas
modulos/       opcionales: banco-voz (pruebas del puente de voz) y movil-bateria
               (vaciar el móvil a un disco con verificación md5)
tests/         pytest
demo.sh        recorrido sin hardware
```

## Decisiones técnicas

- **El PC solo se enciende si hace falta.** Todo lo que se puede hacer por API se hace en el servidor. Y encender tiene dos niveles: Wake-on-LAN primero y, solo si ping, sshd, túnel CDP, ARP y `pc-ctl status` coinciden en que sigue apagado, se corta y da corriente con el enchufe Tuya. Pulsar a ciegas un PC encendido es peor que no encenderlo.
- **Clasificar antes de pensar.** Medido sobre 485 turnos reales: cada turno pagaba unos 21.000 tokens de prompt de sistema aunque fuera "sube el volumen". La capa léxica del router de peticiones resuelve las órdenes directas en milisegundos y sin modelo; detrás hay un clasificador local opcional (Ollama) que, si no responde, degrada a "normal" en vez de romper. Antes de enchufarlo se corrió en *modo sombra* (`bin/router-sombra.py`): clasifica y apunta, pero el mensaje sigue su camino de siempre.
- **Relevo, no reintentos.** El router no insiste en un proveedor con cuota agotada: lo marca y pasa al siguiente de la cadena del perfil. Las cadenas mezclan proveedores distintos para que un corte de uno no tumbe el perfil entero.
- **Las conexiones se abren desde dentro de la NAT.** Portátil, móvil y PCs de eventos abren túneles inversos o WebSockets salientes; el servidor nunca necesita abrir puertos en otra red. La sincronización es *pull* con rsync, sin `--delete` y con copia de lo que sustituye.
- **Sin dependencias en lo crítico.** Router, hub del móvil y puente de voz usan solo la librería estándar de Python: arrancan en cualquier Debian sin entornos virtuales y no se rompen por una actualización de paquetes.

## Estado y siguientes pasos

En uso diario en casa desde agosto de 2026. Esta es una versión pública saneada: direcciones, usuarios, tokens y nombres de equipos se han sustituido por placeholders de `config.env.example` y `secrets.env.example`.

- Lo que se puede comprobar sin hardware (router, router de peticiones, RAG `redact`, simulacro de encendido, hub del móvil) está cubierto por `demo.sh` y por los tests.
- El control real de Windows, la voz y el móvil necesitan los equipos; no hay emulador.
- Muchos scripts suponen OpenClaw como agente y algunas rutas de su configuración (`~/.openclaw/`). Separar esa dependencia detrás de una interfaz es el siguiente paso pendiente.
- `ahorro/puerta-ahorro.py` es una propuesta medida pero no activada.
- Faltan tests de los scripts Bash de control (hoy solo se comprueba su sintaxis).

## Licencia

MIT, ver [LICENSE](LICENSE).

## Autor

Pau Olivé - https://pau-olive.github.io - https://github.com/pau-olive
