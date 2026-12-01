#!/usr/bin/env python3
"""Detector de palabra de activación «Jarvis» con Picovoice Porcupine (13/10/2026).

Fiable, on-device, keyword «jarvis» DE FÁBRICA (built-in). Es el motor de wake por
defecto en modo voz_mas_wake (Vosk quedó de fallback: no emitía el FINAL en runtime).
Requiere un AccessKey GRATIS de Picovoice (console.picovoice.ai). Se lee, por orden:
  1) cfg["porcupine_access_key"]  ó  cfg["live_porcupine_key"]
  2) variable de entorno PV_ACCESS_KEY
  3) fichero  <dir voice>\\porcupine.key   (una línea con la clave)
Si no hay clave o no está instalado pvporcupine, LANZA excepción y jarvis_live cae
al motor de fallback (Vosk) -> nunca deja a Pau sin wake.

Uso:
  w = WakePorcupine(cfg, dir_voice)      # lanza si no hay clave/paquete
  if w.procesar(bloque_int16_16k):       # numpy int16 mono 16 kHz -> «Jarvis»
      ...
  w.cerrar()
"""
import os

try:
    from jarvis_live import log as _log
except Exception:
    def _log(m):
        print("[wake_porcupine]", m)


class WakePorcupine:
    def __init__(self, cfg, dir_voice):
        import pvporcupine                      # lanza si no está instalado
        key = (cfg.get("porcupine_access_key") or cfg.get("live_porcupine_key")
               or os.environ.get("PV_ACCESS_KEY") or "").strip()
        if not key:
            kf = os.path.join(dir_voice, "porcupine.key")
            if os.path.exists(kf):
                try:
                    key = open(kf, encoding="utf-8").read().strip()
                except OSError:
                    key = ""
        if not key:
            raise RuntimeError("sin AccessKey de Picovoice (ponla en el fichero "
                               "C:\\Jarvis\\voice\\porcupine.key, en config "
                               "porcupine_access_key, o en la env PV_ACCESS_KEY)")
        sens = float(cfg.get("live_porcupine_sensibilidad", 0.5))
        kw = cfg.get("live_porcupine_keyword", "jarvis")
        self.pp = pvporcupine.create(access_key=key, keywords=[kw], sensitivities=[sens])
        self.frame = self.pp.frame_length          # 512
        self.rate = self.pp.sample_rate            # 16000
        self._buf = []
        self.keyword = kw
        self.sens = sens
        self.debug = bool(cfg.get("live_wake_debug", False))
        self._n = 0
        _log(f"[wake] Porcupine listo · keyword «{kw}» · sensibilidad {sens}")

    def procesar(self, bloque_int16) -> bool:
        """Alimenta el bloque del micro (int16 16 kHz) en trozos de frame_length.
        Devuelve True si detecta la palabra de activación en este bloque."""
        self._buf.extend(int(x) for x in bloque_int16)
        hit = False
        while len(self._buf) >= self.frame:
            frame = self._buf[:self.frame]
            del self._buf[:self.frame]
            try:
                if self.pp.process(frame) >= 0:
                    hit = True
                    self._buf.clear()              # limpiar tras detectar
                    break
            except Exception:
                break
        if hit:
            self._n += 1
            if self.debug:
                _log(f"[wake] Porcupine detectó «{self.keyword}» (#{self._n})")
        return hit

    def cerrar(self):
        try:
            self.pp.delete()
        except Exception:
            pass
