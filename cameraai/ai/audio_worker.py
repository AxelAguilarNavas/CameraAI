"""Proceso de detección de palabras en el audio en vivo (POC, opt-in por cámara).

Lee el audio de la re-emisión RTSP LOCAL de go2rtc con ffmpeg (sin credenciales de cámara), lo
convierte a PCM 16 kHz en memoria y lo pasa al reconocedor. NO graba audio y NO guarda texto:
solo escribe en la base el evento (hora, palabra de la lista, categoría) y el estado del canal.
Ver cameraai/ai/keywords.py para las reglas de privacidad.

Uso:  python -m cameraai.ai.audio_worker
      python -m cameraai.ai.audio_worker --wav prueba.wav --words robo,ayuda   (prueba sobre un archivo)
"""
import argparse
import json
import subprocess
import threading
import time

from ..db import Database
from ..gateway import local_rtsp_url
from ..paths import popen_flags
from . import keywords as kw

REFRESH = 5.0
CHUNK = 8000            # bytes = 0,25 s de audio s16le mono 16 kHz
STATUS_EVERY = 5.0
NO_AUDIO_AFTER = 8.0    # segundos sin datos -> "sin audio"


def ffmpeg_cmd(url):
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url,
            "-vn", "-ac", "1", "-ar", str(kw.SAMPLE_RATE), "-f", "s16le", "-"]


class CameraAudio(threading.Thread):
    def __init__(self, db, cam_id):
        super().__init__(daemon=True)
        self.db, self.cam_id = db, cam_id
        self.stop_flag = threading.Event()
        self.cfg_sig = None
        self.proc = None

    def _spotter(self, cam):
        cfg = cam["kw_config"]
        self.cfg_sig = json.dumps(cfg, sort_keys=True)
        return kw.Spotter(kw.targets(bool(cfg.get("profanity")), cfg.get("words", [])))

    def _status(self, state):
        self.db.kw_status_set(self.cam_id, state)

    def run(self):
        backoff = 2.0
        while not self.stop_flag.is_set():
            cam = self.db.get_camera(self.cam_id)
            if not cam or not cam["kw_enabled"]:
                return
            try:
                self._session(cam)
                backoff = 2.0
            except Exception:
                self._status("error")
            self.stop_flag.wait(backoff)
            backoff = min(backoff * 2, 30.0)

    def _session(self, cam):
        spot = self._spotter(cam)
        self.proc = subprocess.Popen(ffmpeg_cmd(local_rtsp_url(self.cam_id, "sub")),
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                     creationflags=popen_flags())
        last_data, last_status, last_cfg = time.time(), 0.0, time.time()
        try:
            while not self.stop_flag.is_set():
                buf = self.proc.stdout.read(CHUNK)
                now = time.time()
                if not buf:
                    self._status("sin_audio")
                    return                                   # ffmpeg terminó (sin pista de audio o sin conexión)
                last_data = now
                for word, cat, conf in spot.feed(buf):
                    self.db.kw_event_add(self.cam_id, word, cat, conf)
                if now - last_status >= STATUS_EVERY:
                    last_status = now
                    self._status("escuchando")
                if now - last_cfg >= REFRESH:                # recarga la configuración sin reiniciar
                    last_cfg = now
                    cur = self.db.get_camera(self.cam_id)
                    if not cur or not cur["kw_enabled"]:
                        return
                    if json.dumps(cur["kw_config"], sort_keys=True) != self.cfg_sig:
                        spot = self._spotter(cur)
        finally:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
            self.proc = None

    def stop(self):
        self.stop_flag.set()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


def run_wav(path, words, profanity):
    import wave
    w = wave.open(path, "rb")
    assert w.getframerate() == kw.SAMPLE_RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, "WAV: 16 kHz, mono, 16 bit"
    spot = kw.Spotter(kw.targets(profanity, kw.clean_words(words)))
    found = []
    while True:
        data = w.readframes(CHUNK // 2)
        if not data:
            break
        found += spot.feed(data)
    found += spot.flush()
    print(f"{path}: {len(found)} coincidencias")
    for shown, cat, conf in found:
        print(f"  {shown} ({cat}) conf {conf}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav")
    ap.add_argument("--words", default="")
    ap.add_argument("--profanity", action="store_true")
    a = ap.parse_args()
    if not kw.available():
        raise SystemExit("Faltan vosk o el modelo de español: python tools/fetch_models.py voz")
    if a.wav:
        return run_wav(a.wav, [x for x in a.words.split(",") if x.strip()], a.profanity)
    from ..instance import guard_worker
    _lock = guard_worker("worker-voz", "Detección de palabras")
    db = Database()
    kw.Spotter.load_model()
    print("Detección de palabras lista (modelo vosk-es)", flush=True)
    loops = {}
    try:
        while True:
            wanted = {c["id"] for c in db.list_cameras() if c["kw_enabled"]}
            for cid in list(loops):
                if cid not in wanted or not loops[cid].is_alive():
                    loops.pop(cid).stop()
            for cid in wanted - set(loops):
                loops[cid] = CameraAudio(db, cid)
                loops[cid].start()
            time.sleep(REFRESH)
    except KeyboardInterrupt:
        for lp in loops.values():
            lp.stop()


if __name__ == "__main__":
    main()
