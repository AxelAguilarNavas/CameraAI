"""Proceso de IA independiente del visor: cuenta personas en los streams secundarios.

Lee la re-emisión RTSP LOCAL de go2rtc (sin credenciales de cámara y sin abrir
conexiones extra a la cámara). Publica solo contadores y cajas (coordenadas
normalizadas) en la base de datos: no guarda video ni imágenes. Si la cámara tiene activada la
estimación de edad/género (opt-in), publica además etiquetas transitorias y conteos agregados.

Uso:  python -m cameraai.ai.worker [--model nano|s] [--fps 5]
      python -m cameraai.ai.worker --image foto.jpg      (prueba sobre una imagen)
"""
import argparse
import os
import threading
import time
from collections import deque

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
import cv2  # noqa: E402

from ..db import Database  # noqa: E402
from ..gateway import local_rtsp_url  # noqa: E402
from . import demographics, zones as zonelib  # noqa: E402
from .detector import PersonDetector  # noqa: E402

HISTORY_EVERY = 10.0      # segundos entre puntos del historial
HEAT_FLUSH = 10.0         # segundos entre volcados del mapa de calor a la base de datos
REFRESH = 5.0             # segundos entre lecturas de la lista de cámaras con IA


def normalize(boxes, w, h):
    return [[round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4), round(s, 3)]
            for x1, y1, x2, y2, s in boxes]


class CameraLoop(threading.Thread):
    def __init__(self, db, detector, cam_id, fps):
        super().__init__(daemon=True)
        self.db, self.det, self.cam_id, self.period = db, detector, cam_id, 1.0 / fps
        self.stop_flag = threading.Event()
        self.zones, self._zones_at = [], 0.0
        self.heat = zonelib.HeatAccumulator()
        self.recorder = zonelib.ZoneRecorder()
        self.need_demo = False                 # alguna zona pide sexo/edad
        self._heat_at = time.time()
        self._prev_t = 0.0
        self.demo = False                      # estimación de edad/género (opt-in por cámara)
        self.estimator = None

    def _estimator(self):
        if self.estimator is None and demographics.available():
            self.estimator = demographics.DemographicsEstimator()
        return self.estimator

    def _zone_stats(self, norm, attrs, t):
        """Por cada zona de conteo: desglose en vivo y registro de historial cada `interval` segundos."""
        mem = zonelib.members(norm, self.zones)
        detail = {}
        for z in self.zones:
            if z["kind"] != "count":
                continue
            za = [(attrs[i] if attrs else None) for i in mem[z["id"]]]
            if z["gender"] or z["age"]:
                detail[str(z["id"])] = zonelib.detail_of(z, za)
            if z["store"]:
                self.recorder.sample(z, za, t)
                if self.recorder.due(z, t):
                    rec = self.recorder.flush(z, t)
                    if rec:
                        self.db.zone_history_add(self.cam_id, z["id"], z["name"], z["interval"], rec)
        return detail

    def run(self):
        url = local_rtsp_url(self.cam_id, "sub")
        last_hist, stamps = 0.0, deque(maxlen=25)
        cap = None
        while not self.stop_flag.is_set():
            if cap is None or not cap.isOpened():
                cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
                if not cap.isOpened():
                    self.stop_flag.wait(3)
                    continue
            t = time.time()
            ok, frame = cap.read()
            if not ok:
                cap.release()
                cap = None
                self.stop_flag.wait(1)
                continue
            if t - getattr(self, "_last", 0) < self.period:
                continue                       # descarta fotogramas para respetar los fps objetivo
            self._last = t
            boxes = self.det.detect(frame)
            h, w = frame.shape[:2]
            if t - self._zones_at > REFRESH:          # recarga las zonas sin reiniciar el worker
                self.zones, self._zones_at = self.db.zones_get(self.cam_id), t
                self.need_demo = any(z["kind"] == "count" and (z["gender"] or z["age"]) for z in self.zones)
                self.recorder.retain({z["id"] for z in self.zones if z["kind"] == "count" and z["store"]})
            norm = normalize(boxes, w, h)
            kept, zone_counts, excluded = zonelib.apply_zones(norm, self.zones)
            keep = set(kept)
            out = [[round(float(v), 4) for v in b[:4]] for i, b in enumerate(norm) if i not in keep]   # fuera de zona: solo para dibujarlas atenuadas
            boxes, norm = [boxes[i] for i in kept], [norm[i] for i in kept]
            self.heat.add(norm, t - self._prev_t if self._prev_t else 0.0)
            self._prev_t = t
            if t - self._heat_at >= HEAT_FLUSH:
                self.db.heat_add(self.cam_id, self.heat.take())
                self._heat_at = t
            stamps.append(time.time())
            fps = (len(stamps) - 1) / (stamps[-1] - stamps[0]) if len(stamps) > 1 else 0.0
            hist = t - last_hist >= HISTORY_EVERY
            if hist:
                last_hist = t
            attrs, summary = None, None
            want = bool(boxes) and (self.demo or self.need_demo)
            est = self._estimator() if want else None
            if want:                                  # una sola estimación por fotograma, compartida
                attrs = est.estimate(frame, boxes) if est else [None] * len(boxes)
            if self.demo:
                summary = demographics.summarize(attrs or [])
            detail = self._zone_stats(norm, attrs, t)
            self.db.ai_write(self.cam_id, len(boxes), norm, round(fps, 2),
                             self.det.model_name, history=hist, demo=attrs if self.demo else None, demo_summary=summary,
                             zone_counts={"zones": {str(k): v for k, v in zone_counts.items()}, "excluded": excluded, "out": out[:30],
                                          "detail": detail})
        for z in self.zones:                          # al detenerse se guarda el tramo parcial
            rec = self.recorder.flush(z, time.time())
            if rec:
                self.db.zone_history_add(self.cam_id, z["id"], z["name"], z["interval"], rec)
        self.db.heat_add(self.cam_id, self.heat.take())
        if cap:
            cap.release()


def run_image(path, model):
    det = PersonDetector(model)
    frame = cv2.imread(path)
    t = time.time()
    boxes = det.detect(frame)
    ms = (time.time() - t) * 1000
    print(f"{path}: {len(boxes)} personas, {ms:.0f} ms, proveedores={det.providers}")
    for b in boxes:
        print("  caja", [round(v) for v in b[:4]], "conf", round(b[4], 2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="nano", choices=["nano", "s"])
    ap.add_argument("--fps", type=float, default=5.0)
    ap.add_argument("--image")
    a = ap.parse_args()
    if a.image:
        return run_image(a.image, a.model)
    from ..instance import guard_worker
    _lock = guard_worker("worker-ai", "IA de conteo")       # una sola IA por carpeta de datos (evita historial duplicado)
    db = Database()
    det = PersonDetector(a.model)
    print(f"IA lista: modelo {det.model_name}, proveedores {det.providers}", flush=True)
    loops = {}
    try:
        while True:
            cams = {c["id"]: c for c in db.list_cameras() if c["ai_enabled"]}
            wanted = set(cams)
            for cid, lp in loops.items():
                lp.demo = bool(cams.get(cid, {}).get("ai_demo"))
            for cid in wanted - set(loops):
                loops[cid] = CameraLoop(db, det, cid, a.fps)
                loops[cid].demo = bool(cams[cid].get("ai_demo"))
                loops[cid].start()
            for cid in set(loops) - wanted:
                loops.pop(cid).stop_flag.set()
            time.sleep(REFRESH)
    except KeyboardInterrupt:
        for lp in loops.values():
            lp.stop_flag.set()


if __name__ == "__main__":
    main()
