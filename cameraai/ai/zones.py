"""Zonas de conteo/ignorado y mapa de calor (todo en coordenadas normalizadas 0-1 del fotograma).

Semántica (ver PLAN_VISOR_WEB.md §16):
  - La posición de una persona es el punto medio de la base de su caja (los pies).
  - Una persona dentro de una zona "ignorar" NUNCA se cuenta (ignorar gana a contar).
  - Si la cámara tiene zonas "contar", solo se cuentan las personas dentro de alguna de ellas;
    si no tiene ninguna, se cuentan todas las que no estén en zonas "ignorar".
  - Cada zona "contar" informa cuántas personas hay dentro (una persona puede estar en dos zonas
    que se solapan: cuenta en ambas, pero una sola vez en el total).
  - El mapa de calor acumula "personas-segundo" por celda de una cuadrícula HEAT_COLS x HEAT_ROWS,
    solo de las personas contadas. No guarda imágenes: únicamente números por celda.
"""
import math
from collections import defaultdict

HEAT_COLS, HEAT_ROWS = 32, 18
MAX_ZONES = 20
MIN_AREA = 1e-4
MIN_INTERVAL, MAX_INTERVAL, DEFAULT_INTERVAL = 10, 600, 60   # segundos entre registros de historial
HISTORY_KEEP_MINUTES = 16 * 60                  # igual que settings.RETENTION_MINUTES


CUT_EDGE = 0.97          # una caja que llega a ese 97 % de la altura está cortada por el borde inferior de la imagen
HIP = 0.75               # ... y se toma como apoyo el 75 % de su altura (caderas), no el borde


def anchor(box):
    """Punto de apoyo de la persona: centro de la base de la caja (los pies), normalizado y acotado a 0-1.
    Si la persona está cortada por el borde inferior de la imagen (sentada tras una mesa, cerca de la cámara) sus pies
    no se ven y la base de la caja cae fuera de cualquier zona dibujada; en ese caso se usa el nivel de las caderas."""
    x1, y1, x2, y2 = box[:4]
    y = y2
    if y2 >= CUT_EDGE and y2 > y1:
        y = y1 + HIP * (y2 - y1)
    return min(max((x1 + x2) / 2, 0.0), 1.0), min(max(y, 0.0), 1.0)


def point_in_polygon(x, y, pts):
    inside = False
    n = len(pts)
    for i in range(n):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def polygon_area(pts):
    return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                   for i in range(len(pts)))) / 2


def apply_zones(boxes, zones):
    """boxes: cajas normalizadas. zones: [{"id","kind","points"}].
    Devuelve (índices contados, {id_zona: n}, nº de personas excluidas)."""
    count_zones = [z for z in zones if z["kind"] == "count"]
    ignore_zones = [z for z in zones if z["kind"] == "ignore"]
    kept, per_zone = [], {z["id"]: 0 for z in count_zones}
    for i, b in enumerate(boxes):
        x, y = anchor(b)
        if any(point_in_polygon(x, y, z["points"]) for z in ignore_zones):
            continue
        inside = [z["id"] for z in count_zones if point_in_polygon(x, y, z["points"])]
        if count_zones and not inside:
            continue
        kept.append(i)
        for zid in inside:
            per_zone[zid] += 1
    return kept, per_zone, len(boxes) - len(kept)


def members(boxes, zones):
    """{id_zona: [índices de cajas dentro]} para las zonas de conteo (misma regla de pertenencia)."""
    out = {}
    for z in zones:
        if z["kind"] == "count":
            out[z["id"]] = [i for i, b in enumerate(boxes) if point_in_polygon(*anchor(b), z["points"])]
    return out


def cell_of(x, y):
    c = min(int(x * HEAT_COLS), HEAT_COLS - 1)
    r = min(int(y * HEAT_ROWS), HEAT_ROWS - 1)
    return r * HEAT_COLS + c


class HeatAccumulator:
    """Acumula personas-segundo por celda en memoria; se vuelca a la base de datos cada ~10 s."""

    def __init__(self):
        self.cells = defaultdict(float)

    def add(self, boxes, dt):
        dt = min(max(dt, 0.0), 1.0)           # un hueco largo (reconexión) no cuenta como presencia
        for b in boxes:
            self.cells[cell_of(*anchor(b))] += dt

    def take(self):
        out = {str(k): round(v, 3) for k, v in self.cells.items() if v > 0}
        self.cells.clear()
        return out


# ---------------------------------------------------------------- historial por zona
def _inc(d, k, v=1):
    d[k] = d.get(k, 0) + v


def detail_of(zone, attrs):
    """Desglose del instante para una zona: solo las funciones activadas (sexo / edad)."""
    out = {}
    if zone.get("gender"):
        out["gender"] = {}
        for a in attrs:
            _inc(out["gender"], "sin_rostro" if a is None else a["g"])
    if zone.get("age"):
        out["age"] = {}
        for a in attrs:
            _inc(out["age"], "sin_rostro" if a is None else a["a"])
    return out


class ZoneRecorder:
    """Acumula muestras (≈ una por fotograma analizado) de cada zona y, cada `interval` segundos,
    produce un registro promediado con su desglose completo. Un registro es:
      {"samples","window","avg","min","max","gender":{cat: promedio},"age":{...},"cross":{"F|21-40": ...}}
    Los promedios son personas presentes por muestra (ocupación media). Solo se incluyen las funciones
    activadas en la zona. No contiene datos por persona."""

    def __init__(self):
        self.acc = {}

    def sample(self, zone, attrs, now):
        zid, sig = zone["id"], (bool(zone.get("gender")), bool(zone.get("age")), zone["interval"])
        a = self.acc.get(zid)
        if a is None or a["sig"] != sig:
            a = self.acc[zid] = {"sig": sig, "t0": now, "samples": 0, "sum": 0, "min": None, "max": 0,
                                 "gender": {}, "age": {}, "cross": {}}
        n = len(attrs)
        a["samples"] += 1
        a["sum"] += n
        a["min"] = n if a["min"] is None else min(a["min"], n)
        a["max"] = max(a["max"], n)
        for at in attrs:
            g = "sin_rostro" if at is None else at["g"]
            b = "sin_rostro" if at is None else at["a"]
            if zone.get("gender"):
                _inc(a["gender"], g)
            if zone.get("age"):
                _inc(a["age"], b)
            if zone.get("gender") and zone.get("age"):
                _inc(a["cross"], g if at is None else f"{g}|{b}")

    def due(self, zone, now):
        a = self.acc.get(zone["id"])
        return bool(a and a["samples"] and now - a["t0"] >= zone["interval"])

    def flush(self, zone, now):
        a = self.acc.pop(zone["id"], None)
        if not a or not a["samples"]:
            return None
        s = a["samples"]
        rec = {"samples": s, "window": round(now - a["t0"], 1), "avg": round(a["sum"] / s, 3),
               "min": a["min"], "max": a["max"]}
        gender, age = a["sig"][0], a["sig"][1]
        if gender:
            rec["gender"] = {k: round(v / s, 3) for k, v in sorted(a["gender"].items())}
        if age:
            rec["age"] = {k: round(v / s, 3) for k, v in sorted(a["age"].items())}
        if gender and age:
            rec["cross"] = {k: round(v / s, 3) for k, v in sorted(a["cross"].items())}
        return rec

    def retain(self, ids):
        for zid in set(self.acc) - set(ids):
            del self.acc[zid]


def merge_records(recs):
    """Une registros ponderando por muestras (para periodos largos y para el resumen)."""
    recs = [r for r in recs if r.get("samples")]
    if not recs:
        return {"samples": 0, "avg": 0, "min": 0, "max": 0}
    tot = sum(r["samples"] for r in recs)
    out = {"samples": tot, "avg": round(sum(r["avg"] * r["samples"] for r in recs) / tot, 3),
           "min": min(r["min"] for r in recs), "max": max(r["max"] for r in recs)}
    for fld in ("gender", "age", "cross"):
        have = [r for r in recs if fld in r]
        if not have:
            continue
        w = sum(r["samples"] for r in have)
        keys = sorted({k for r in have for k in r[fld]})
        out[fld] = {k: round(sum(r[fld].get(k, 0) * r["samples"] for r in have) / w, 3) for k in keys}
    return out


def downsample(points, max_points=300):
    """points: [{"ts","data"}] ascendente -> como mucho max_points puntos (cada uno une un tramo)."""
    if len(points) <= max_points:
        return [{"ts": p["ts"], **p["data"]} for p in points]
    step = math.ceil(len(points) / max_points)
    out = []
    for i in range(0, len(points), step):
        chunk = points[i:i + step]
        out.append({"ts": chunk[-1]["ts"], **merge_records([c["data"] for c in chunk])})
    return out
