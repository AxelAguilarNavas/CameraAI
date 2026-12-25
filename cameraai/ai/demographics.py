"""Estimación APROXIMADA de género y rango de edad (opcional, apagada por defecto).

Modelos (ONNX Runtime, sin dependencias nuevas):
  - YuNet (MIT, OpenCV Zoo): detecta rostros en el fotograma.
  - age-gender-recognition-retail-0013 (Apache-2.0, Intel Open Model Zoo), convertido a ONNX
    con tools/ir_to_onnx_age_gender.py: edad y género de cada recorte de rostro de 62x62.

Privacidad por diseño: NO identifica personas, NO genera ni guarda vectores/plantillas de rostro,
NO guarda imágenes. Todo ocurre en memoria por fotograma; solo salen etiquetas ("Hombre", "21-40")
y, en la base de datos, conteos agregados por rango. El uso en un cliente exige base legal, aviso y
consentimiento según el país (ver CLAUDE.md y T-005).

Limitaciones del modelo (ficha de Intel): entrenado con adultos de 18 a 75 años (no válido para
niños); error medio de edad ~7 años y ~96 % de acierto en género sobre sus propios datos. Con
rostros pequeños (stream secundario) es peor: por eso se descartan rostros menores de MIN_FACE_PX.
"""
import threading

import cv2
import numpy as np
import onnxruntime as ort

from ..paths import model_path
from .detector import pick_providers

FACE_MODEL = "face_yunet_2023mar"
AGE_GENDER_MODEL = "age_gender_retail_0013"
MIN_FACE_PX = 24            # rostros más pequeños no se estiman (no son fiables)
FACE_SCORE = 0.7
GENDER_MIN_CONF = 0.65      # por debajo se informa "indeterminado"
BUCKETS = ("0-20", "21-40", "41-60", "61-80", "81-100")
# El modelo se entrenó con adultos (~18-75 años): 0-20 y 81-100 son poco fiables (se informan igualmente).


def available() -> bool:
    return model_path(FACE_MODEL).exists() and model_path(AGE_GENDER_MODEL).exists()


def age_bucket(age: float) -> str:
    """Rango fijo de 20 años; la edad se redondea al año (20,4 → 0-20; 20,6 → 21-40)."""
    a = round(age)
    for i, top in enumerate((20, 40, 60, 80)):
        if a <= top:
            return BUCKETS[i]
    return BUCKETS[4]


def _inside(face, person):
    """El centro del rostro cae dentro de la caja de la persona y en su mitad superior."""
    cx, cy = face[0] + face[2] / 2, face[1] + face[3] / 2
    x1, y1, x2, y2 = person[:4]
    return x1 <= cx <= x2 and y1 <= cy <= y1 + (y2 - y1) * 0.6


class DemographicsEstimator:
    def __init__(self):
        self.det = cv2.FaceDetectorYN.create(str(model_path(FACE_MODEL)), "", (320, 320), FACE_SCORE, 0.3, 200)
        self.sess = ort.InferenceSession(str(model_path(AGE_GENDER_MODEL)),
                                         providers=pick_providers(ort.get_available_providers()))
        self.lock = threading.Lock()              # FaceDetectorYN no es seguro entre hilos

    def estimate(self, frame, persons):
        """persons: cajas [x1,y1,x2,y2,...] en píxeles. Devuelve una lista paralela:
        {"g": "F"|"M"|"?", "gc": confianza, "a": "21-40", "ae": edad estimada} o None si no hay rostro fiable."""
        h, w = frame.shape[:2]
        with self.lock:
            self.det.setInputSize((w, h))
            _, faces = self.det.detect(frame)
        out = [None] * len(persons)
        if faces is None:
            return out
        taken = set()
        for f in sorted(faces, key=lambda r: -r[14]):
            x, y, fw, fh = (int(v) for v in f[:4])
            if fw < MIN_FACE_PX or fh < MIN_FACE_PX:
                continue
            idx = next((i for i, p in enumerate(persons) if i not in taken and _inside(f[:4], p)), None)
            if idx is None:
                continue
            x, y = max(0, x), max(0, y)
            crop = frame[y:y + fh, x:x + fw]
            if crop.size == 0:
                continue
            blob = cv2.resize(crop, (62, 62)).transpose(2, 0, 1)[None].astype(np.float32)   # BGR 0-255
            age, prob = self.sess.run(None, {"data": blob})
            female, male = (float(v) for v in prob.ravel()[:2])
            conf = max(female, male)
            gender = ("F" if female > male else "M") if conf >= GENDER_MIN_CONF else "?"
            years = float(age.ravel()[0]) * 100
            out[idx] = {"g": gender, "gc": round(conf, 2), "a": age_bucket(years), "ae": round(years)}
            taken.add(idx)
        return out


def summarize(attrs):
    """Conteos agregados: {"F": {"21-40": n}, "M": {...}, "?": n, "sin_rostro": n}. Sin datos por persona."""
    res = {"F": {}, "M": {}, "?": 0, "sin_rostro": 0}
    for a in attrs:
        if a is None:
            res["sin_rostro"] += 1
        elif a["g"] == "?":
            res["?"] += 1
        else:
            res[a["g"]][a["a"]] = res[a["g"]].get(a["a"], 0) + 1
    return res
