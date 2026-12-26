"""Punto de entrada del ejecutable de Windows (PyInstaller).

  CameraAI.exe            (sin consola)  -> icono de bandeja + servidor
  CameraAI-cli.exe <cmd>  (con consola)  -> run | doctor | create-user | discover | audit
Los procesos internos (`worker`, `audio-worker`) los lanza el propio servidor con este mismo ejecutable.
"""
import multiprocessing
import sys

multiprocessing.freeze_support()

from cameraai import paths  # noqa: E402  (también añade tools/bin al PATH)

paths.ensure_std_streams()          # sin consola, print() escribiría en None: se redirige a logs/cameraai.log

if len(sys.argv) == 1:
    sys.argv.append("tray")

from cameraai.__main__ import main  # noqa: E402

main()
