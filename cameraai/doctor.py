"""Diagnóstico del equipo (T-033): sistema, aceleración de IA, herramientas y red."""
import os
import platform
import shutil
import socket
import sys

from . import gateway
from .discovery import WS_ADDR, local_networks
from .paths import IS_FROZEN, data_dir, go2rtc_binary, model_path
from .probe import tcp_open


def _port_free(port):
    return not tcp_open("127.0.0.1", port, 0.3)


def _multicast_ok():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.sendto(b"", WS_ADDR)
        s.close()
        return True
    except OSError:
        return False


def run():
    try:
        import onnxruntime
        providers = onnxruntime.get_available_providers()
    except Exception:
        providers = []
    accel = [p for p in providers if p not in ("CPUExecutionProvider", "AzureExecutionProvider")]
    ncpu = os.cpu_count() or 1
    binary = go2rtc_binary()
    checks = {
        "sistema": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": sys.version.split()[0],
        "cpu_nucleos": ncpu,
        "aceleracion_ia": accel or ["solo CPU"],
        "proveedores_onnx": providers,
        "empaquetado": "instalador (sin Python del sistema)" if IS_FROZEN else "desde el código",
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "go2rtc": str(binary) if binary and binary.exists() else None,
        "modelos": {n: model_path(n).exists() for n in ("yolox_nano", "yolox_s", "face_yunet_2023mar", "age_gender_retail_0013")},
        "voz": __import__("cameraai.ai.keywords", fromlist=["available"]).available(),
        "redes": [str(n) for _, n in local_networks()],
        "multicast_ws_discovery": _multicast_ok(),
        "puertos_libres": {p: _port_free(p) for p in (8080, gateway.API_PORT, gateway.RTSP_PORT, gateway.WEBRTC_PORT)},
        "directorio_datos": str(data_dir()),
    }
    # Orientativo. Medición real: tools/benchmark.py (ver PLAN_VISOR_WEB.md §7).
    if accel and ncpu >= 8:
        est = "orientativo: varias cámaras con IA (modelo nano: decenas; modelo s: unas 8). Mida con tools/benchmark.py"
    elif accel:
        est = "orientativo: ~2-4 cámaras con IA. Mida con tools/benchmark.py"
    else:
        est = "orientativo: sin aceleración, solo el modelo nano y pocas cámaras. Mida con tools/benchmark.py"
    problems = []
    if not checks["ffprobe"]:
        problems.append("Falta ffprobe/ffmpeg (necesario para probar video y transcodificar audio)")
    if not checks["go2rtc"]:
        problems.append("Falta go2rtc (tools/fetch_go2rtc.py)")
    if not any(checks["modelos"][n] for n in ("yolox_nano", "yolox_s")):
        problems.append("Faltan modelos de IA en models/")
    if not checks["redes"]:
        problems.append("No hay una red local privada activa")
    if not checks["multicast_ws_discovery"]:
        problems.append("Multicast bloqueado: el descubrimiento usará solo escaneo de puertos")
    return {"checks": checks, "capacidad_estimada": est, "problemas": problems}


def main():
    import json
    print(json.dumps(run(), indent=2, ensure_ascii=False))
