"""Galería de empleados en memoria y comparación por coseno (T-067).

Solo contiene vectores de empleados inscritos y autorizados (vienen de la base cifrada). Nunca imágenes.
"""
from dataclasses import dataclass, asdict

import numpy as np

from . import faceid


@dataclass
class RecogConfig:
    """Umbrales configurables (se calibran con tools/calibrate_faces.py, T-074)."""
    similarity: float = faceid.MATCH_COSINE    # coseno mínimo para considerar «misma persona»
    margin: float = 0.05                       # ventaja mínima sobre el segundo candidato (otra persona)
    min_obs: int = 3                           # observaciones buenas para confirmar un nombre
    reverify_s: float = 10.0                   # cada cuántos segundos se vuelve a comprobar un track ya identificado
    contradict_n: int = 3                      # contradicciones seguidas para descartar un nombre
    check_every_s: float = 0.7                 # separación mínima entre intentos sobre el mismo track
    min_face_px: int = 40                      # rostros más pequeños (ancho) no se usan: dan vectores malos
    min_face_score: float = 0.7                # confianza mínima del detector de rostros

    LIMITS = {"similarity": (0.1, 0.9), "margin": (0.0, 0.5), "min_obs": (1, 20), "reverify_s": (2, 600),
              "contradict_n": (1, 20), "check_every_s": (0.2, 10), "min_face_px": (16, 400), "min_face_score": (0.5, 0.99)}

    @classmethod
    def from_dict(cls, d: dict) -> "RecogConfig":
        base = cls()
        for k, (lo, hi) in cls.LIMITS.items():
            v = (d or {}).get(k)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                continue
            setattr(base, k, type(getattr(base, k))(v))
        return base

    def to_dict(self) -> dict:
        return asdict(self)


class Gallery:
    def __init__(self, people: dict = None):
        """people: {external_id: [vector, ...]}"""
        self.ids, self._mat, self._owner = [], np.zeros((0, 0), np.float32), []
        self.set(people or {})

    def set(self, people: dict):
        ids, rows, owner = [], [], []
        for ext, vecs in people.items():
            vs = [faceid.normalize(v) for v in vecs]
            if not vs:
                continue
            ids.append(ext)
            for v in vs:
                rows.append(v)
                owner.append(len(ids) - 1)
        self.ids = ids
        self._mat = np.vstack(rows).astype(np.float32) if rows else np.zeros((0, 0), np.float32)
        self._owner = np.asarray(owner, dtype=int)

    def __len__(self):
        return len(self.ids)

    def match(self, vec, cfg: RecogConfig):
        """Devuelve (external_id | None, similitud_del_mejor, similitud_del_segundo_de_otra_persona).
        None si el mejor no supera el umbral o no saca `margin` de ventaja sobre otra persona (desconocido)."""
        if not len(self.ids):
            return None, 0.0, 0.0
        sims = self._mat @ faceid.normalize(vec)
        per = np.full(len(self.ids), -1.0, np.float32)
        np.maximum.at(per, self._owner, sims)
        order = np.argsort(-per)
        best = float(per[order[0]])
        second = float(per[order[1]]) if len(order) > 1 else -1.0
        if best < cfg.similarity or (len(order) > 1 and best - second < cfg.margin):
            return None, best, second
        return self.ids[int(order[0])], best, second
