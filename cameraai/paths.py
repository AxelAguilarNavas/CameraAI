"""Rutas portables (Linux, Windows, macOS). Sin rutas fijas por sistema."""
import os
import shutil
import sys
from pathlib import Path

IS_WINDOWS = sys.platform.startswith("win")
IS_FROZEN = bool(getattr(sys, "frozen", False))          # ejecutable de PyInstaller (instalador de Windows)
# Congelado: los modelos, tools/ y la web van junto al ejecutable (carpeta _internal), con las mismas rutas relativas.
PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", "")) if IS_FROZEN else Path(__file__).resolve().parent.parent
CREATE_NO_WINDOW = 0x08000000                              # sin ventana de consola al lanzar ffmpeg/go2rtc desde la app


def popen_flags(extra: int = 0) -> int:
    """`creationflags` para subprocess: en Windows oculta la consola (la app no tiene ninguna); en el resto es 0."""
    return (CREATE_NO_WINDOW | extra) if IS_WINDOWS else 0


def self_cmd(*args: str) -> list:
    """Comando para volver a lanzar CameraAI con un subcomando (`worker`, `audio-worker`, `run`…).
    Congelado no existe `python -m`: el propio ejecutable atiende los subcomandos."""
    return [sys.executable, *args] if IS_FROZEN else [sys.executable, "-m", "cameraai", *args]


def tool_dirs() -> list:
    """Carpetas con ffmpeg/ffprobe incluidos (instalador) o descargados por tools/fetch_ffmpeg.py."""
    return [d for d in (PROJECT_ROOT / "tools" / "bin",) if d.is_dir()]


def _prepend_tool_dirs():
    """Pone esas carpetas al inicio del PATH del proceso: así las encuentran este programa, go2rtc y los workers
    sin exigir ffmpeg instalado en el sistema."""
    dirs = [str(d) for d in tool_dirs()]
    cur = os.environ.get("PATH", "")
    new = [d for d in dirs if d not in cur.split(os.pathsep)]
    if new:
        os.environ["PATH"] = os.pathsep.join(new + ([cur] if cur else []))


_prepend_tool_dirs()


def data_dir() -> Path:
    env = os.environ.get("CAMERAAI_DATA")
    if env:
        p = Path(env)
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "CameraAI"
    elif IS_WINDOWS:
        p = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "CameraAI"
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "cameraai"
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def go2rtc_binary():
    env = os.environ.get("CAMERAAI_GO2RTC")
    if env:
        return Path(env)
    exe = "go2rtc.exe" if IS_WINDOWS else "go2rtc"
    local = PROJECT_ROOT / "tools" / "go2rtc" / exe
    if local.exists():
        return local
    found = shutil.which("go2rtc")
    return Path(found) if found else None


def model_path(name: str) -> Path:
    return PROJECT_ROOT / "models" / f"{name}.onnx"


def web_dir() -> Path:
    return Path(__file__).resolve().parent / "web"


def ensure_std_streams():
    """Sin consola (CameraAI.exe de Windows) `sys.stdout`/`sys.stderr` son None y cualquier `print` falla:
    se redirigen al registro `<datos>/logs/cameraai.log`."""
    if sys.stdout is not None and sys.stderr is not None:
        return None
    logs = data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = open(logs / "cameraai.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log
    return log
