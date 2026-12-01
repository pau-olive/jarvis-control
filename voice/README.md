# Jarvis por voz — "Hey Jarvis" desde el PC

Hablas al micrófono del PC y Jarvis responde por el altavoz. El PC solo graba y
reproduce: transcribir, pensar y hablar ocurre en el servidor, así **ninguna
clave de API viaja al PC**.

```
PC (PC_IP)                               servidor (IP LAN)        
┌─────────────────────────┐              ┌──────────────────────────────┐
│ jarvis_voice.py         │  POST /turn  │ bridge.py  :18830            │
│  · openWakeWord (ing.)  │ ───audio───► │  1. STT   Groq whisper-v3-turbo│
│  · Vosk es (español)    │              │  2. agente OpenClaw (gateway) │
│  · graba hasta silencio │ ◄──audio───  │  3. TTS   Edge es-ES-Alvaro   │
└─────────────────────────┘              └──────────────────────────────┘
```

## Servidor

- `voice/bridge.py` — servicio `jarvis-voice-bridge.service` (systemd --user),
  escucha en `0.0.0.0:18830`. Token en `state/voice-token` (600).
- Endpoints: `/health`, `/stt`, `/ask`, `/tts`, `/turn` (todo en uno).
- Ver token: `python3 voice/bridge.py --print-token`
- Logs: `journalctl --user -u jarvis-voice-bridge -f`

## PC (C:\Jarvis\voice)

- `jarvis_voice.py` + `config.json` + modelo `vosk-es\` (57 MB).
- Tarea programada **Jarvis-Voice**: arranca al iniciar sesión del usuario de Windows,
  supervisada por `Jarvis-Voice.ps1` (si el proceso muere, reintenta a los 10 s).
- Log: `C:\Jarvis\voice\jarvis-voice.log`.

### Dos detectores, y por qué

El modelo `hey_jarvis` de openWakeWord está entrenado en inglés. Medido en este
PC con la misma frase: **1.00 pronunciada en inglés, 0.29 en español**. Bajar el
umbral hasta que valiese para el español dispararía con cualquier ruido, así que
corre en paralelo un segundo detector **Vosk en español** con la gramática
limitada a `hey jarvis / oye jarvis / jarvis`. Cualquiera de los dos activa.

### Micrófono

`"microfono": "auto"` mide todas las entradas MME al arrancar y elige la que
capta señal. En este PC gana la **LifeCam HD-3000** (nivel ~900); los auriculares
Corsair HS80 aparecen como dispositivo por defecto de Windows pero entregan
silencio digital cuando están apagados. Para fijar uno: `"microfono": "Corsair"`
(subcadena del nombre) o su índice. Igual con `"altavoz"`.

### Comprobaciones

```powershell
python C:\Jarvis\voice\jarvis_voice.py --list-devices     # dispositivos
python C:\Jarvis\voice\jarvis_voice.py --test             # graba 4 s y responde
python C:\Jarvis\voice\jarvis_voice.py --simular C:\Jarvis\voice\wake_es.wav
schtasks /run /tn Jarvis-Voice                            # arrancar
schtasks /end /tn Jarvis-Voice                            # parar
```

## Ajustes útiles (`config.json`)

| clave | para qué |
|---|---|
| `umbral_wakeword` | 0.45; súbelo si se activa solo, bájalo si no te oye |
| `frases_activacion` | frases del detector español |
| `silencio_ms` | 1100; silencio que cierra la frase |
| `max_segundos_frase` | 12 |
| `sesion` | clave de sesión del agente (memoria de la conversación) |

Latencia medida de extremo a extremo: **6–9 s** desde que terminas de hablar.
