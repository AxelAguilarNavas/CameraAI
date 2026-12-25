#!/usr/bin/env python3
"""Escenas simuladas con identidades que se mueven y se cruzan (T-075): para probar el reconocimiento sin hardware.

Cada «persona» es una tarjeta (el retrato recortado a 240x360) que se pasea por un fondo gris; la caja de la tarjeta
es la verdad del terreno que se entrega junto con el fotograma (así las pruebas no dependen de que YOLOX detecte tarjetas).
Escenas reproducibles (sin azar):
  walk   la primera persona cruza la imagen de izquierda a derecha.
  cross  la 1.ª va de izquierda a derecha y la 2.ª de derecha a izquierda: se solapan en el centro (intercambio posible).
  still  todas quietas, separadas.
Uso como módulo:  for t, frame, people in scene(cards, "cross"): ...
Uso como video:   python tools/fake_scene.py --out escena.mp4 --scene cross a.jpg b.jpg
                  (luego:  python tools/fake_camera.py --video escena.mp4)
"""
import argparse
from pathlib import Path

import cv2
import numpy as np

CARD_W, CARD_H = 240, 360


def card(img, w=CARD_W, h=CARD_H):
    """Recorta el retrato a la proporción de la tarjeta conservando la parte alta (donde está el rostro)."""
    ih, iw = img.shape[:2]
    s = max(w / iw, h / ih)
    r = cv2.resize(img, (max(w, int(iw * s)), max(h, int(ih * s))), interpolation=cv2.INTER_CUBIC)
    x0 = (r.shape[1] - w) // 2
    return r[:h, x0:x0 + w].copy()


def _path(kind, i, n, W, H, u):
    """Posición (x, y) de la esquina superior izquierda de la tarjeta i en el instante normalizado u (0..1)."""
    y = (H - CARD_H) // 2
    if kind == "still":
        return (W - n * CARD_W) // (n + 1) * (i + 1) + i * CARD_W, y
    if kind == "walk":
        return int(u * (W - CARD_W)) if i == 0 else -10 * CARD_W, y
    # cross: la 1.ª de izquierda a derecha, la 2.ª al revés, con ligera diferencia de altura (se solapan sin ser idénticas)
    x = int(u * (W - CARD_W))
    return (x, y) if i % 2 == 0 else (W - CARD_W - x, y + 40)


def scene(cards: dict, kind="cross", w=1280, h=720, fps=5, seconds=12):
    """Genera (t, fotograma, [{"name", "box": [x1,y1,x2,y2] en píxeles, "box_norm": [...]}]) a `fps` durante `seconds`."""
    names = list(cards)
    n = len(names)
    for k in range(int(fps * seconds)):
        u = k / max(1, int(fps * seconds) - 1)
        frame = np.full((h, w, 3), 90, np.uint8)
        people = []
        for i, name in enumerate(names):
            x, y = _path(kind, i, n, w, h, u)
            if x + CARD_W <= 0 or x >= w:
                continue
            x1, x2 = max(x, 0), min(x + CARD_W, w)
            frame[y:y + CARD_H, x1:x2] = cards[name][:, x1 - x:x2 - x]
            box = [x1, y, x2, y + CARD_H]
            people.append({"name": name, "box": box, "box_norm": [box[0] / w, box[1] / h, box[2] / w, box[3] / h]})
        yield k / fps, frame, people


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scene", choices=["walk", "cross", "still"], default="cross")
    ap.add_argument("--fps", type=int, default=5)
    ap.add_argument("--seconds", type=int, default=12)
    ap.add_argument("images", nargs="+", help="retratos (uno por persona)")
    a = ap.parse_args()
    cards = {Path(p).stem: card(cv2.imread(p)) for p in a.images}
    vw = cv2.VideoWriter(a.out, cv2.VideoWriter_fourcc(*"mp4v"), a.fps, (1280, 720))
    for _, frame, _ in scene(cards, a.scene, fps=a.fps, seconds=a.seconds):
        vw.write(frame)
    vw.release()
    print(f"Escena «{a.scene}» guardada en {a.out}")


if __name__ == "__main__":
    main()
