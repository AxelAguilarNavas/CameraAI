# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: un solo directorio (--onedir, sin UPX: menos falsos positivos del antivirus) con dos ejecutables:
#   CameraAI.exe      sin consola (lanzador de bandeja)     CameraAI-cli.exe   con consola (doctor, create-user…)
# Dentro van Python, las dependencias, go2rtc, ffmpeg/ffprobe y los modelos: no hay que instalar nada en el equipo.
import os

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
OUT = os.path.join(ROOT, "packaging", "windows", "out")
ICON = os.path.join(OUT, "assets", "CameraAI.ico")


def need(path):
    if not os.path.exists(path):
        raise SystemExit(f"Falta {path}. Ejecute packaging/windows/build_windows.ps1 (descarga herramientas y modelos).")
    return path


datas = [
    (need(os.path.join(ROOT, "cameraai", "web")), os.path.join("cameraai", "web")),
    (need(os.path.join(ROOT, "models")), "models"),
    (need(os.path.join(ROOT, "tools", "go2rtc", "go2rtc.exe")), os.path.join("tools", "go2rtc")),
    (need(os.path.join(ROOT, "tools", "bin", "ffmpeg.exe")), os.path.join("tools", "bin")),
    (need(os.path.join(ROOT, "tools", "bin", "ffprobe.exe")), os.path.join("tools", "bin")),
    (os.path.join(ROOT, "packaging", "windows", "THIRD_PARTY.md"), "."),
]
lic = os.path.join(ROOT, "tools", "bin", "FFMPEG_LICENSE.txt")
if os.path.exists(lic):
    datas.append((lic, os.path.join("tools", "bin")))
datas += collect_data_files("tzdata")

binaries, hidden = [], []
for pkg in ("onnxruntime", "vosk"):                 # DLL nativas (DirectML, libvosk) y submódulos
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
hidden += collect_submodules("uvicorn") + collect_submodules("cameraai") + collect_submodules("pystray")
hidden += ["_cffi_backend", "PIL._tkinter_finder"]

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CameraAI", console=False, icon=ICON, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CameraAI-cli", console=True, icon=ICON, upx=False)
coll = COLLECT(gui, cli, a.binaries, a.datas, strip=False, upx=False, name="CameraAI")
