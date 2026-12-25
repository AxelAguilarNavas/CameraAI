"""Selección de la ráfaga de captura para inscribir a un empleado (T-051).

Se reciben varios fotogramas; cada uno se analiza y se descarta si no sirve. De los buenos se eligen hasta
MAX_VECTORS vectores consistentes entre sí (misma persona) y distintos entre sí (poses variadas).
Las imágenes nunca se guardan: solo se devuelven vectores y los motivos de descarte.

Los umbrales son valores iniciales y deben calibrarse con la webcam y la luz reales (T-074 del plan 2).
"""
import cv2
import numpy as np

from . import faceid

MAX_VECTORS = 10                # límite del servidor por persona
MIN_VECTORS = 3                 # mínimo de vectores buenos para aceptar el alta
MIN_FACE_PX = 80                # ancho mínimo del rostro en el fotograma
MIN_SCORE = 0.8                 # confianza mínima de YuNet
BLUR_MIN = 40.0                 # varianza del Laplaciano del recorte (112x112): menos = borroso
BRIGHT_MIN, BRIGHT_MAX = 50, 215
MAX_YAW = 0.5                   # giro de cabeza tolerado (0 = de frente); más es perfil
OTHER_FACE_RATIO = 0.5          # otro rostro de al menos la mitad del tamaño = «varios rostros»
CONSISTENT_MIN = 0.45           # similitud mínima con el vector central para ser «la misma persona»
NEAR_DUP = 0.995                # vectores prácticamente idénticos se consideran repetidos


def sharpness(frame, face) -> float:
    x, y, w, h = (int(v) for v in face["box"])
    crop = frame[max(y, 0):max(y + h, 1), max(x, 0):max(x + w, 1)]
    if crop.size == 0:
        return 0.0
    g = cv2.cvtColor(cv2.resize(crop, (112, 112), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def brightness(frame, face) -> float:
    x, y, w, h = (int(v) for v in face["box"])
    crop = frame[max(y, 0):max(y + h, 1), max(x, 0):max(x + w, 1)]
    return float(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).mean()) if crop.size else 0.0


def yaw(face) -> float:
    """Giro aproximado: posición de la nariz respecto al punto medio de los ojos, en distancias entre ojos."""
    re, le, nose = face["lm"][0], face["lm"][1], face["lm"][2]
    eye_dist = float(np.linalg.norm(le - re)) or 1.0
    return float((nose[0] - (re[0] + le[0]) / 2) / eye_dist)


def analyze_frame(frame, embedder) -> dict:
    """Devuelve {"ok": True, "vec", "quality", "yaw"} o {"ok": False, "reason": texto para el usuario}."""
    if frame is None or frame.size == 0:
        return {"ok": False, "reason": "imagen ilegible"}
    frame = embedder.shrink(frame)
    faces = embedder.detect(frame)
    if not faces:
        return {"ok": False, "reason": "no se ve ningún rostro"}
    main = faces[0]
    area = main["box"][2] * main["box"][3]
    if any(f["box"][2] * f["box"][3] >= OTHER_FACE_RATIO * area for f in faces[1:]):
        return {"ok": False, "reason": "aparece más de un rostro"}
    x, y, w, h = main["box"]
    fh, fw = frame.shape[:2]
    if main["score"] < MIN_SCORE:
        return {"ok": False, "reason": "rostro poco claro"}
    if w < MIN_FACE_PX:
        return {"ok": False, "reason": "rostro demasiado pequeño (acérquese a la cámara)"}
    if x < 0 or y < 0 or x + w > fw or y + h > fh:
        return {"ok": False, "reason": "rostro cortado por el borde"}
    br = brightness(frame, main)
    if not BRIGHT_MIN <= br <= BRIGHT_MAX:
        return {"ok": False, "reason": "muy oscuro" if br < BRIGHT_MIN else "demasiada luz"}
    sh = sharpness(frame, main)
    if sh < BLUR_MIN:
        return {"ok": False, "reason": "imagen borrosa"}
    yw = yaw(main)
    if abs(yw) > MAX_YAW:
        return {"ok": False, "reason": "rostro de perfil"}
    return {"ok": True, "vec": embedder.embed(frame, main), "quality": min(sh, 400.0) * main["score"], "yaw": yw}


def select_vectors(items: list, max_n: int = MAX_VECTORS) -> tuple:
    """items: [{"vec", "quality", "index"}]. Devuelve (elegidos, descartados[{"index","reason"}]).
    1) quita los que no se parecen al vector central (otra persona u otro defecto); 2) elige variedad."""
    if not items:
        return [], []
    vecs = np.stack([it["vec"] for it in items])
    sims = vecs @ vecs.T
    center = int(np.argmax(sims.mean(axis=1)))            # el más parecido al resto (medoide)
    rejected, keep = [], []
    for i, it in enumerate(items):
        if sims[center, i] >= CONSISTENT_MIN:
            keep.append(i)
        else:
            rejected.append({"index": it["index"], "reason": "no parece la misma persona"})
    if len(keep) < len(items) / 2:                        # la mayoría no coincide: no hay una persona clara
        return [], [{"index": it["index"], "reason": "los rostros no parecen de la misma persona"} for it in items]
    best = max(keep, key=lambda i: items[i]["quality"])
    chosen = [best]
    pool = [i for i in keep if i != best]
    while pool and len(chosen) < max_n:                   # el más distinto de los ya elegidos
        nxt = min(pool, key=lambda i: max(sims[i, j] for j in chosen))
        if max(sims[nxt, j] for j in chosen) >= NEAR_DUP:
            break
        chosen.append(nxt)
        pool.remove(nxt)
    for i in pool:
        rejected.append({"index": items[i]["index"], "reason": "muy parecido a otro ya elegido"})
    return [items[i] for i in chosen], rejected


def process_burst(frames: list, embedder, max_n: int = MAX_VECTORS) -> dict:
    """frames: imágenes BGR (o None si no se pudieron leer). Resultado:
    {"vectors": [np.ndarray], "accepted": n, "rejected": [{"index","reason"}], "usable": bool, "message": str}"""
    good, rejected = [], []
    for i, fr in enumerate(frames):
        r = analyze_frame(fr, embedder)
        if r["ok"]:
            good.append({"vec": r["vec"], "quality": r["quality"], "index": i})
        else:
            rejected.append({"index": i, "reason": r["reason"]})
    chosen, extra = select_vectors(good, max_n)
    rejected += extra
    rejected.sort(key=lambda r: r["index"])
    usable = len(chosen) >= MIN_VECTORS
    if usable:
        msg = f"{len(chosen)} capturas buenas de {len(frames)}."
    else:
        reasons = {}
        for r in rejected:
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
        top = ", ".join(f"{k} ({v})" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])[:3])
        msg = f"Solo {len(chosen)} capturas buenas; se necesitan al menos {MIN_VECTORS}." + (f" Motivos: {top}." if top else "")
    return {"vectors": [it["vec"] for it in chosen], "accepted": len(chosen), "rejected": rejected,
            "usable": usable, "message": msg}
