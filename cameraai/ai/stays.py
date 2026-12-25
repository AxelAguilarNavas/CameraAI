"""Gestor de estancias persistente (T-071): cuánto tiempo estuvo cada empleado reconocido en cada zona.

Reglas (contrato `POST /v1/stays`):
  - Una estancia = (empleado, cámara, zona). `stay_id` estable: `cam{cámara}-z{zona}-{persona}-{entrada}`.
  - Se abre al ver a la persona en la zona, actualiza `last_seen_at` y se cierra (`left_at = last_seen_at`) si pasan
    `max_gap` segundos sin verla, si la ve en otra zona de la misma cámara o si pierde la identidad (cruce/contradicción).
  - Nunca en zonas excluidas por el servidor.
  - El estado vive en SQLite: tras un reinicio se retoman las abiertas recientes y no se duplican.
Sin zonas de conteo la cámara entera es la zona 0 («Toda la cámara»).
"""
from . import zones as zonelib

WHOLE_CAMERA = (0, "Toda la cámara")
SEND_EVERY = 30.0              # una estancia abierta solo se vuelve a enviar si avanzó al menos esto


def zones_of_box(box_norm, zones) -> list:
    """[(zone_id, zone_name)] donde están los pies de la persona (misma regla que `zones.py`) y SOLO de las zonas con
    «Rostro» activado. Sin zonas de conteo, la cámara entera es la zona 0. En una zona «no contar» no se registra."""
    count = [z for z in zones if z["kind"] == "count"]
    x, y = zonelib.anchor(box_norm)
    if any(zonelib.point_in_polygon(x, y, z["points"]) for z in zones if z["kind"] == "ignore"):
        return []
    if not count:
        return [WHOLE_CAMERA]
    return [(z["id"], z["name"]) for z in count if z.get("recog") and zonelib.point_in_polygon(x, y, z["points"])]


def stay_id(cam_id: int, zone_id: int, external_id: str, entered_at: float) -> str:
    return f"cam{cam_id}-z{zone_id}-{external_id}-{int(entered_at)}"


class StayManager:
    def __init__(self, db, cam_id: int, max_gap: float = 300.0, excluded=frozenset(), now: float = 0.0):
        self.db, self.cam_id, self.max_gap = db, cam_id, float(max_gap)
        self.excluded = set(excluded)                       # {(camera_id, zone_id)}
        self.open = {}                                      # (external_id, zone_id) -> estancia
        for st in db.stays_open(cam_id):
            if now and now - st["last_seen_at"] > self.max_gap:
                self._close(st, st["last_seen_at"])         # abierta antes de un apagado largo: se cierra donde se vio por última vez
            else:
                self.open[(st["external_id"], st["zone_id"])] = st

    def configure(self, max_gap: float, excluded):
        self.max_gap, self.excluded = float(max_gap), set(excluded)

    def _close(self, st: dict, at: float):
        st["left_at"] = max(at, st["entered_at"])
        self.db.stay_save(st)
        self.open.pop((st["external_id"], st["zone_id"]), None)

    def lost(self, external_id: str):
        """Perdió la identidad (cruce o contradicción): se cierran sus estancias donde se le vio por última vez."""
        for st in [s for s in self.open.values() if s["external_id"] == external_id]:
            self._close(st, st["last_seen_at"])

    def update(self, t: float, seen: list):
        """seen: [(external_id, [(zone_id, zone_name), ...])] de los empleados confirmados visibles AHORA."""
        now_keys = set()
        by_person = {}
        for ext, zs in seen:
            by_person.setdefault(ext, set()).update(zs)
        for ext, zs in by_person.items():
            zs = {z for z in zs if (self.cam_id, z[0]) not in self.excluded}
            for zid, zname in zs:
                key = (ext, zid)
                now_keys.add(key)
                st = self.open.get(key)
                if st is None:
                    st = {"stay_id": stay_id(self.cam_id, zid, ext, t), "external_id": ext, "camera_id": self.cam_id, "zone_id": zid,
                          "zone_name": zname, "entered_at": t, "last_seen_at": t, "left_at": None, "_mark": t}
                    self.open[key] = st
                    self.db.stay_save(st)
                else:
                    st["last_seen_at"], st["zone_name"] = t, zname
                    due = t - st.get("_mark", st["entered_at"]) >= SEND_EVERY      # no se reenvía en cada fotograma
                    if due:
                        st["_mark"] = t
                    self.db.stay_save(st, dirty=due)
            for st in [s for k, s in list(self.open.items()) if k[0] == ext and k not in now_keys]:
                self._close(st, st["last_seen_at"])         # se le ve en otra zona: deja la anterior
        for key, st in list(self.open.items()):
            if key not in now_keys and t - st["last_seen_at"] >= self.max_gap:
                self._close(st, st["last_seen_at"])         # sin verlo durante `max_gap`
