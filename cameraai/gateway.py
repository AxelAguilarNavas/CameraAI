"""Gateway de streaming: gestiona go2rtc (RTSP -> WebRTC / JPEG / re-emisión RTSP local).

- go2rtc escucha su API solo en 127.0.0.1; el navegador nunca habla con él directamente
  (todo pasa por el backend autenticado), salvo el flujo multimedia UDP de WebRTC.
- Las credenciales de las cámaras se pasan a go2rtc por su API, en memoria: no se
  escriben en ningún archivo de configuración.
- Re-emisión RTSP local en 127.0.0.1:RTSP_PORT: punto de enganche de la IA.
"""
import os
import subprocess
import time
from urllib.parse import quote

import httpx

from .paths import IS_WINDOWS, data_dir, go2rtc_binary, popen_flags

API_PORT = int(os.environ.get("CAMERAAI_GO2RTC_API_PORT", 1984))
RTSP_PORT = int(os.environ.get("CAMERAAI_GO2RTC_RTSP_PORT", 18554))
WEBRTC_PORT = int(os.environ.get("CAMERAAI_GO2RTC_WEBRTC_PORT", 8555))
API = f"http://127.0.0.1:{API_PORT}"

CONFIG = f"""api:
  listen: "127.0.0.1:{API_PORT}"
  origin: ""
rtsp:
  listen: "127.0.0.1:{RTSP_PORT}"
webrtc:
  listen: ":{WEBRTC_PORT}"
log:
  level: warn
"""

# Audio que los navegadores reproducen por WebRTC sin transcodificar.
WEBRTC_AUDIO = {"pcm_alaw", "pcm_mulaw", "opus"}


def stream_name(cam_id: int, quality: str) -> str:
    return f"cam{cam_id}_{'sub' if quality == 'sub' else 'main'}"


def local_rtsp_url(cam_id: int, quality: str = "sub") -> str:
    """URL de re-emisión local (sin credenciales) para el módulo de IA."""
    return f"rtsp://127.0.0.1:{RTSP_PORT}/{stream_name(cam_id, quality)}"


def go2rtc_source(rtsp_url: str, audio_codec: str, video_codec: str = "h264") -> str:
    """Fuente go2rtc. Audio AAC u otro no compatible con WebRTC -> Opus (ffmpeg)."""
    needs_audio = bool(audio_codec) and audio_codec not in WEBRTC_AUDIO
    needs_video = bool(video_codec) and video_codec not in ("h264", "")
    if not (needs_audio or needs_video):
        return rtsp_url
    parts = [f"ffmpeg:{rtsp_url}"]
    parts.append("#video=h264" if needs_video else "#video=copy")
    if needs_audio:
        parts.append("#audio=opus")
    elif audio_codec:
        parts.append("#audio=copy")
    return "".join(parts)


class Gateway:
    def __init__(self, external=False):
        self.external = external      # usar un go2rtc ya iniciado
        self.proc = None
        self.client = httpx.Client(timeout=10)

    def start(self):
        if self.external:
            return self.wait_ready()
        try:                                   # ya hay un go2rtc de CameraAI respondiendo (p. ej. quedó de un cierre brusco): se reutiliza
            if self.client.get(f"{API}/api", timeout=1).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        binary = go2rtc_binary()
        if not binary or not binary.exists():
            raise RuntimeError("No se encontró go2rtc. Ejecute tools/fetch_go2rtc.py o defina CAMERAAI_GO2RTC")
        cfg = data_dir() / "go2rtc.yaml"
        cfg.write_text(CONFIG, encoding="utf-8")
        log = open(data_dir() / "go2rtc.log", "ab")
        flags = popen_flags(subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0)
        self.proc = subprocess.Popen([str(binary), "-config", str(cfg)], stdout=log, stderr=log,
                                     cwd=str(data_dir()), creationflags=flags)
        return self.wait_ready()

    def wait_ready(self, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if self.client.get(f"{API}/api").status_code == 200:
                    return True
            except httpx.HTTPError:
                time.sleep(0.2)
        raise RuntimeError("go2rtc no respondió a tiempo")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    # --------------------------------------------------------------- streams
    def set_stream(self, name: str, src: str):
        r = self.client.put(f"{API}/api/streams", params={"name": name, "src": src})
        r.raise_for_status()

    def delete_stream(self, name: str):
        self.client.delete(f"{API}/api/streams", params={"src": name})

    def stream_info(self, name: str):
        r = self.client.get(f"{API}/api/streams", params={"src": name})
        return r.json() if r.status_code == 200 else {}

    def webrtc_offer(self, name: str, sdp: str) -> str:
        r = self.client.post(f"{API}/api/webrtc", params={"src": name},
                             json={"type": "offer", "sdp": sdp}, timeout=20)
        if r.status_code != 200:
            raise RuntimeError(f"go2rtc webrtc {r.status_code}")
        data = r.json()
        return data["sdp"]

    def frame_jpeg(self, name: str) -> bytes:
        r = self.client.get(f"{API}/api/frame.jpeg", params={"src": name}, timeout=20)
        if r.status_code != 200:
            raise RuntimeError(f"go2rtc frame {r.status_code}")
        return r.content
