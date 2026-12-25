#!/usr/bin/env python3
"""Mide cuántas inferencias por segundo sostiene este equipo (T-026).

Uso:  python tools/benchmark.py [--seconds 8]
Para cada modelo y proveedor mide 1 hilo y 6 hilos (equivalente a 6 cámaras). Con N
inferencias/s totales y un objetivo de 5 fps por cámara: cámaras ≈ N / 5.
Solo mide la IA; no incluye la decodificación de video ni el gateway.
"""
import argparse
import sys
import threading
import time
from pathlib import Path

import cv2
import onnxruntime as ort

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cameraai.ai.detector import MODELS, PersonDetector  # noqa: E402
from cameraai.paths import PROJECT_ROOT, model_path  # noqa: E402


def run(det, frame, threads, seconds):
    counts = [0] * threads
    stop = time.time() + seconds

    def work(i):
        while time.time() < stop:
            det.detect(frame)
            counts[i] += 1

    ts = [threading.Thread(target=work, args=(i,)) for i in range(threads)]
    t0 = time.time()
    [t.start() for t in ts]
    [t.join() for t in ts]
    return sum(counts) / (time.time() - t0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=8)
    a = ap.parse_args()
    frame = cv2.resize(cv2.imread(str(PROJECT_ROOT / "tests" / "assets" / "zidane.jpg")), (1280, 720))
    avail = ort.get_available_providers()
    print(f"Proveedores disponibles: {avail}\n")
    print(f"{'modelo':12} {'proveedor':26} {'1 hilo':>10} {'6 hilos':>10} {'cámaras@5fps':>14}")
    for key, (name, _) in MODELS.items():
        if not model_path(name).exists():
            continue
        for prov in [p for p in ("CoreMLExecutionProvider", "CUDAExecutionProvider", "DmlExecutionProvider",
                                 "OpenVINOExecutionProvider", "CPUExecutionProvider") if p in avail]:
            det = PersonDetector(key, providers=[prov, "CPUExecutionProvider"] if prov != "CPUExecutionProvider" else [prov])
            det.detect(frame)                                   # calentamiento
            one, six = run(det, frame, 1, a.seconds), run(det, frame, 6, a.seconds)
            print(f"{name:12} {prov:26} {one:8.1f}/s {six:8.1f}/s {six / 5:13.1f}")


if __name__ == "__main__":
    main()
