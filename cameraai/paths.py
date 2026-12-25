"""Rutas portables (Linux, Windows, macOS). Sin rutas fijas por sistema."""
import os
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
IS_WINDOWS = sys.platform.startswith("win")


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
