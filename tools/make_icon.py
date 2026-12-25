#!/usr/bin/env python3
"""Genera packaging/CameraAI.icns a partir de packaging/logo.png (solo macOS: usa sips e iconutil).
Icono estilo macOS: cuadrado redondeado blanco con el logo centrado."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SRC, OUT = ROOT / "packaging" / "logo.png", ROOT / "packaging" / "CameraAI.icns"
S = 1024


def compose():
    logo = cv2.imread(str(SRC), cv2.IMREAD_UNCHANGED)
    if logo.ndim == 2:
        logo = cv2.cvtColor(logo, cv2.COLOR_GRAY2BGRA)
    if logo.shape[2] == 3:
        logo = cv2.cvtColor(logo, cv2.COLOR_BGR2BGRA)
    h, w = logo.shape[:2]
    box = int(S * 0.64)                                   # el logo ocupa ~64 % del lado
    k = box / max(h, w)
    logo = cv2.resize(logo, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((S, S, 4), np.uint8)
    m, r = 100, 185                                       # margen y radio de esquina (rejilla de iconos de macOS)
    mask = np.zeros((S * 4, S * 4), np.uint8)             # máscara con suavizado (supermuestreo x4)
    a, b = m * 4, (S - m) * 4
    cv2.rectangle(mask, (a + r * 4, a), (b - r * 4, b), 255, -1)
    cv2.rectangle(mask, (a, a + r * 4), (b, b - r * 4), 255, -1)
    for cx, cy in ((a + r * 4, a + r * 4), (b - r * 4, a + r * 4), (a + r * 4, b - r * 4), (b - r * 4, b - r * 4)):
        cv2.circle(mask, (cx, cy), r * 4, 255, -1)
    mask = cv2.resize(mask, (S, S), interpolation=cv2.INTER_AREA)
    canvas[..., :3] = 255
    canvas[..., 3] = mask
    lh, lw = logo.shape[:2]
    y0, x0 = (S - lh) // 2, (S - lw) // 2
    al = logo[..., 3:4].astype(np.float32) / 255
    roi = canvas[y0:y0 + lh, x0:x0 + lw, :3].astype(np.float32)
    canvas[y0:y0 + lh, x0:x0 + lw, :3] = (logo[..., :3] * al + roi * (1 - al)).astype(np.uint8)
    return canvas


def main():
    if sys.platform != "darwin":
        sys.exit("make_icon.py solo funciona en macOS (sips/iconutil).")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "base.png"
        cv2.imwrite(str(base), compose())
        iconset = Path(tmp) / "CameraAI.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = size * scale
                name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
                subprocess.run(["sips", "-z", str(px), str(px), str(base), "--out", str(iconset / name)],
                               check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(OUT)], check=True)
        shutil.copy(base, ROOT / "packaging" / "icon_preview.png")
    print("OK", OUT)


if __name__ == "__main__":
    main()
