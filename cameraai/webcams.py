"""Enumeración de webcams USB/integradas por sistema operativo (T-062) y fuente go2rtc (T-063).

- macOS: `ffmpeg -f avfoundation -list_devices true -i ""`  (índice numérico).
- Windows: `ffmpeg -f dshow -list_devices true -i dummy`    (nombre del dispositivo).
- Linux: `/sys/class/video4linux` y `/dev/video*`            (ruta del dispositivo).

Los analizadores (`parse_*`) son funciones puras que se prueban con salidas reales o de muestra.
Una webcam se guarda con `kind="webcam"` y un identificador de dispositivo: sin IP ni credenciales.
"""
import glob
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from .paths import popen_flags

WEBCAM_IP = "webcam"            # valor de la columna `ip` (no es una dirección de red)
_FF_LINE = re.compile(r"^\[[^\]]+\]\s+")


def system() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    return "linux"


def parse_avfoundation(text: str) -> list:
    """Salida de ffmpeg (stderr) -> [{"index": 0, "name": "..."}] solo de video; omite capturas de pantalla."""
    out, in_video = [], False
    for raw in text.splitlines():
        line = _FF_LINE.sub("", raw.strip())
        low = line.lower()
        if "avfoundation video devices" in low:
            in_video = True
            continue
        if "avfoundation audio devices" in low:
            in_video = False
            continue
        m = re.match(r"^\[(\d+)\]\s+(.+)$", line)
        if in_video and m and not m.group(2).lower().startswith("capture screen"):
            out.append({"index": int(m.group(1)), "name": m.group(2).strip()})
    return out


def parse_dshow(text: str) -> list:
    """Salida de ffmpeg dshow -> [{"index": n, "name": "..."}] solo dispositivos de video (formato antiguo y nuevo)."""
    out, section = [], None
    for raw in text.splitlines():
        line = _FF_LINE.sub("", raw.strip())
        if "DirectShow video devices" in line:
            section = "video"
            continue
        if "DirectShow audio devices" in line:
            section = "audio"
            continue
        if line.startswith("Alternative name"):
            continue
        m = re.match(r'^"(.+?)"(?:\s+\((video|audio|none)(?:,[^)]*)?\))?\s*$', line)
        if not m:
            continue
        kind = m.group(2) or section
        if kind == "video":
            out.append({"index": len(out), "name": m.group(1)})
    return out


def parse_v4l2(entries: list) -> list:
    """`entries`: [(ruta, nombre, index_sysfs)] -> solo el primer nodo de captura de cada cámara."""
    out = []
    for path, name, idx in entries:
        if str(idx).strip() not in ("", "0"):          # los demás nodos son de metadatos
            continue
        out.append({"index": len(out), "name": name.strip() or path, "path": path})
    return out


def _run_ffmpeg(args: list) -> str:
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", *args], capture_output=True, text=True, timeout=15,
                           creationflags=popen_flags())
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (r.stderr or "") + (r.stdout or "")


def _linux_entries() -> list:
    res = []
    for path in sorted(glob.glob("/dev/video*"), key=lambda p: int(re.sub(r"\D", "", p) or 0)):
        node = Path("/sys/class/video4linux") / Path(path).name
        try:
            name = (node / "name").read_text().strip()
        except OSError:
            name = ""
        try:
            idx = (node / "index").read_text().strip()
        except OSError:
            idx = "0"
        res.append((path, name, idx))
    return res


def list_webcams(runner=None, linux_entries=None, platform=None) -> list:
    """Webcams visibles ahora: [{"index", "name", "device"}]. `device` es el identificador que se guarda."""
    plat = platform or system()
    if plat == "macos":
        devs = parse_avfoundation((runner or _run_ffmpeg)(["-f", "avfoundation", "-list_devices", "true", "-i", ""]))
    elif plat == "windows":
        devs = parse_dshow((runner or _run_ffmpeg)(["-list_devices", "true", "-f", "dshow", "-i", "dummy"]))
    else:
        devs = parse_v4l2(linux_entries if linux_entries is not None else _linux_entries())
    for d in devs:
        d["device"] = device_id(plat, d)
    return devs


def device_id(plat: str, d: dict) -> str:
    """Identificador estable guardado en la cámara: nombre en macOS/Windows (el índice puede cambiar), ruta en Linux."""
    return d.get("path") if plat == "linux" else d["name"]


def resolve(device: str, devices: list, platform=None) -> dict:
    """Busca el dispositivo guardado entre los visibles (por identificador). None si ya no está conectado."""
    plat = platform or system()
    for d in devices:
        if device_id(plat, d) == device:
            return d
    return None


def go2rtc_source(plat: str, dev: dict, width: int = 1280, height: int = 720, fps: int = 30) -> str:
    """Fuente go2rtc de la webcam: `ffmpeg:device?video=...#video=h264`. La sintaxis por sistema sigue la
    documentación de go2rtc (módulo ffmpeg/device); queda por validar en Windows y Linux reales."""
    video = dev["path"] if plat == "linux" else (str(dev["index"]) if plat == "macos" else dev["name"])
    q = f"video={quote(str(video), safe='/')}&video_size={width}x{height}&framerate={fps}"
    return f"ffmpeg:device?{q}#video=h264"


def exclusive_note(plat: str = None) -> str:
    plat = plat or system()
    if plat == "macos":
        return "En macOS la webcam la puede usar varias apps a la vez, pero CameraAI necesita el permiso de cámara."
    extra = ""
    if plat == "windows":
        extra = (" Si no aparece ninguna webcam, revise Configuración → Privacidad y seguridad → Cámara: "
                 "active «Acceso a la cámara» y «Permitir que las aplicaciones de escritorio accedan a la cámara».")
    return ("En Windows y Linux una webcam suele admitir un solo lector: si otra aplicación la usa, no se verá aquí. "
            "Si la webcam ya es cámara del sistema, el alta de empleados usa un fotograma de ese flujo." + extra)
