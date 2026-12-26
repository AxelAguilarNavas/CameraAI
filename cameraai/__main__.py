"""Lanzador multiplataforma (T-034).

  python -m cameraai run [--host 127.0.0.1] [--port 8080] [--no-ai] [--model nano|s] [--reload]
  python -m cameraai doctor
  python -m cameraai create-user USUARIO          (pide la contraseña sin mostrarla)
  python -m cameraai discover                      (descubrimiento por consola)
  python -m cameraai audit inventario.csv salida.csv
  python -m cameraai worker [--model nano|s] ...   (uso interno: IA de conteo)
  python -m cameraai audio-worker ...              (uso interno: detección de palabras)
  python -m cameraai tray                          (Windows: icono de bandeja; es lo que abre el instalador)

En el ejecutable de Windows (sin Python) los mismos subcomandos se pasan al .exe: `CameraAI-cli.exe doctor`.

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

from .paths import popen_flags, self_cmd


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
    elif proc.poll() is None:                     # Windows: termina el árbol completo
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=popen_flags())
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        proc.kill()


def open_browser_when_ready(host, port, timeout=60.0, opener=None, sleep=time.sleep):
    """Abre el portal en el navegador cuando el servidor ya responde. Devuelve True si lo abrió.
    Se desactiva con --no-browser o con CAMERAAI_NO_BROWSER=1 (lo usan el lanzador y las pruebas)."""
    import socket
    import webbrowser
    opener = opener or webbrowser.open
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::', '') else host}:{port}/"
    probe = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection((probe, port), timeout=1):
                break
        except OSError:
            sleep(0.5)
    else:
        return False
    try:
        return bool(opener(url))
    except Exception:
        return False


def start_browser_thread(a):
    if getattr(a, "no_browser", False) or os.environ.get("CAMERAAI_NO_BROWSER") == "1":
        return
    import threading
    threading.Thread(target=open_browser_when_ready, args=(a.host, a.port), daemon=True).start()


def claim_server(a):
    """Instancia única: devuelve el bloqueo del servidor, o None si ya hay otro en marcha (o el puerto está ocupado)
    y se informó al usuario. Un hijo del supervisor --reload no lo toma otra vez: ya lo tiene su padre."""
    from . import instance
    if instance.held_by_parent():
        return instance.InstanceLock("server")          # sin tomar: solo como marcador; el padre lo posee
    lock = instance.InstanceLock("server")
    if not lock.acquire(wait=3.0, host=a.host, port=a.port):
        info = lock.holder()
        port = info.get("port", a.port)
        host = info.get("host", a.host)
        url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::', '') else host}:{port}/"
        print(f"CameraAI ya está en ejecución (pid {info.get('pid', '?')}) en {url}\n"
              "No se inicia otra instancia. Para reiniciarla: ./reiniciar.sh", flush=True)
        if not (getattr(a, "no_browser", False) or os.environ.get("CAMERAAI_NO_BROWSER") == "1"):
            import webbrowser
            try:
                webbrowser.open(url)                    # el usuario solo quería abrir la aplicación
            except Exception:
                pass
        return None
    import socket
    probe = "127.0.0.1" if a.host in ("0.0.0.0", "::", "") else a.host
    try:
        with socket.create_connection((probe, a.port), timeout=1):
            busy = True
    except OSError:
        busy = False
    if busy:
        lock.release()
        print(f"El puerto {a.port} está ocupado por otro programa. Use --port con otro número.", flush=True)
        sys.exit(1)
    return lock


def cmd_run_reload(a, poll=1.0):
    """Supervisor de desarrollo: ejecuta `run` en un subproceso y lo reinicia al cambiar el código."""
    lock = claim_server(a)
    if lock is None:
        return
    root = Path(__file__).resolve().parent
    args = self_cmd("run", "--host", a.host, "--port", str(a.port), "--model", a.model)
    if a.no_ai:
        args.append("--no-ai")
    args.append("--no-browser")                # el navegador se abre una sola vez, desde este supervisor
    start_browser_thread(a)
    print("Modo --reload: se reiniciará al cambiar un .py de cameraai/ (Ctrl+C para salir).", flush=True)
    child = None
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # kill = Ctrl+C
    try:
        while True:
            seen = snapshot_py(root)
            child = subprocess.Popen(args, start_new_session=(os.name == "posix"), creationflags=popen_flags(),
                                     env={**os.environ, "CAMERAAI_INSTANCE_PARENT": str(os.getpid())})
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

    lock = claim_server(a)
    if lock is None:
        return
    start_browser_thread(a)
    ai_proc = None
    if not a.no_ai:
        from .paths import model_path
        name = "yolox_nano" if a.model == "nano" else "yolox_s"
        if model_path(name).exists():
            ai_proc = subprocess.Popen(self_cmd("worker", "--model", a.model), creationflags=popen_flags())
        else:
            print(f"Aviso: falta models/{name}.onnx; la IA no se iniciará.")
    kw_proc = None
    if not a.no_ai:
        from .ai import keywords
        if keywords.available():
            kw_proc = subprocess.Popen(self_cmd("audio-worker"), creationflags=popen_flags())
    try:
        uvicorn.run(create_app(), host=a.host, port=a.port, log_level="warning")
    finally:
        for proc in (ai_proc, kw_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        lock.release()


def run_worker(name, rest):
    """Procesos internos: el servidor los lanza con este mismo programa (`cameraai worker --model nano`)."""
    from . import winproc
    winproc.kill_children_on_exit()
    sys.argv = [f"cameraai-{name}", *rest]
    if name == "worker":
        from .ai.worker import main as worker_main
    else:
        from .ai.audio_worker import main as worker_main
    worker_main()


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("worker", "audio-worker"):
        return run_worker(sys.argv[1], sys.argv[2:])      # sin argparse: pasa tal cual sus opciones (--model, --image…)
    ap = argparse.ArgumentParser(prog="cameraai", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8080)
    r.add_argument("--no-ai", action="store_true")
    r.add_argument("--no-browser", action="store_true", help="no abrir el navegador al iniciar")
    r.add_argument("--reload", action="store_true", help="solo desarrollo: reinicia al cambiar el código")
    r.add_argument("--model", default="nano", choices=["nano", "s"])
    sub.add_parser("doctor")
    sub.add_parser("tray")
    cu = sub.add_parser("create-user")
    cu.add_argument("username")
    cu.add_argument("--role", default="admin")
    d = sub.add_parser("discover")
    d.add_argument("--no-scan", action="store_true")
    au = sub.add_parser("audit")
    au.add_argument("csv_in")
    au.add_argument("csv_out")
    a = ap.parse_args()

    from . import winproc
    winproc.kill_children_on_exit()                # Windows: al cerrar no quedan go2rtc/ffmpeg/workers huérfanos

    if a.cmd == "run":
        cmd_run(a)
    elif a.cmd == "tray":
        from .tray import main as tray_main
        tray_main()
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
