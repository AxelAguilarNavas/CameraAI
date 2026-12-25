"""Seguimiento ligero de personas (T-068): IoU + movimiento, sin dependencias nuevas.

Asigna un `track_id` estable a cada persona detectada entre fotogramas. Emparejamiento voraz por IoU contra la
caja PREDICHA (posición anterior + velocidad), así sigue a quien camina rápido. Si dos personas se solapan o la
asignación es ambigua, ambos tracks se marcan `crossed=True`: quien use la identidad debe volver a confirmarla
(el tracker no promete distinguir cruces; solo avisa de ellos). Una persona que sale y vuelve a entrar es un track nuevo.
"""
from dataclasses import dataclass, field


def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


@dataclass
class Track:
    id: int
    box: list
    t: float
    born: float
    vel: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    hits: int = 1
    crossed: bool = False          # se cruzó o solapó con otro track en este fotograma
    seen: bool = True              # emparejado en el último `update`

    def predict(self, t: float) -> list:
        dt = max(0.0, min(t - self.t, 1.0))
        return [self.box[i] + self.vel[i] * dt for i in range(4)]


class Tracker:
    def __init__(self, iou_min: float = 0.25, max_age: float = 2.0, cross_iou: float = 0.3, ambiguity: float = 0.15):
        self.iou_min, self.max_age, self.cross_iou, self.ambiguity = iou_min, max_age, cross_iou, ambiguity
        self.tracks = {}
        self._next = 1

    def update(self, boxes: list, t: float) -> list:
        """boxes: [[x1,y1,x2,y2,...]] -> tracks emparejados o nuevos en este fotograma, en el orden de `boxes`
        (lista de Track alineada con `boxes`)."""
        tracks = list(self.tracks.values())
        cand = []
        for ti, tr in enumerate(tracks):
            pred = tr.predict(t)
            for di, b in enumerate(boxes):
                v = iou(pred, b[:4])
                if v >= self.iou_min:
                    cand.append((v, ti, di))
        cand.sort(reverse=True)
        used_t, used_d, pair = set(), set(), {}
        ambiguous = set()
        for v, ti, di in cand:
            if ti in used_t or di in used_d:
                continue
            # ambigüedad: otra detección o track casi igual de bueno para el mismo par
            rivals = [w for w, tj, dj in cand if (tj == ti) != (dj == di) and w >= v - self.ambiguity and (tj == ti or dj == di)]
            if rivals:
                ambiguous.add(ti)
            used_t.add(ti)
            used_d.add(di)
            pair[di] = ti
        for tr in tracks:
            tr.seen = False
            tr.crossed = False
        out = []
        for di, b in enumerate(boxes):
            if di in pair:
                tr = tracks[pair[di]]
                dt = t - tr.t
                if dt > 0:
                    new_v = [(b[i] - tr.box[i]) / dt for i in range(4)]
                    tr.vel = [0.5 * tr.vel[i] + 0.5 * new_v[i] for i in range(4)]    # suaviza el ruido de la detección
                tr.box, tr.t, tr.hits, tr.seen = list(b[:4]), t, tr.hits + 1, True
                if pair[di] in ambiguous:
                    tr.crossed = True
            else:
                tr = Track(self._next, list(b[:4]), t, t)
                self._next += 1
                self.tracks[tr.id] = tr
            out.append(tr)
        for i, a in enumerate(out):                    # solape fuerte entre dos personas = posible intercambio
            for b in out[i + 1:]:
                if iou(a.box, b.box) >= self.cross_iou:
                    a.crossed = b.crossed = True
        for tid in [k for k, tr in self.tracks.items() if t - tr.t > self.max_age]:
            del self.tracks[tid]
        return out
