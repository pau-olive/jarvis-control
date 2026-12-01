"""Detector de FIN DE TURNO semantico (smart-turn v3 de pipecat, ONNX, 8 MB,
multilingue). Dice si lo que Pau lleva dicho suena a frase TERMINADA o a pausa
a media frase. Sin transformers: el log-mel de Whisper hecho con numpy
(filtros en mel_filters_whisper80.npy). ~10-30 ms por llamada en CPU."""
import os
import numpy as np
import onnxruntime as ort

DIR = os.path.dirname(os.path.abspath(__file__))


class FinDeTurno:
    def __init__(self, modelo=None, filtros=None):
        modelo = modelo or os.path.join(DIR, "modelos", "smart-turn-v3.2-cpu.onnx")
        filtros = filtros or os.path.join(DIR, "modelos", "mel_filters_whisper80.npy")
        so = ort.SessionOptions()
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.s = ort.InferenceSession(modelo, sess_options=so, providers=["CPUExecutionProvider"])
        self.mel = np.load(filtros).astype(np.float32)          # (201, 80)
        self.ventana = np.hanning(401)[:-1].astype(np.float32)  # hann periodica 400

    def rasgos(self, audio):
        x = audio.astype(np.float32)
        if x.dtype != np.float32 or np.abs(x).max() > 1.5:
            x = x / 32768.0
        # como pipecat: ultimos 8 s, y si es mas corto, ceros DELANTE; despues
        # se normaliza el bloque entero (do_normalize)
        x = x[-8 * 16000:]
        if len(x) < 8 * 16000:
            x = np.pad(x, (8 * 16000 - len(x), 0))
        pad = ((x - x.mean()) / np.sqrt(x.var() + 1e-7)).astype(np.float32)
        # STFT centrado (reflect), n_fft 400, hop 160
        y = np.pad(pad, (200, 200), mode="reflect")
        nfr = 1 + (len(y) - 400) // 160
        idx = np.arange(400)[None, :] + 160 * np.arange(nfr)[:, None]
        marcos = y[idx] * self.ventana
        esp = np.abs(np.fft.rfft(marcos, n=400, axis=1)) ** 2   # (nfr, 201)
        mel = esp @ self.mel                                    # (nfr, 80)
        log = np.log10(np.maximum(mel, 1e-10)).T                # (80, nfr)
        log = log[:, :-1]
        log = np.maximum(log, log.max() - 8.0)
        return ((log + 4.0) / 4.0).astype(np.float32)

    def prob_fin(self, audio):
        f = self.rasgos(audio)[None]
        return float(self.s.run(None, {"input_features": f})[0].reshape(-1)[0])
