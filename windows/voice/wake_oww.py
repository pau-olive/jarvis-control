#!/usr/bin/env python3
"""Detector de palabra de activación «Hey Jarvis» con openWakeWord (14/10/2026).

GRATIS, 100% local, sin cuenta ni clave. Modelo pre-entrenado oficial `hey_jarvis`
(el de Home Assistant). Motor de wake por defecto en voz_mas_wake.

Modelos (ONNX) en  <voice>\\modelos\\oww\\  (copiados del paquete openwakeword, para
NO tirar de internet al arrancar): hey_jarvis_v0.1.onnx, melspectrogram.onnx,
embedding_model.onnx. Si no están ahí, cae a los del paquete (si openwakeword los
descargó). Requiere `pip install openwakeword`.

MEDIDO (14/10, TTS + banco de Pau, bloques de 1280 como runtime):
  habla normal / impostores -> score 0.000 (0 falsos positivos).
  «Hey Jarvis» en TTS es-ES -> 0.02-1.00 (BAJO y variable: el modelo es de voz
  INGLESA; un español pronuncia distinto). Por eso el umbral se deja BAJO y se
  CALIBRA con la voz real de Pau (diag [wake] loguea el score).

Config:
  live_wake_engine     "openwakeword"
  live_oww_umbral       0.05   -> liston (ajustable con lo que loguee [wake])
  live_oww_dir / live_oww_modelo  -> rutas (por defecto <voice>\\modelos\\oww)
  live_wake_debug       true   -> loguea score por frame con sonido y al disparar
"""
import os
import time

try:
    from jarvis_live import log as _log
except Exception:
    def _log(m):
        print("[wake_oww]", m)


class WakeOWW:
    def __init__(self, cfg, dir_voice):
        from openwakeword.model import Model
        import numpy as np
        self._np = np
        oww_dir = cfg.get("live_oww_dir") or os.path.join(dir_voice, "modelos", "oww")
        modelo = cfg.get("live_oww_modelo") or os.path.join(oww_dir, "hey_jarvis_v0.1.onnx")
        kw = {"inference_framework": "onnx"}
        if os.path.exists(modelo):
            kw["wakeword_models"] = [modelo]
            mel = os.path.join(oww_dir, "melspectrogram.onnx")
            emb = os.path.join(oww_dir, "embedding_model.onnx")
            extra = {}
            if os.path.exists(mel):
                extra["melspec_model_path"] = mel
            if os.path.exists(emb):
                extra["embedding_model_path"] = emb
            try:
                self.m = Model(**kw, **extra)
            except TypeError:
                self.m = Model(**kw)              # versión sin *_model_path
        else:
            # sin fichero local: usar el built-in del paquete (si está descargado)
            self.m = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self.umbral = float(cfg.get("live_oww_umbral", 0.05))
        self.keyword = "hey_jarvis"
        self.debug = bool(cfg.get("live_wake_debug", False))
        self._ult_log = 0.0
        self._n = 0
        _log(f"[wake] openWakeWord listo · hey_jarvis · umbral {self.umbral}")

    def procesar(self, bloque_int16) -> bool:
        x = self._np.asarray(bloque_int16, dtype=self._np.int16).ravel()
        try:
            pr = self.m.predict(x)
        except Exception as e:
            _log(f"[wake] oww error: {type(e).__name__}: {e}")
            return False
        score = max((float(v) for v in pr.values()), default=0.0)
        hit = score >= self.umbral
        if self.debug and (hit or score > 0.02):
            now = time.time()
            if hit or now - self._ult_log > 1.0:
                self._ult_log = now
                _log(f"[wake] hey_jarvis score={score:.3f} (umbral {self.umbral})"
                     f"{' -> DISPARA' if hit else ''}")
        if hit:
            self._n += 1
        return hit

    def cerrar(self):
        pass
