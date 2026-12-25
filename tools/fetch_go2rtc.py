#!/usr/bin/env python3
"""Descarga el binario de go2rtc (release oficial de GitHub) para este sistema.

Uso:  python tools/fetch_go2rtc.py [--version v1.11.0]
Coloca el ejecutable en tools/go2rtc/. Descarga de https://github.com/AlexxIT/go2rtc/releases
"""
import argparse
import io
import platform
import stat
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

DEST = Path(__file__).resolve().parent / "go2rtc"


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
    data = urllib.request.urlopen(url, timeout=120).read()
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
