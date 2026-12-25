"""Reconocimiento de empleados inscritos por cámara (T-070): junta detector, tracker, rostros, identidad y estancias.

Flujo por fotograma: personas (YOLOX, cajas normalizadas) -> tracks estables -> SOLO los tracks sin identidad o a
reverificar buscan un rostro (YuNet) dentro de su caja, se calcula el vector y se compara con la galería -> el
acumulador confirma el nombre tras varias observaciones -> el gestor de estancias registra la zona.
Quien no está inscrito nunca recibe nombre ni se guarda; nada se almacena como imagen ni como vector.
"""
import time

from . import faceid
from .gallery import Gallery, RecogConfig
from .identity import CONFIRMED, IdentityManager
from .stays import StayManager, zones_of_box
from .tracker import Tracker

REFRESH = 30.0                  # s entre lecturas de galería, política y umbrales
MAX_EMBED_PER_FRAME = 4         # tope de vectores por fotograma (cuida la CPU)
HEAD_FRACTION = 0.65            # el rostro debe caer en la parte alta de la caja de la persona
DEFAULT_MAX_GAP = 300.0


def load_policy(db) -> dict:
    """Política que entregó el servidor en la última sincronización (`max_gap_seconds`, `excluded_zones`)."""
    p = db.ingest_state_get("emp_policy", {}) or {}
    gap = p.get("max_gap_seconds")
    excl = {(z["camera_id"], z["zone_id"]) for z in p.get("excluded_zones", [])
            if isinstance(z, dict) and isinstance(z.get("camera_id"), int) and isinstance(z.get("zone_id"), int)}
    return {"max_gap": float(gap) if isinstance(gap, (int, float)) and not isinstance(gap, bool) and gap >= 10 else DEFAULT_MAX_GAP,
            "excluded": excl}


def load_config(db) -> RecogConfig:
    return RecogConfig.from_dict(db.ingest_state_get("recog_config", {}) or {})


class CameraRecognizer:
    def __init__(self, db, cam_id: int, embedder, clock=time.time):
        self.db, self.cam_id, self.embedder, self.clock = db, cam_id, embedder, clock
        self.cfg = load_config(db)
        self.gallery = Gallery(db.recog_gallery(faceid.MODEL, faceid.MODEL_VERSION))
        pol = load_policy(db)
        self.tracker = Tracker()
        self.ids = IdentityManager(self.cfg)
        self.stays = StayManager(db, cam_id, pol["max_gap"], pol["excluded"], now=clock())
        self._refreshed = clock()
        self.stats = {"frames": 0, "faces": 0, "embeds": 0}

    def refresh(self, t: float):
        if t - self._refreshed < REFRESH:
            return
        self._refreshed = t
        self.cfg = load_config(self.db)
        self.ids.cfg = self.cfg
        self.gallery.set(self.db.recog_gallery(faceid.MODEL, faceid.MODEL_VERSION))   # quien ya no está autorizado deja de reconocerse
        pol = load_policy(self.db)
        self.stays.configure(pol["max_gap"], pol["excluded"])
        for ext in {s["external_id"] for s in self.stays.open.values()} - set(self.gallery.ids):
            self.stays.lost(ext)                                                       # y su estancia abierta se cierra
        for st in self.ids.ids.values():
            if st.state == CONFIRMED and st.name not in self.gallery.ids:
                st.state, st.name = "anonimo", None

    @staticmethod
    def _face_track(face, frame_wh, tracks_boxes):
        """Índice del track cuyo cuerpo contiene el rostro (el de caja más pequeña si hay varios)."""
        x, y, w, h = face["box"]
        cx, cy = (x + w / 2) / frame_wh[0], (y + h / 2) / frame_wh[1]
        best, best_area = None, 9.0
        for i, b in tracks_boxes:
            if b[0] <= cx <= b[2] and b[1] <= cy <= b[1] + (b[3] - b[1]) * HEAD_FRACTION:
                area = (b[2] - b[0]) * (b[3] - b[1])
                if area < best_area:
                    best, best_area = i, area
        return best

    def process(self, frame, boxes_norm: list, zones: list, t: float = None) -> list:
        """boxes_norm: personas detectadas (cajas normalizadas). Devuelve por persona:
        [{"track", "external_id" | None, "state", "zones": [(id, nombre)]}] en el mismo orden."""
        t = t if t is not None else self.clock()
        self.refresh(t)
        self.stats["frames"] += 1
        tracks = self.tracker.update(boxes_norm, t)
        for tr in tracks:
            if tr.crossed and self.ids.state_of(tr.id) == CONFIRMED:       # cruce: a reconfirmar; la estancia se cierra
                dropped = self.ids.mark_crossed(tr.id, t)
                if dropped:
                    self.stays.lost(dropped)
        names = {}
        for tr in tracks:                                                  # un mismo nombre en dos personas a la vez = al menos una está mal
            n = self.ids.name_of(tr.id)
            if n:
                names.setdefault(n, []).append(tr)
        for n, trs in names.items():
            if len(trs) > 1:
                for tr in trs:
                    self.ids.mark_crossed(tr.id, t)
                self.stays.lost(n)
        need = [tr for tr in tracks if self.gallery.ids and self.ids.needs_check(tr.id, t)]
        if need and self.embedder is not None:
            self._identify(frame, need, t)
        gone = self.ids.forget({tid for tid in self.tracker.tracks})
        seen, out = [], []
        for tr in tracks:
            ext = self.ids.name_of(tr.id)
            zs = zones_of_box(tr.box, zones)
            if ext:
                seen.append((ext, zs))
            out.append({"track": tr.id, "external_id": ext, "state": self.ids.state_of(tr.id), "zones": zs})
        self.stays.update(t, seen)
        return out

    def _identify(self, frame, need: list, t: float):
        if callable(frame):                    # imagen de alta resolución bajo demanda (solo cuando hay que identificar)
            frame = frame()
            if frame is None:
                return
        h, w = frame.shape[:2]
        faces = self.embedder.detect(frame)
        self.stats["faces"] += len(faces)
        tb = [(i, tr.box) for i, tr in enumerate(need)]
        by_track = {}
        for f in faces:                                                    # de mayor a menor: el más grande gana el track
            i = self._face_track(f, (w, h), tb)
            if i is not None and i not in by_track:
                by_track[i] = f
        budget = MAX_EMBED_PER_FRAME
        for i, tr in enumerate(need):
            self.ids.mark_try(tr.id, t)
            f = by_track.get(i)
            if f is None or budget <= 0:
                continue                                                   # sin rostro: no cuenta ni a favor ni en contra
            if f["score"] < self.cfg.min_face_score or f["box"][2] < self.cfg.min_face_px:
                continue                                                   # rostro demasiado pequeño o dudoso: no es evidencia
            budget -= 1
            self.stats["embeds"] += 1
            ext, sim, _ = self.gallery.match(self.embedder.embed(frame, f), self.cfg)
            dropped = self.ids.observe(tr.id, t, ext, sim)
            if dropped:
                self.stays.lost(dropped)

    def present(self, results: list) -> list:
        return [{"external_id": r["external_id"], "zone_name": r["zones"][0][1] if r["zones"] else ""}
                for r in results if r["external_id"]]
