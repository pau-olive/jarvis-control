#!/usr/bin/env python3
"""Detector de palabra «Jarvis» con VOSK en KEYWORD-SPOTTING (13/10/2026, v3).

Gramática RESTRINGIDA `["jarvis","[unk]"]`. Dos disparos:
  * PARCIAL (rápido, por defecto ON): dispara si el ÚLTIMO token del parcial es la
    palabra durante N bloques SEGUIDOS (`live_wake_seguidos`). Por ÚLTIMO token, NO
    substring: así no se queda «pegado» (el bug v1 que falseaba con todo) y no hace
    falta que Vosk cierre la locución (en runtime casi nunca llega al FINAL porque
    el micro deja de alimentar al callar).
  * FINAL (tras pausa): dispara si contiene la palabra con CONFIANZA acústica
    (`SetWords`) >= `live_wake_conf`. La voz real de Pau da ~1.0; impostores/otra
    habla no sacan la palabra. Liston 0.6 por defecto (real sobra, deja margen).

Logging de diagnóstico (`live_wake_debug`, ON por defecto): registra lo que Vosk
transcribe y la confianza en cada FINAL, y los parciales con «jarvis», aunque NO
dispare. Para ver qué puntúa el «Jarvis» real.

Config: live_vosk_model, live_wake_palabras(["jarvis"]), live_wake_conf(0.6),
        live_wake_parcial(true), live_wake_seguidos(3), live_wake_debug(true)
"""
import json
import os
import time

try:
    from jarvis_live import log as _log
except Exception:
    def _log(m):
        print("[wake_vosk]", m)


class WakeVosk:
    def __init__(self, cfg, dir_voice):
        import vosk
        try:
            vosk.SetLogLevel(-1)
        except Exception:
            pass
        ruta = cfg.get("live_vosk_model") or os.path.join(dir_voice, "vosk-es")
        if not os.path.isdir(ruta):
            raise RuntimeError(f"sin modelo vosk en {ruta}")
        self._vosk = vosk
        self.model = vosk.Model(ruta)
        self.rate = int(cfg.get("live_vosk_rate", 16000))
        palabras = cfg.get("live_wake_palabras") or ["jarvis"]
        self.palabras = [str(p).lower() for p in palabras]
        self._grammar = json.dumps(self.palabras + ["[unk]"])
        self.keyword = "/".join(self.palabras)
        self.min_conf = float(cfg.get("live_wake_conf", 0.6))
        self.parcial = bool(cfg.get("live_wake_parcial", False))
        self.seguidos = int(cfg.get("live_wake_seguidos", 3))
        self.debug = bool(cfg.get("live_wake_debug", True))
        self._cuenta = 0
        self._ult_log = 0.0
        self.rec = self._nuevo_rec()

    def _nuevo_rec(self):
        rec = self._vosk.KaldiRecognizer(self.model, self.rate, self._grammar)
        try:
            rec.SetWords(True)
        except Exception:
            pass
        return rec

    def _reset(self):
        self.rec = self._nuevo_rec()
        self._cuenta = 0

    def _confs(self, res):
        try:
            d = json.loads(res)
        except Exception:
            return 0.0, ""
        mejor = 0.0
        for w in (d.get("result") or []):
            if str(w.get("word", "")).lower() in self.palabras:
                mejor = max(mejor, float(w.get("conf", 0.0)))
        return mejor, (d.get("text", "") or "")

    def procesar(self, bloque_int16) -> bool:
        try:
            b = bloque_int16.astype("<i2").tobytes() if hasattr(bloque_int16, "astype") else bytes(bloque_int16)
            if self.rec.AcceptWaveform(b):
                conf, text = self._confs(self.rec.Result())
                hit = conf >= self.min_conf
                if self.debug and (text or conf):
                    _log(f"wake vosk FINAL: texto={text!r} jarvis_conf={conf:.2f} "
                         f"(liston {self.min_conf}) -> {'DISPARA' if hit else 'no'}")
                self._reset()
                return hit
            if self.parcial:
                p = json.loads(self.rec.PartialResult()).get("partial", "").strip().lower()
                toks = p.split()
                ult = toks[-1] if toks else ""
                if ult in self.palabras:
                    self._cuenta += 1
                    if self.debug and time.time() - self._ult_log > 0.4:
                        self._ult_log = time.time()
                        _log(f"wake vosk PARCIAL: {p!r} (ult={ult!r}, cuenta={self._cuenta}/{self.seguidos})")
                else:
                    self._cuenta = 0
                if self._cuenta >= self.seguidos:
                    if self.debug:
                        _log(f"wake vosk PARCIAL dispara: {p!r}")
                    self._reset()
                    return True
            return False
        except Exception as e:
            try:
                _log(f"wake vosk error: {type(e).__name__}: {e}")
            except Exception:
                pass
            return False

    def cerrar(self):
        pass
