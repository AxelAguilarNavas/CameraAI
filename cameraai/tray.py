"""Lanzador de Windows (W-17): arranca el servidor, abre el navegador y deja un icono en la bandeja del sistema.

`CameraAI.exe` sin argumentos ejecuta esto. El servidor corre como un proceso hijo (`run --no-browser`); al elegir
«Salir» se detiene todo. Si el servidor ya estaba en marcha, solo abre el navegador. Sin `pystray`/Pillow (o sin
bandeja) sigue funcionando: queda en segundo plano hasta que se cierra el proceso.
Sin probar en Windows todavía: ver PLAN_WINDOWS.md.
"""
import os
import subprocess
import sys
import threading
import time

from .paths import data_dir, popen_flags, self_cmd

PORT = int(os.environ.get("CAMERAAI_PORT", "8080"))
URL = f"http://127.0.0.1:{PORT}/"


def _icon_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(24, 90, 157, 255))
    d.ellipse((20, 20, 44, 44), fill=(255, 255, 255, 255))
    d.ellipse((28, 28, 36, 36), fill=(24, 90, 157, 255))
    return img


def open_app():
    import webbrowser
    webbrowser.open(URL)


def open_logs():
    logs = data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(str(logs))          # noqa: S606 (carpeta propia)


def start_server():
    return subprocess.Popen(self_cmd("run", "--no-browser", "--port", str(PORT)), creationflags=popen_flags())


def main():
    from .instance import InstanceLock
    tray_lock = InstanceLock("tray")
    if not tray_lock.acquire(wait=1.0):             # ya hay un icono: solo abrir la app
        open_app()
        return
    server = start_server()
    from .__main__ import open_browser_when_ready
    threading.Thread(target=open_browser_when_ready, args=("127.0.0.1", PORT), daemon=True).start()

    def stop_all(*_):
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
        tray_lock.release()

    try:
        import pystray
        icon_img = _icon_image()
    except Exception:                                # sin bandeja: espera al servidor
        try:
            server.wait()
        finally:
            stop_all()
        return

    def watch(icon):                                 # si el servidor termina (p. ej. ya había otro), se cierra el icono
        while server.poll() is None:
            time.sleep(1)
        icon.stop()

    def on_quit(icon, _item):
        stop_all()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Abrir CameraAI", lambda *_: open_app(), default=True),
        pystray.MenuItem("Ver registros", lambda *_: open_logs()),
        pystray.MenuItem("Salir", on_quit),
    )
    icon = pystray.Icon("CameraAI", icon_img, "CameraAI", menu)
    threading.Thread(target=watch, args=(icon,), daemon=True).start()
    try:
        icon.run()
    finally:
        stop_all()
