"""Lanzador multiplataforma (T-034).

  python -m cameraai run [--host 127.0.0.1] [--port 8080] [--no-ai] [--model nano|s] [--reload]
  python -m cameraai doctor
  python -m cameraai create-user USUARIO          (pide la contraseña sin mostrarla)
  python -m cameraai discover                      (descubrimiento por consola)
  python -m cameraai audit inventario.csv salida.csv

Por defecto escucha solo en 127.0.0.1. Usar --host 0.0.0.0 abre la app a la red local
y es una decisión explícita (la app exige login, pero no usa HTTPS).

--reload (solo desarrollo): reinicia el servidor y la IA cuando cambia un .py de cameraai/.
Los archivos de cameraai/web/ no lo necesitan: basta recargar el navegador.
"""
import argparse
import getpass
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def snapshot_py(root: Path):
    """Huella de los .py del paquete (ruta -> fecha de modificación y tamaño)."""
    snap = {}
    for f in root.rglob("*.py"):
        try:
            st = f.stat()
        except OSError:
            continue
        snap[str(f)] = (st.st_mtime_ns, st.st_size)
    return snap


def stop_tree(proc, grace=10.0):
    """Detiene el proceso hijo y todo su grupo (servidor, IA y go2rtc) y espera a que terminen."""
    if proc.poll() is None:
        try:
            proc.terminate()                  # cierre ordenado: el servidor apaga go2rtc y la IA
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            pass
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)   # restos del grupo (p. ej. el worker de IA)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        proc.kill()


def cmd_run_reload(a, poll=1.0):
    """Supervisor de desarrollo: ejecuta `run` en un subproceso y lo reinicia al cambiar el código."""
    root = Path(__file__).resolve().parent
    args = [sys.executable, "-m", "cameraai", "run", "--host", a.host, "--port", str(a.port), "--model", a.model]
    if a.no_ai:
        args.append("--no-ai")
    print("Modo --reload: se reiniciará al cambiar un .py de cameraai/ (Ctrl+C para salir).", flush=True)
    child = None
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # kill = Ctrl+C
    try:
        while True:
            seen = snapshot_py(root)
            child = subprocess.Popen(args, start_new_session=(os.name == "posix"))
            changed = False
            while not changed:
                time.sleep(poll)
                now = snapshot_py(root)
                if now != seen:
                    time.sleep(0.5)               # agrupa guardados seguidos
                    changed = True
                elif child.poll() is not None:
                    print(f"El servidor terminó (código {child.returncode}). Esperando un cambio de código…", flush=True)
                    while snapshot_py(root) == seen:
                        time.sleep(poll)
                    changed = True
            print("Cambio detectado: reiniciando…", flush=True)
            stop_tree(child)
    except KeyboardInterrupt:
        pass
    finally:
        if child is not None:
            stop_tree(child)


def cmd_run(a):
    if a.reload:
        return cmd_run_reload(a)
    import uvicorn

    from .server import create_app

    ai_proc = None
    if not a.no_ai:
        from .paths import model_path
        name = "yolox_nano" if a.model == "nano" else "yolox_s"
        if model_path(name).exists():
            ai_proc = subprocess.Popen([sys.executable, "-m", "cameraai.ai.worker", "--model", a.model])
        else:
            print(f"Aviso: falta models/{name}.onnx; la IA no se iniciará.")
    kw_proc = None
    if not a.no_ai:
        from .ai import keywords
        if keywords.available():
            kw_proc = subprocess.Popen([sys.executable, "-m", "cameraai.ai.audio_worker"])
    try:
        uvicorn.run(create_app(), host=a.host, port=a.port, log_level="warning")
    finally:
        for proc in (ai_proc, kw_proc):
            if proc and proc.poll() is None:
                proc.terminate()


def main():
    ap = argparse.ArgumentParser(prog="cameraai", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8080)
    r.add_argument("--no-ai", action="store_true")
    r.add_argument("--reload", action="store_true", help="solo desarrollo: reinicia al cambiar el código")
    r.add_argument("--model", default="nano", choices=["nano", "s"])
    sub.add_parser("doctor")
    cu = sub.add_parser("create-user")
    cu.add_argument("username")
    cu.add_argument("--role", default="admin")
    d = sub.add_parser("discover")
    d.add_argument("--no-scan", action="store_true")
    au = sub.add_parser("audit")
    au.add_argument("csv_in")
    au.add_argument("csv_out")
    a = ap.parse_args()

    if a.cmd == "run":
        cmd_run(a)
    elif a.cmd == "doctor":
        from . import doctor
        doctor.main()
    elif a.cmd == "create-user":
        from .db import Database
        pw = getpass.getpass("Contraseña (mín. 10 caracteres): ")
        if pw != getpass.getpass("Repita la contraseña: "):
            sys.exit("Las contraseñas no coinciden")
        Database().create_user(a.username, pw, a.role)
        print("Usuario creado.")
    elif a.cmd == "discover":
        from .discovery import discover
        print(json.dumps(discover(scan=not a.no_scan), indent=2, ensure_ascii=False))
    elif a.cmd == "audit":
        from .audit import main as audit_main
        audit_main(["audit", a.csv_in, a.csv_out])


if __name__ == "__main__":
    main()
