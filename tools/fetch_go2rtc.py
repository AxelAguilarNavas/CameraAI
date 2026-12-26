#!/usr/bin/env python3
"""Descarga el binario de go2rtc (release oficial de GitHub) para este sistema.

Uso:  python tools/fetch_go2rtc.py [--version v1.11.0]
Coloca el ejecutable en tools/go2rtc/. Descarga de https://github.com/AlexxIT/go2rtc/releases
"""
import argparse
import hashlib
import io
import platform
import stat
import sys
import tarfile
from _download import fetch
import zipfile
from pathlib import Path

DEST = Path(__file__).resolve().parent / "go2rtc"


# SHA-256 publicados por GitHub para v1.11.0 (2026-12-26). Con otra versión no se verifica y se avisa.
SHA = {
    "go2rtc_win64.zip": "581e7d4974df534c6412bde40b60feca5ac26f38a0491b5be879e8b680626668",
    "go2rtc_win_arm64.zip": "99a4565001e43a0630d2fe57e97051618a6887340a794bc76a4335b3eb1999df",
    "go2rtc_darwin_arm64.tar.gz": "9f05e7997efe15305b4287894925d0c422a3b98b685f741be711f265d509dbaf",
    "go2rtc_darwin_amd64.tar.gz": "b9103d0c3e1f95c08a6284dc37814acc7145460665f1876f6cf898f2b6ec9e89",
}


def asset_name():
    system, machine = platform.system().lower(), platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if not arch:
        sys.exit(f"Arquitectura no soportada por este script: {machine}")
    if system == "darwin":
        return f"go2rtc_darwin_{arch}.tar.gz", "go2rtc"
    if system == "linux":
        return f"go2rtc_linux_{arch}.tar.gz", "go2rtc"
    if system == "windows":
        return ("go2rtc_win64.zip" if arch == "amd64" else "go2rtc_win_arm64.zip"), "go2rtc.exe"
    sys.exit(f"Sistema no soportado: {system}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v1.11.0")
    a = ap.parse_args()
    name, exe = asset_name()
    url = f"https://github.com/AlexxIT/go2rtc/releases/download/{a.version}/{name}"
    print("Descargando", url)
    data = fetch(url, 120)
    want = SHA.get(name) if a.version == "v1.11.0" else None
    if want and hashlib.sha256(data).hexdigest() != want:
        sys.exit(f"SHA-256 de {name} no coincide con el verificado; no se instala.")
    if not want:
        print("Aviso: sin SHA-256 fijado para esta versión/sistema; no se pudo verificar.")
    DEST.mkdir(parents=True, exist_ok=True)
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            member = next(n for n in z.namelist() if n.endswith(".exe"))
            (DEST / exe).write_bytes(z.read(member))
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            member = next(m for m in t.getmembers() if m.isfile())
            (DEST / exe).write_bytes(t.extractfile(member).read())
    (DEST / exe).chmod((DEST / exe).stat().st_mode | stat.S_IEXEC)
    print("Listo:", DEST / exe)


if __name__ == "__main__":
    main()
