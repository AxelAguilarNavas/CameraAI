#!/usr/bin/env python3
"""Calibración del reconocimiento facial (T-074): mide aciertos y falsos positivos y propone umbrales.

Entrada: una carpeta con una subcarpeta por empleado de prueba (`personas/ana/*.jpg`, …) y, opcionalmente, otra con
rostros de personas NO inscritas (`--desconocidos carpeta`). De cada persona, las primeras fotos forman su galería
(`--inscribir`, 3 por defecto) y las demás se usan como prueba. Con `--capturar NOMBRE` se toman fotos de la webcam
(con permiso de cámara) para crear esa subcarpeta.
Salida: tasas por umbral de similitud y ventaja (margen), y una propuesta: el umbral más bajo cuyo índice de falsos
positivos no supera `--max-falsos` (0 % por defecto) con el mayor acierto posible. Solo imprime; no cambia la configuración
(se aplica en CameraAI → PUT /api/recognition/config).
Las fotos se procesan en memoria: del resultado solo importan los números.

Uso:  python tools/calibrate_faces.py personas/ [--desconocidos otros/] [--json informe.json]
      python tools/calibrate_faces.py --capturar ana --destino personas/ --fotos 12
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cameraai.ai import faceid  # noqa: E402
from cameraai.ai.gallery import Gallery, RecogConfig  # noqa: E402

SIMILARITIES = [round(x, 2) for x in np.arange(0.20, 0.71, 0.05)]
MARGINS = [0.0, 0.03, 0.05, 0.08, 0.10]


def evaluate(people: dict, unknown: list, enroll: int = 3, similarity=0.363, margin=0.05) -> dict:
    """people: {nombre: [vectores]}; unknown: [vectores de no inscritos]. Devuelve conteos con esos umbrales."""
    gallery = Gallery({n: vs[:enroll] for n, vs in people.items() if len(vs) > enroll})
    cfg = RecogConfig(similarity=similarity, margin=margin)
    ok = wrong = missed = total = fp = unk_total = 0
    for name, vs in people.items():
        for v in vs[enroll:]:
            total += 1
            who, _, _ = gallery.match(v, cfg)
            if who == name:
                ok += 1
            elif who is None:
                missed += 1                      # no lo reconoció (falso negativo)
            else:
                wrong += 1                       # lo confundió con otra persona (el peor caso)
    for v in unknown:
        unk_total += 1
        if gallery.match(v, cfg)[0] is not None:
            fp += 1                              # un desconocido recibió un nombre
    return {"tests": total, "ok": ok, "missed": missed, "wrong": wrong, "unknown_tests": unk_total, "unknown_named": fp}


def sweep(people: dict, unknown: list, enroll: int = 3) -> list:
    rows = []
    for sim in SIMILARITIES:
        for mar in MARGINS:
            r = evaluate(people, unknown, enroll, sim, mar)
            bad = r["wrong"] + r["unknown_named"]
            denom = r["tests"] + r["unknown_tests"]
            rows.append({"similarity": sim, "margin": mar, **r, "hit_rate": r["ok"] / r["tests"] if r["tests"] else 0.0,
                         "false_rate": bad / denom if denom else 0.0})
    return rows


def propose(rows: list, max_false: float = 0.0):
    """El de mayor acierto cuyo índice de falsos positivos es ≤ max_false (con empate, similitud y margen más altos)."""
    good = [r for r in rows if r["false_rate"] <= max_false and r["tests"]]
    if not good:
        return None
    return max(good, key=lambda r: (r["hit_rate"], r["similarity"], r["margin"]))


def vectors_from(folder: Path, emb) -> list:
    import cv2
    out = []
    for p in sorted(folder.glob("*")):
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            continue
        img = cv2.imread(str(p))
        faces = emb.detect(img) if img is not None else []
        if len(faces) == 1:                      # solo fotos con un único rostro: lo ambiguo no sirve para calibrar
            out.append(emb.embed(img, faces[0]))
    return out


def capture(name: str, dest: Path, n: int, camera: int = 0):
    import cv2
    cap = cv2.VideoCapture(camera)
    if not cap.isOpened():
        sys.exit("No se pudo abrir la webcam (¿permiso de cámara?).")
    folder = dest / name
    folder.mkdir(parents=True, exist_ok=True)
    print(f"Capturando {n} fotos de «{name}»: mire a la cámara y mueva un poco la cabeza…")
    for i in range(n):
        time.sleep(0.8)
        ok, frame = cap.read()
        if ok:
            cv2.imwrite(str(folder / f"{i:02d}.jpg"), frame)
    cap.release()
    print(f"Listo: {folder}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("personas", nargs="?", type=Path)
    ap.add_argument("--desconocidos", type=Path)
    ap.add_argument("--inscribir", type=int, default=3)
    ap.add_argument("--max-falsos", type=float, default=0.0)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--capturar", metavar="NOMBRE")
    ap.add_argument("--destino", type=Path, default=Path("personas"))
    ap.add_argument("--fotos", type=int, default=12)
    a = ap.parse_args()
    if a.capturar:
        return capture(a.capturar, a.destino, a.fotos)
    if not a.personas or not a.personas.is_dir():
        ap.error("indique la carpeta de personas")
    if not faceid.available():
        sys.exit("Faltan los modelos de rostros: python tools/fetch_models.py rostros")
    emb = faceid.FaceEmbedder()
    people = {d.name: vectors_from(d, emb) for d in sorted(a.personas.iterdir()) if d.is_dir()}
    people = {n: v for n, v in people.items() if len(v) > a.inscribir}
    if len(people) < 2:
        sys.exit(f"Se necesitan al menos 2 personas con más de {a.inscribir} fotos válidas (un solo rostro) cada una.")
    unknown = []
    if a.desconocidos:
        for d in [a.desconocidos] + [x for x in a.desconocidos.iterdir() if x.is_dir()]:
            unknown += vectors_from(d, emb)
    rows = sweep(people, unknown, a.inscribir)
    best = propose(rows, a.max_falsos)
    print(f"Personas: {len(people)} · fotos de prueba: {sum(len(v) - a.inscribir for v in people.values())} · desconocidos: {len(unknown)}")
    print("similitud  margen  acierto  confundidos  desconocidos con nombre")
    for r in rows:
        if r["margin"] == RecogConfig().margin:
            print(f"   {r['similarity']:.2f}     {r['margin']:.2f}   {r['hit_rate']:6.1%}   {r['wrong']:>6}        {r['unknown_named']:>6}")
    if best:
        print(f"\nPropuesta (falsos ≤ {a.max_falsos:.1%}): similarity={best['similarity']}, margin={best['margin']} → acierto {best['hit_rate']:.1%}, "
              f"falsos {best['false_rate']:.1%} (referencia de SFace: {faceid.MATCH_COSINE})")
    else:
        print("\nNingún umbral cumple el límite de falsos positivos con estos datos: hacen falta más fotos o mejor luz/cámara.")
    if a.json:
        a.json.write_text(json.dumps({"proposal": best, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
