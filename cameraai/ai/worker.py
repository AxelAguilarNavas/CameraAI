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
import urllib.parse
import urllib.request
import threading
import time
from collections import deque

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
import cv2  # noqa: E402

from ..db import Database  # noqa: E402
from ..gateway import local_rtsp_url  # noqa: E402
from . import demographics, zones as zonelib  # noqa: E402
from .detector import MODELS, PersonDetector  # noqa: E402

HISTORY_EVERY = 10.0      # segundos entre puntos del historial
HEAT_FLUSH = 10.0         # segundos entre volcados del mapa de calor a la base de datos
REFRESH = 5.0             # segundos entre lecturas de la lista de cámaras con IA


def normalize(boxes, w, h):
    return [[round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4), round(s, 3)]
            for x1, y1, x2, y2, s in boxes]


class CameraLoop(threading.Thread):
    def __init__(self, db, detector, cam_id, fps, embedder=None):
        super().__init__(daemon=True)
        self.embedder = embedder
        self.recog = False                     # reconocimiento de empleados (opt-in por cámara)
        self.recognizer = None
        self._names, self._names_at = {}, 0.0
        self._hires = True
        self._hires_frame, self._hires_want, self._hires_thread = (None, 0.0), 0.0, None
        self._present_at = 0.0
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

    def _recognize(self, frame, norm_all, t):
        """Identifica a empleados inscritos entre las personas detectadas y registra sus estancias. Todo en memoria:
        del fotograma no se guarda nada; solo quedan estancias (persona, zona, tiempos)."""
        if self.recognizer is None:
            from .recognition import CameraRecognizer
            self.recognizer = CameraRecognizer(self.db, self.cam_id, self.embedder)
        results = self.recognizer.process(self._face_frame if self._hires else frame, [b[:4] for b in norm_all], self.zones, t)
        if t - self._present_at >= 2.0:
            self.db.recog_present_set(self.cam_id, self.recognizer.present(results))
            self._present_at = t
        return results

    def _face_frame(self):
        """Imagen de alta resolución para leer rostros, sin bloquear el conteo: un hilo aparte pide un cuadro suelto del
        flujo principal (go2rtc) como mucho cada 1,5 s y esta función devuelve el último si es reciente (< 3 s).
        Se detecta personas en el flujo secundario (ligero y estable) porque decodificar el principal de forma continua
        (H.265 a 2K) se corrompe y frena la IA."""
        self._hires_want = time.time()
        if self._hires_thread is None or not self._hires_thread.is_alive():
            self._hires_thread = threading.Thread(target=self._hires_loop, daemon=True, name=f"hires{self.cam_id}")
            self._hires_thread.start()
        fr, at = self._hires_frame
        return fr if fr is not None and time.time() - at < 3.0 else None

    def _hires_loop(self):
        import numpy as np
        from ..gateway import API, stream_name
        url = f"{API}/api/frame.jpeg?" + urllib.parse.urlencode({"src": stream_name(self.cam_id, "main")})
        while not self.stop_flag.is_set() and time.time() - self._hires_want < 20:      # se detiene sola si ya nadie lo pide
            t0 = time.time()
            try:
                with urllib.request.urlopen(url, timeout=8) as r:
                    img = cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    self._hires_frame = (img, time.time())
            except Exception:
                pass
            self.stop_flag.wait(max(0.3, 1.5 - (time.time() - t0)))

    def _names_of(self, results, t):
        """Nombre visible de cada persona identificada (mismo orden que las cajas); solo en memoria, para dibujar el recuadro."""
        ids = {r["external_id"] for r in results if r["external_id"]}
        if ids and (t - self._names_at > 30 or not ids <= set(self._names)):
            self._names, self._names_at = self.db.employee_names(ids), t
        return [self._names.get(r["external_id"]) if r["external_id"] else None for r in results]

    def run(self):
        quality = "sub"
        url = local_rtsp_url(self.cam_id, quality)
        last_hist, stamps = 0.0, deque(maxlen=25)
        cap = None
        while not self.stop_flag.is_set():
            want_q = "sub"            # la detección siempre en el flujo secundario; los rostros se leen de un cuadro del principal
            if want_q != quality:
                quality, url = want_q, local_rtsp_url(self.cam_id, want_q)
                if cap:
                    cap.release()
                cap = None
            if not self.recog and self.recognizer is not None:     # se apagó: se descarta el estado y se limpian los presentes
                self.recognizer = None
                self.db.recog_present_set(self.cam_id, [])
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
            names_all = []
            if self.recog and self.embedder is not None:
                try:
                    names_all = self._names_of(self._recognize(frame, norm, t), t)
                except Exception as e:                # el reconocimiento nunca debe tumbar el conteo
                    if t - getattr(self, "_err_at", 0) > 60:
                        self._err_at = t
                        print(f"[cam{self.cam_id}] reconocimiento: {type(e).__name__}: {e}", flush=True)
            kept, zone_counts, excluded = zonelib.apply_zones(norm, self.zones)
            keep = set(kept)
            out = [[round(float(v), 4) for v in b[:4]] for i, b in enumerate(norm) if i not in keep]   # fuera de zona: solo para dibujarlas atenuadas
            names = [(names_all[i] if i < len(names_all) else None) for i in kept]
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
                                          "detail": detail, "names": names if any(names) else []})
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
    dets = {}

    def get_det(name):                       # un detector por modelo, creado al pedirse por primera vez
        name = name if name in MODELS else a.model
        if name not in dets:
            try:
                dets[name] = PersonDetector(name)
            except FileNotFoundError as e:
                print(f"[IA] {e}; se usa {a.model}", flush=True)
                name = a.model
                dets.setdefault(name, PersonDetector(name))
            print(f"IA lista: modelo {dets[name].model_name}, proveedores {dets[name].providers}", flush=True)
        return dets[name]

    get_det(a.model)
    loops = {}
    embedder = None
    try:
        while True:
            cams = {c["id"]: c for c in db.list_cameras() if c["ai_enabled"]}
            wanted = set(cams)
            if embedder is None and any(c["ai_recog"] for c in cams.values()):
                from . import faceid
                if faceid.available():
                    embedder = faceid.FaceEmbedder()
                else:
                    print("Reconocimiento: faltan los modelos de rostros (python tools/fetch_models.py rostros)", flush=True)
            for cid, lp in loops.items():
                lp.demo = bool(cams.get(cid, {}).get("ai_demo"))
                if cid in cams:
                    lp.det = get_det(cams[cid].get("ai_model") or a.model)
                lp.recog, lp.embedder = bool(cams.get(cid, {}).get("ai_recog")), embedder
            for cid in wanted - set(loops):
                loops[cid] = CameraLoop(db, get_det(cams[cid].get("ai_model") or a.model), cid, a.fps, embedder)
                loops[cid].demo = bool(cams[cid].get("ai_demo"))
                loops[cid].recog = bool(cams[cid].get("ai_recog"))
                loops[cid].start()
            for cid in set(loops) - wanted:
                loops.pop(cid).stop_flag.set()
            time.sleep(REFRESH)
    except KeyboardInterrupt:
        for lp in loops.values():
            lp.stop_flag.set()


if __name__ == "__main__":
    main()
