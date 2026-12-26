#!/usr/bin/env python3
"""Genera los iconos de Windows a partir de packaging/logo.png (sin Pillow: solo OpenCV y NumPy).

Uso:  python tools/make_ico.py [carpeta_salida]        (por defecto packaging/windows/out/assets)
Crea  CameraAI.ico  (16–256 px, PNG incrustado) y los logos del MSIX:
      Square44x44Logo.png, Square150x150Logo.png, StoreLogo.png.
"""
import struct
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_icon import compose  # noqa: E402  (mismo icono que en macOS)

ROOT = Path(__file__).resolve().parent.parent
SIZES = (16, 24, 32, 48, 64, 128, 256)
MSIX = {"Square44x44Logo.png": 44, "Square150x150Logo.png": 150, "StoreLogo.png": 50}


def png(img, px):
    out = cv2.resize(img, (px, px), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", out)
    assert ok
    return buf.tobytes()


def write_ico(path, img):
    frames = [(px, png(img, px)) for px in SIZES]
    head = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries, data = b"", b""
    for px, blob in frames:
        entries += struct.pack("<BBBBHHII", px % 256, px % 256, 0, 0, 1, 32, len(blob), offset + len(data))
        data += blob
    path.write_bytes(head + entries + data)


def main(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    img = compose()
    write_ico(out / "CameraAI.ico", img)
    for name, px in MSIX.items():
        (out / name).write_bytes(png(img, px))
    print("OK", out, sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ROOT / "packaging" / "windows" / "out" / "assets")
