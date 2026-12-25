#!/usr/bin/env python3
"""Descarga ffmpeg y ffprobe estáticos (macOS Apple Silicon) a tools/bin/ con verificación SHA-256.

Fuente: https://ffmpeg.martin-riedl.de (build de la versión 9.1, URL y hash fijados).
Licencia: builds GPL; uso interno. Si se redistribuyen, cumplir la GPL (aviso + acceso al código).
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

BASE = "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1"
SHA = {
    "ffmpeg": "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1",
    "ffprobe": "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd",
}
DEST = Path(__file__).resolve().parent / "bin"


def main():
    if platform.system() != "Darwin" or platform.machine().lower() != "arm64":
        sys.exit("Este descargador solo cubre macOS Apple Silicon. Instale ffmpeg con su gestor de paquetes.")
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
