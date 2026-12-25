"""Vectores faciales de empleados inscritos (T-050). Solo para el alta de empleados con consentimiento.

Modelos (OpenCV, sin dependencias nuevas):
  - YuNet (MIT, OpenCV Zoo): detecta el rostro y sus 5 puntos de referencia.
  - SFace (Apache-2.0, OpenCV Zoo): alinea el rostro con esos puntos y entrega un vector de 128 números.

Privacidad por diseño: la imagen se procesa en memoria y se descarta; de aquí solo salen vectores
normalizados. Un vector solo es comparable con otros del MISMO modelo y versión (MODEL / MODEL_VERSION),
que viajan junto al vector al servidor.
"""
import threading

import cv2
import numpy as np

from ..paths import model_path

FACE_MODEL = "face_yunet_2023mar"
RECOG_MODEL = "face_sface_2021dec"
MODEL = "sface"                    # nombre que se informa al servidor
MODEL_VERSION = "2021dec"
DIMS = 128
DETECT_SCORE = 0.6                 # YuNet: por debajo no se considera rostro
MAX_SIDE = 1280                    # fotogramas más grandes se reducen antes de detectar
MATCH_COSINE = 0.363               # umbral de referencia de SFace (OpenCV Zoo) para «misma persona»


def available() -> bool:
    return model_path(FACE_MODEL).exists() and model_path(RECOG_MODEL).exists()


def normalize(vec) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n else v


def cosine(a, b) -> float:
    return float(np.dot(normalize(a), normalize(b)))


class FaceEmbedder:
    def __init__(self):
        self.det = cv2.FaceDetectorYN.create(str(model_path(FACE_MODEL)), "", (320, 320), DETECT_SCORE, 0.3, 50)
        self.rec = cv2.FaceRecognizerSF.create(str(model_path(RECOG_MODEL)), "")
        self.lock = threading.Lock()              # los dos objetos de OpenCV no son seguros entre hilos

    @staticmethod
    def shrink(frame):
        h, w = frame.shape[:2]
        s = MAX_SIDE / max(h, w)
        return cv2.resize(frame, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else frame

    def detect(self, frame) -> list:
        """Rostros del fotograma, de mayor a menor: [{"box": (x,y,w,h), "score", "lm": 5 puntos, "raw"}]."""
        h, w = frame.shape[:2]
        with self.lock:
            self.det.setInputSize((w, h))
            _, faces = self.det.detect(frame)
        if faces is None:
            return []
        out = [{"box": tuple(float(v) for v in f[:4]), "score": float(f[14]),
                "lm": np.asarray(f[4:14], dtype=np.float32).reshape(5, 2), "raw": f} for f in faces]
        return sorted(out, key=lambda f: -f["box"][2] * f["box"][3])

    def embed(self, frame, face) -> np.ndarray:
        with self.lock:
            aligned = self.rec.alignCrop(frame, face["raw"])
            return normalize(self.rec.feature(aligned))
