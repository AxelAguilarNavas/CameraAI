"""Acumulador de identidad por track (T-069): votos, confirmación, reverificación y «a reconfirmar».

Estados de un track:  anonimo -> confirmado -> (reverificación) -> confirmado | anonimo
                      confirmado/anonimo -> reconfirmar (tras cruce u oclusión) -> confirmado
Un track «anonimo» o «reconfirmar» solo cuenta en el conteo agregado; nunca se le asigna nombre sin pruebas.
"""
from collections import deque

ANON, CONFIRMED, RECONFIRM = "anonimo", "confirmado", "reconfirmar"
WINDOW = 12                    # observaciones recordadas por track


class TrackIdentity:
    def __init__(self, t: float):
        self.state = ANON
        self.name = None                          # external_id confirmado
        self.obs = deque(maxlen=WINDOW)           # (external_id | None, similitud)
        self.last_try = 0.0
        self.last_ok = t                          # última vez que se confirmó o reverificó el nombre
        self.contra = 0
        self.dropped_name = None                  # nombre descartado en el último `observe` (para cerrar su estancia)


class IdentityManager:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ids = {}

    def _get(self, tid: int, t: float) -> TrackIdentity:
        if tid not in self.ids:
            self.ids[tid] = TrackIdentity(t)
        return self.ids[tid]

    def name_of(self, tid: int):
        s = self.ids.get(tid)
        return s.name if s and s.state == CONFIRMED else None

    def state_of(self, tid: int) -> str:
        s = self.ids.get(tid)
        return s.state if s else ANON

    def needs_check(self, tid: int, t: float) -> bool:
        s = self._get(tid, t)
        if t - s.last_try < self.cfg.check_every_s:
            return False
        if s.state == CONFIRMED:
            return t - s.last_ok >= self.cfg.reverify_s
        return True

    def mark_try(self, tid: int, t: float):
        self._get(tid, t).last_try = t

    def mark_crossed(self, tid: int, t: float):
        """Cruce u oclusión fuerte: se suspende el nombre hasta volver a confirmarlo con rostro."""
        s = self._get(tid, t)
        dropped = s.name if s.state == CONFIRMED else None
        s.state, s.name = RECONFIRM, None
        s.obs.clear()
        s.contra = 0
        return dropped                            # nombre suspendido (para cerrar su estancia), si lo había

    def observe(self, tid: int, t: float, ext, sim: float = 0.0):
        """ext: external_id reconocido (mejor candidato aceptado por la galería) o None (rostro visto pero desconocido).
        Devuelve el nombre descartado si este resultado hizo perder la identidad, si no None."""
        s = self._get(tid, t)
        s.last_try = t
        s.dropped_name = None
        if s.state == CONFIRMED:
            if ext == s.name:
                s.contra, s.last_ok = 0, t
            else:
                s.contra += 1
                if s.contra >= self.cfg.contradict_n:         # contradicción sostenida: se descarta el nombre
                    s.dropped_name = s.name
                    s.state, s.name, s.contra = ANON, None, 0
                    s.obs.clear()
            return s.dropped_name
        s.obs.append((ext, sim))
        counts = {}
        for e, _ in s.obs:
            if e is not None:
                counts[e] = counts.get(e, 0) + 1
        if counts:
            top = max(counts, key=counts.get)
            others = max([c for e, c in counts.items() if e != top] or [0])
            unknown = sum(1 for e, _ in s.obs if e is None)
            if counts[top] >= self.cfg.min_obs and counts[top] >= 2 * others + 1 and counts[top] > unknown:
                s.state, s.name, s.last_ok, s.contra = CONFIRMED, top, t, 0
                s.obs.clear()
        return None

    def forget(self, live_ids):
        """Olvida los tracks que ya no existen (devuelve {tid: nombre} de los que estaban confirmados)."""
        gone = {}
        for tid in [k for k in self.ids if k not in live_ids]:
            s = self.ids.pop(tid)
            if s.state == CONFIRMED:
                gone[tid] = s.name
        return gone
