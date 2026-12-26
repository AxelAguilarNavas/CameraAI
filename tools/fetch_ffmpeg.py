#!/usr/bin/env python3
"""Descarga ffmpeg y ffprobe estáticos (macOS Apple Silicon y Windows x64) a tools/bin/ con verificación SHA-256.

Fuentes (URL y hash fijados):
  - macOS arm64: https://ffmpeg.martin-riedl.de (versión 9.1).
  - Windows x64: https://github.com/BtbN/FFmpeg-Builds (hoy FFmpeg-Builds/FFmpeg-Builds), build `autobuild-2026-11-30-12-45`,
    ffmpeg n8.1.3-1018-g945159fc5b, variante **GPL** estática. Se eligió GPL y no LGPL porque go2rtc necesita `libx264`
    para transcodificar las webcams a H.264; las builds LGPL no lo traen. El SHA-256 es el `digest` que publica GitHub
    para ese archivo (2026-12-26).
Licencia: builds GPL. Al redistribuir (instalador de Windows) hay que dar aviso y acceso al código fuente de ffmpeg:
ver docs/WINDOWS.md y packaging/windows/THIRD_PARTY.md. CameraAI lo ejecuta como programa aparte, no lo enlaza.
Uso:  python tools/fetch_ffmpeg.py
Solo se usa si el sistema no tiene ffmpeg/ffprobe (lo decide instalar.command).
"""
import hashlib
import io
import platform
import stat
import sys
import zipfile
from pathlib import Path

from _download import fetch

WIN_ZIP = ("https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/"
           "ffmpeg-n8.1.3-1018-g945159fc5b-win64-gpl-8.1.zip")
WIN_SHA = "69f58130894c67902d03a475cc3faec8ed621118f803b32a954d430035762264"
BASE = "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1"
SHA = {
    "ffmpeg": "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1",
    "ffprobe": "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd",
}
DEST = Path(__file__).resolve().parent / "bin"


def main_windows():
    if platform.machine().lower() not in ("amd64", "x86_64"):
        sys.exit("En Windows solo se cubre x64. Instale ffmpeg a mano.")
    print("Descargando", WIN_ZIP, "(~200 MB)", flush=True)
    data = fetch(WIN_ZIP, 900)
    got = hashlib.sha256(data).hexdigest()
    if got != WIN_SHA:
        sys.exit(f"SHA-256 del zip de ffmpeg no coincide (esperado {WIN_SHA[:12]}…, obtenido {got[:12]}…). No se instala.")
    DEST.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            member = next((n for n in z.namelist() if n.endswith("/bin/" + name)), None)
            if not member:
                sys.exit(f"El zip no contiene {name}.")
            (DEST / name).write_bytes(z.read(member))      # solo estos miembros, con nombre fijo
            print("Listo:", DEST / name)
        lic = next((n for n in z.namelist() if n.upper().endswith("/LICENSE.TXT")), None)
        if lic:
            (DEST / "FFMPEG_LICENSE.txt").write_bytes(z.read(lic))


def main():
    if platform.system() == "Windows":
        return main_windows()
    if platform.system() != "Darwin" or platform.machine().lower() != "arm64":
        sys.exit("Este descargador cubre macOS Apple Silicon y Windows x64. Instale ffmpeg con su gestor de paquetes.")
    DEST.mkdir(parents=True, exist_ok=True)
    for name, want in SHA.items():
        url = f"{BASE}/{name}.zip"
        print("Descargando", url, flush=True)
        data = fetch(url)  # con User-Agent propio: el sitio rechaza el de urllib
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            sys.exit(f"SHA-256 de {name} no coincide (esperado {want[:12]}…, obtenido {got[:12]}…). No se instala.")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if name not in z.namelist():
                sys.exit(f"El zip de {name} no contiene el ejecutable esperado.")
            out = DEST / name
            out.write_bytes(z.read(name))  # solo ese miembro, con nombre fijo (sin rutas del zip)
        out.chmod(out.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
        print("Listo:", out)


if __name__ == "__main__":
    main()
