"""Emisor de eventos hacia CameraAI Server (contrato `schema_version = 1`, ver docs/ENVIO_AL_SERVIDOR.md).

Cómo funciona
  - No hay una segunda copia de los datos: los eventos se construyen a partir de las tablas locales
    (`ai_history`, `zone_history`, `ai_heat`, `kw_events`) y un **cursor persistente por fuente** dice hasta dónde
    se envió. Un cursor solo avanza cuando el servidor responde `accepted` o `duplicate` (o rechaza por validación,
    que no se arregla reintentando); si el envío falla, los datos siguen en la base y se reintentan.
  - Es seguro reenviar: el servidor deduplica por `event_id`.
  - Solo viajan números y etiquetas agregadas. El contrato rechaza cualquier campo extra, así que cada evento se
    arma con una lista cerrada de campos.
  - La API Key solo se usa en la cabecera `Authorization`; nunca se registra ni se guarda en el estado.
"""
import json
import threading
import time
import urllib.error
import urllib.request

from . import __version__

SCHEMA_VERSION = 1
AGE_SCHEME = "20y-v1"
MAX_EVENTS = 500                     # por solicitud (límite del servidor)
MAX_BODY = 4_500_000                 # bytes por solicitud (límite del servidor: 5 MB)
COUNT_EVERY = 60                     # un conteo por cámara como máximo cada 60 s
HEAT_BUCKET = 600                    # el mapa de calor se guarda en cubetas de 10 min
CAPS = {"count": 200, "zh": 200, "heat": 50, "kw": 50}    # eventos por fuente en cada solicitud (suman 500)
MIN_GAP = 0.6                        # s entre solicitudes seguidas (límite: 120 por minuto)
MAX_BATCHES_PER_RUN = 200
SERVER_ERR = "error interno al guardar"                  # único rechazo que sí conviene reintentar
GENDER_KEYS = {"gender", "age", "cross"}


class IngestNetworkError(Exception):
    """Sin respuesta del servidor (red, DNS, TLS, tiempo agotado)."""


# ---------------------------------------------------------------- HTTP
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                  # nunca seguir redirecciones: el token no debe viajar a otro sitio


_opener = urllib.request.build_opener(_NoRedirect)


def base_url(cfg: dict) -> str:
    return f"{'https' if cfg.get('server_https', True) else 'http'}://{cfg['server_host']}"


def http_request(method: str, url: str, key: str = "", body: bytes = None, timeout=30):
    """Devuelve (código_http, cuerpo_json_o_texto). Lanza IngestNetworkError si no hay respuesta."""
    headers = {"User-Agent": f"CameraAI/{__version__}", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _opener.open(req, timeout=timeout) as r:
            code, raw = r.status, r.read(20_000_000)
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read(200_000)
    except (urllib.error.URLError, OSError, ValueError) as e:       # incluye TLS y tiempo agotado
        raise IngestNetworkError(str(getattr(e, "reason", e))[:200])
    try:
        return code, json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return code, raw.decode("utf-8", "replace")[:300]


# ---------------------------------------------------------------- construcción de eventos
def _num(v, default=0.0):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if f >= 0 else default


def _cat_map(m):
    return {str(k)[:40]: round(_num(v), 3) for k, v in m.items()} if isinstance(m, dict) else None


def zone_event(row: dict, cam_name: str) -> dict:
    d = row["data"] if isinstance(row["data"], dict) else {}
    data = {"samples": int(_num(d.get("samples"))), "avg": round(_num(d.get("avg")), 3),
            "min": int(_num(d.get("min"))), "max": int(_num(d.get("max")))}
    if d.get("window") is not None:
        data["window"] = round(_num(d["window"]), 1)
    for k in GENDER_KEYS:                                # ausente no es cero: solo si la zona lo mide
        m = _cat_map(d.get(k)) if k in d else None
        if m is not None:
            data[k] = m
    ev = {"event_id": f"zh-{row['camera_id']}-{row['zone_id']}-{int(row['ts'])}", "type": "zone_history",
          "camera_id": row["camera_id"], "camera_name": cam_name[:120], "zone_id": row["zone_id"],
          "zone_name": (row["zone_name"] or f"Zona {row['zone_id']}")[:120], "ts": round(row["ts"], 3),
          "interval": min(max(int(row["interval"]), 1), 86400), "data": data}
    if "age" in data or "cross" in data:
        ev["age_scheme"] = AGE_SCHEME
    return ev


def heat_event(cam_id: int, bucket: int, cells: dict):
    out = {}
    for k, v in (cells or {}).items():
        if str(k).isdigit() and len(str(k)) <= 3 and 0 <= int(k) <= 575 and _num(v) > 0:
            out[str(int(k))] = round(_num(v), 3)
    if not out:
        return None
    return {"event_id": f"h-{cam_id}-{bucket}", "type": "heat_bucket", "camera_id": cam_id, "ts": bucket, "cells": out}


def build_batch(db, cursors: dict, send_keywords: bool, now=None, caps=None):
    """Arma los eventos pendientes. Devuelve [{"event", "src", "cur"}] en orden por fuente; `cur` es el cursor
    que queda tras ese evento. No modifica nada."""
    now = now or time.time()
    caps = caps or CAPS
    cams = {c["id"]: c["name"] for c in db.list_cameras()}
    items = []
    with db._conn() as c:
        # conteos: una muestra por cámara cada COUNT_EVERY s
        cur_count = cursors.get("count", {})
        left = caps["count"]
        for cid, name in cams.items():
            prev = float(cur_count.get(str(cid), 0))
            for r in c.execute("SELECT ts,count FROM ai_history WHERE camera_id=? AND ts>? ORDER BY ts LIMIT 6000", (cid, prev)):
                if left <= 0:
                    break
                if r["ts"] - prev >= COUNT_EVERY:
                    prev = r["ts"]
                    left -= 1
                    items.append({"src": ("count", str(cid)), "cur": r["ts"], "event": {
                        "event_id": f"c-{cid}-{int(r['ts'])}", "type": "count", "camera_id": cid, "camera_name": name[:120],
                        "ts": round(r["ts"], 3), "count": max(int(r["count"]), 0)}})
        # historial por zona
        ts0, id0 = cursors.get("zh", [0, 0])
        for r in c.execute("SELECT id,camera_id,zone_id,zone_name,ts,interval,data FROM zone_history "
                           "WHERE ts>? OR (ts=? AND id>?) ORDER BY ts,id LIMIT ?", (ts0, ts0, id0, caps["zh"])):
            if r["camera_id"] not in cams:
                continue
            try:
                row = {**dict(r), "data": json.loads(r["data"])}
            except ValueError:
                continue
            items.append({"src": ("zh", ""), "cur": [r["ts"], r["id"]], "event": zone_event(row, cams[r["camera_id"]])})
        # mapa de calor: solo cubetas ya cerradas (una cubeta abierta sigue cambiando y el servidor ignora los reenvíos)
        cur_heat = cursors.get("heat", {})
        left = caps["heat"]
        for cid in cams:
            for r in c.execute("SELECT bucket,cells FROM ai_heat WHERE camera_id=? AND bucket>? AND bucket+?<=? "
                               "ORDER BY bucket LIMIT ?", (cid, int(cur_heat.get(str(cid), 0)), HEAT_BUCKET, now, max(left, 0))):
                try:
                    ev = heat_event(cid, int(r["bucket"]), json.loads(r["cells"]))
                except ValueError:
                    ev = None
                if ev:
                    left -= 1
                    items.append({"src": ("heat", str(cid)), "cur": int(r["bucket"]), "event": ev})
        # palabras detectadas: solo si el cliente lo autorizó (interruptor en Configuración)
        if send_keywords:
            ts0, id0 = cursors.get("kw", [now, 0])
            for r in c.execute("SELECT id,camera_id,ts,word,cat,conf FROM kw_events "
                               "WHERE ts>? OR (ts=? AND id>?) ORDER BY ts,id LIMIT ?", (ts0, ts0, id0, caps["kw"])):
                if r["camera_id"] not in cams or r["cat"] not in ("mal_sonante", "personalizada"):
                    continue
                items.append({"src": ("kw", ""), "cur": [r["ts"], r["id"]], "event": {
                    "event_id": f"k-{r['camera_id']}-{int(r['ts'] * 1000)}-{r['id']}", "type": "keyword",
                    "camera_id": r["camera_id"], "ts": round(r["ts"], 3), "word": str(r["word"])[:100],
                    "cat": r["cat"], "conf": min(max(_num(r["conf"], 0.5), 0.0), 1.0)}})
    return items


def pending_estimate(db, cursors: dict, send_keywords: bool, now=None) -> int:
    """Eventos sin enviar, con las mismas reglas que `build_batch` (los conteos se estiman por el rango de tiempo)."""
    now = now or time.time()
    n = 0
    with db._conn() as c:
        for cam in db.list_cameras():
            cid = cam["id"]
            prev = float(cursors.get("count", {}).get(str(cid), 0))
            lo, hi = c.execute("SELECT MIN(ts),MAX(ts) FROM ai_history WHERE camera_id=? AND ts>?", (cid, prev)).fetchone()
            if lo is not None:
                first = max(lo, prev + COUNT_EVERY) if prev else lo
                n += int((hi - first) // COUNT_EVERY) + 1 if hi >= first else 0
            for r in c.execute("SELECT bucket,cells FROM ai_heat WHERE camera_id=? AND bucket>? AND bucket+?<=?",
                               (cid, int(cursors.get("heat", {}).get(str(cid), 0)), HEAT_BUCKET, now)):
                try:
                    n += 1 if heat_event(cid, int(r["bucket"]), json.loads(r["cells"])) else 0
                except ValueError:
                    pass
        ts0, id0 = cursors.get("zh", [0, 0])
        n += c.execute("SELECT COUNT(*) FROM zone_history WHERE ts>? OR (ts=? AND id>?)", (ts0, ts0, id0)).fetchone()[0]
        if send_keywords:
            ts0, id0 = cursors.get("kw", [now, 0])
            n += c.execute("SELECT COUNT(*) FROM kw_events WHERE ts>? OR (ts=? AND id>?)", (ts0, ts0, id0)).fetchone()[0]
    return n


def advance(cursors: dict, done: dict):
    """done: {(fuente, clave): cursor_más_reciente_confirmado}."""
    for (src, key), cur in done.items():
        if src in ("count", "heat"):
            cursors.setdefault(src, {})[key] = cur
        else:
            cursors[src] = cur


def purge_sent(db, done: dict):
    """Borra del equipo lo que el servidor ya confirmó (done = cursores confirmados por fuente). Solo filas hasta
    ese cursor: lo nuevo o lo pendiente no se toca. Se activa con «Eliminar del equipo lo ya enviado»."""
    with db._conn() as c:
        for (src, key), cur in done.items():
            if src == "count":
                c.execute("DELETE FROM ai_history WHERE camera_id=? AND ts<=?", (int(key), cur))
            elif src == "heat":
                c.execute("DELETE FROM ai_heat WHERE camera_id=? AND bucket<=?", (int(key), cur))
            elif src == "zh":
                c.execute("DELETE FROM zone_history WHERE ts<? OR (ts=? AND id<=?)", (cur[0], cur[0], cur[1]))
            elif src == "kw":
                c.execute("DELETE FROM kw_events WHERE ts<? OR (ts=? AND id<=?)", (cur[0], cur[0], cur[1]))


# ---------------------------------------------------------------- emisor
class Sender:
    """Envía en segundo plano cada `backup_minutes`, a demanda ("Enviar ahora") y con reintento exponencial."""

    def __init__(self, db, poster=http_request, sleep=time.sleep, clock=time.time):
        self.db, self.post, self.sleep, self.clock = db, poster, sleep, clock
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop_flag = threading.Event()
        self.thread = None
        self.fails = 0
        self.next_at = self.clock() + 15
        self.running = False

    # ---- configuración
    def config(self):
        cfg = self.db.settings_get()
        cfg["api_key"] = self.db.api_key_get()
        cfg["configured"] = bool(cfg["server_host"] and cfg["api_key"])
        return cfg

    def status(self) -> dict:
        cfg = self.db.settings_get()
        st = {"state": "inactivo", "last_attempt": None, "last_success": None, "last_error": "", "sent": 0,
              "duplicates": 0, "rejected": 0, "last_rejected": []}
        st.update(self.db.ingest_state_get("status", {}))
        configured = bool(cfg["server_host"] and self.db.api_key_get())
        if not configured:
            st["state"] = "inactivo"
        elif self.running:
            st["state"] = "enviando"
        st["configured"] = configured
        st["next_attempt"] = self.next_at if configured else None
        cursors = self.db.ingest_state_get("cursors", {})
        st["pending"] = pending_estimate(self.db, cursors, cfg["send_keywords"], self.clock()) if configured else 0
        return st

    def _save_status(self, **upd):
        st = self.db.ingest_state_get("status", {})
        st.update(upd)
        self.db.ingest_state_set("status", st)

    def reset_cursors(self):
        """Cambió el servidor o la API Key: se reenvía lo retenido (el servidor deduplica). Las palabras no
        retroceden: solo se envían desde este momento."""
        self.db.ingest_state_set("cursors", {"kw": [self.clock(), 0]} if self.db.settings_get()["send_keywords"] else {})

    def keywords_changed(self, enabled: bool):
        """Autorización de palabras: al activarla se envía solo lo posterior; al apagarla se descarta el cursor
        (lo registrado mientras estuvo apagada nunca se envía)."""
        cur = self.db.ingest_state_get("cursors", {})
        if enabled:
            cur["kw"] = [self.clock(), 0]
        else:
            cur.pop("kw", None)
        self.db.ingest_state_set("cursors", cur)

    # ---- un ciclo de envío
    def run_once(self) -> dict:
        if not self.lock.acquire(blocking=False):
            return self.status()
        self.running = True
        try:
            cfg = self.config()
            if not cfg["configured"]:
                return self.status()
            now = self.clock()
            self._save_status(last_attempt=now)
            ok, err = self._drain(cfg)
            if ok:
                self.fails = 0
                self.next_at = self.clock() + cfg["backup_minutes"] * 60
                self._save_status(state="ok", last_success=self.clock(), last_error="")
            else:
                # Sin conexión o error del servidor: no se insiste. Los eventos se acumulan en el equipo y se envían
                # todos juntos en la siguiente actualización programada.
                self.fails += 1
                self.next_at = self.clock() + cfg["backup_minutes"] * 60
                self._save_status(state="error", last_error=err[:300])
        finally:
            self.running = False
            self.lock.release()
        return self.status()

    def _drain(self, cfg):
        url = base_url(cfg) + "/v1/ingest"
        cursors = self.db.ingest_state_get("cursors", {})
        if cfg["send_keywords"] and "kw" not in cursors:      # palabras: solo desde que se autorizó (cursor fijo, no móvil)
            cursors["kw"] = [self.clock(), 0]
            self.db.ingest_state_set("cursors", cursors)
        caps = dict(CAPS)
        st = self.db.ingest_state_get("status", {})
        tot = {"sent": st.get("sent", 0), "duplicates": st.get("duplicates", 0), "rejected": st.get("rejected", 0)}
        rejected = list(st.get("last_rejected", []))
        for _ in range(MAX_BATCHES_PER_RUN):
            items = build_batch(self.db, cursors, cfg["send_keywords"], self.clock(), caps)
            if not items:
                break
            body = json.dumps({"schema_version": SCHEMA_VERSION, "agent_version": __version__, "sent_at": int(self.clock()),
                               "events": [i["event"] for i in items]}, separators=(",", ":")).encode()
            if len(body) > MAX_BODY:                       # solicitud demasiado grande: lotes más chicos
                if min(caps.values()) <= 1:
                    return False, "Un evento supera el tamaño máximo permitido."
                caps = {k: max(1, v // 2) for k, v in caps.items()}
                continue
            try:
                code, resp = self.post("POST", url, cfg["api_key"], body)
            except IngestNetworkError as e:
                return False, f"Sin conexión con el servidor: {e}"
            if code == 401:
                return False, "El servidor rechazó la API Key (inválida, revocada o negocio desactivado)."
            if code == 413:
                if min(caps.values()) <= 1:
                    return False, "El servidor rechazó el tamaño de la solicitud (413) incluso con un solo evento."
                caps = {k: max(1, v // 2) for k, v in caps.items()}
                continue
            if code == 429:
                return False, "El servidor limitó la frecuencia (429); se reintentará con espera."
            if code != 200 or not isinstance(resp, dict) or not isinstance(resp.get("results"), list):
                detail = resp.get("error") if isinstance(resp, dict) else str(resp)[:100]
                return False, f"Respuesta inesperada del servidor ({code}): {detail}"
            results = resp["results"]
            if len(results) != len(items):
                return False, "El servidor respondió con un número distinto de resultados."
            done, blocked = {}, set()
            for it, res in zip(items, results):
                src = it["src"]
                status = res.get("status") if isinstance(res, dict) else None
                if status == "accepted":
                    tot["sent"] += 1
                elif status == "duplicate":
                    tot["duplicates"] += 1
                elif status == "rejected" and SERVER_ERR not in str(res.get("reason", "")):
                    tot["rejected"] += 1             # error de validación: reintentar no sirve; se registra y se sigue
                    rejected = (rejected + [{"event_id": it["event"]["event_id"], "type": it["event"]["type"],
                                             "reason": str(res.get("reason", ""))[:200]}])[-5:]
                else:
                    blocked.add(src)                 # error al guardar u otro estado: este y los siguientes de la fuente se reintentan
                if src not in blocked:
                    done[src] = it["cur"]
            advance(cursors, done)
            self.db.ingest_state_set("cursors", cursors)
            if cfg["delete_after_send"]:
                purge_sent(self.db, done)
            self._save_status(**tot, last_rejected=rejected)
            if blocked:
                return False, "El servidor no pudo guardar algunos eventos; se reintentarán."
            self.sleep(MIN_GAP)                            # el siguiente ciclo termina cuando no queda nada pendiente
        return True, ""

    # ---- prueba de conexión (no envía datos del local)
    def test(self, cfg=None) -> dict:
        cfg = cfg or self.config()
        if not cfg.get("server_host"):
            return {"ok": False, "message": "Falta la dirección del servidor.", "steps": []}
        steps = []
        base = base_url(cfg)
        try:
            code, _ = self.post("GET", base + "/healthz", "", None, 10)
            steps.append({"name": "Servidor alcanzable", "ok": code == 200, "detail": f"/healthz respondió {code}"})
        except IngestNetworkError as e:
            return {"ok": False, "message": f"No se pudo conectar con el servidor: {e}",
                    "steps": [{"name": "Servidor alcanzable", "ok": False, "detail": str(e)}]}
        if not cfg.get("api_key"):
            return {"ok": False, "message": "Falta la API Key.", "steps": steps}
        try:   # lote vacío: no crea datos; 401 = token malo, 400 = token aceptado y sobre vacío rechazado (esperado)
            body = json.dumps({"schema_version": SCHEMA_VERSION, "agent_version": __version__, "events": []}).encode()
            code, resp = self.post("POST", base + "/v1/ingest", cfg["api_key"], body, 15)
        except IngestNetworkError as e:
            steps.append({"name": "API Key", "ok": False, "detail": str(e)})
            return {"ok": False, "message": f"Falló la comprobación de la API Key: {e}", "steps": steps}
        if code == 401:
            steps.append({"name": "API Key", "ok": False, "detail": "rechazada (401)"})
            return {"ok": False, "message": "El servidor rechazó la API Key (inválida, revocada o negocio desactivado).", "steps": steps}
        ok = code in (200, 400)
        steps.append({"name": "API Key", "ok": ok, "detail": "aceptada" if ok else f"respuesta inesperada ({code})"})
        return {"ok": all(s["ok"] for s in steps), "steps": steps,
                "message": "Conexión correcta." if all(s["ok"] for s in steps) else "El servidor respondió algo inesperado."}

    # ---- hilo
    def kick(self, delay=3.0):
        """Adelanta el próximo envío (p. ej. al cambiar la configuración)."""
        self.next_at = min(self.next_at, self.clock() + delay)
        self.wake.set()

    def reschedule(self, minutes: int):
        """Cambió el intervalo: el próximo envío cuenta desde el último correcto."""
        if self.fails == 0:
            base = (self.db.ingest_state_get("status", {}) or {}).get("last_success") or self.clock()
            self.next_at = max(self.clock() + 3, base + minutes * 60)
            self.wake.set()

    def send_now(self):
        self.next_at = self.clock()
        self.wake.set()

    def _loop(self):
        while not self.stop_flag.is_set():
            self.wake.wait(5)
            self.wake.clear()
            if self.stop_flag.is_set():
                break
            if self.clock() >= self.next_at:
                try:
                    self.run_once()
                except Exception as e:                    # el hilo nunca debe morir
                    self.next_at = self.clock() + 60
                    self._save_status(state="error", last_error=f"Error interno: {type(e).__name__}")

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name="ingest", daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_flag.set()
        self.wake.set()
