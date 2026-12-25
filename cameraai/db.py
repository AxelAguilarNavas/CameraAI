"""Almacenamiento SQLite: usuarios (con rol), sesiones, cámaras (credenciales cifradas),
resultados de IA y registro de auditoría. Una conexión por operación (seguro entre hilos
y entre procesos: el backend y el proceso de IA comparten el mismo archivo en modo WAL)."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager

from .paths import data_dir
from .secrets_store import SecretBox

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'admin', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cameras(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, ip TEXT NOT NULL, brand TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'camara', http_port INTEGER, rtsp_port INTEGER, onvif_port INTEGER,
  user_enc TEXT NOT NULL DEFAULT '', pass_enc TEXT NOT NULL DEFAULT '',
  main_path TEXT NOT NULL DEFAULT '', sub_path TEXT NOT NULL DEFAULT '',
  audio_codec TEXT NOT NULL DEFAULT '', video_codec TEXT NOT NULL DEFAULT '',
  width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
  ptz_path TEXT NOT NULL DEFAULT '', ptz_profile TEXT NOT NULL DEFAULT '',
  verdict TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  ai_enabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ai_latest(
  camera_id INTEGER PRIMARY KEY, ts REAL NOT NULL, count INTEGER NOT NULL,
  boxes TEXT NOT NULL, fps REAL NOT NULL DEFAULT 0, model TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS zones(
  id INTEGER PRIMARY KEY, camera_id INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
  points TEXT NOT NULL, created_at REAL NOT NULL, config TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS zones_cam_idx ON zones(camera_id);
CREATE TABLE IF NOT EXISTS zone_history(
  id INTEGER PRIMARY KEY, camera_id INTEGER NOT NULL, zone_id INTEGER NOT NULL, zone_name TEXT NOT NULL,
  ts REAL NOT NULL, interval INTEGER NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS zone_history_idx ON zone_history(camera_id, zone_id, ts);
CREATE INDEX IF NOT EXISTS zone_history_ts ON zone_history(ts);
CREATE TABLE IF NOT EXISTS ai_heat(camera_id INTEGER NOT NULL, bucket INTEGER NOT NULL, cells TEXT NOT NULL,
  PRIMARY KEY(camera_id, bucket));
CREATE TABLE IF NOT EXISTS ai_demo_history(camera_id INTEGER NOT NULL, ts REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ai_demo_history_idx ON ai_demo_history(camera_id, ts);
CREATE TABLE IF NOT EXISTS ai_history(camera_id INTEGER NOT NULL, ts REAL NOT NULL, count INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ai_history_idx ON ai_history(camera_id, ts);
CREATE TABLE IF NOT EXISTS kw_events(
  id INTEGER PRIMARY KEY, camera_id INTEGER NOT NULL, ts REAL NOT NULL, word TEXT NOT NULL, cat TEXT NOT NULL, conf REAL);
CREATE INDEX IF NOT EXISTS kw_events_idx ON kw_events(camera_id, ts);
CREATE TABLE IF NOT EXISTS kw_status(camera_id INTEGER PRIMARY KEY, ts REAL NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ingest_state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, username TEXT, action TEXT NOT NULL,
  camera_id INTEGER, detail TEXT);
"""

SESSION_TTL = 12 * 3600
PUBLIC_CAMERA_FIELDS = (
    "id", "name", "ip", "brand", "kind", "http_port", "rtsp_port", "onvif_port", "main_path",
    "sub_path", "audio_codec", "video_codec", "width", "height", "ptz_path", "ptz_profile", "verdict",
    "model", "notes", "ai_enabled", "ai_demo", "kw_enabled", "kw_config", "created_at")


def _public(r):
    d = {k: r[k] for k in PUBLIC_CAMERA_FIELDS}
    try:
        d["kw_config"] = json.loads(d["kw_config"] or "{}")
    except ValueError:
        d["kw_config"] = {}
    return d


# ---------------------------------------------------------------- contraseñas
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 2 ** 14, 8, 1
    h = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r),
                              p=int(p), dklen=32)
        return hmac.compare_digest(calc, bytes.fromhex(h))
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


from .settings import RETENTION_SECONDS, UNSENT_SECONDS

class Database:
    def __init__(self, path=None, box: SecretBox = None):
        self.path = str(path or (data_dir() / "cameraai.db"))
        self.box = box or SecretBox()
        with self._conn() as c:
            c.executescript(SCHEMA)
            self._migrate(c)

    @staticmethod
    def _migrate(c):
        """Columnas añadidas después de la primera versión (bases de datos existentes)."""
        def cols(t):
            return {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
        if "ai_demo" not in cols("cameras"):          # estimación de edad/género: apagada por defecto
            c.execute("ALTER TABLE cameras ADD COLUMN ai_demo INTEGER NOT NULL DEFAULT 0")
        if "kw_enabled" not in cols("cameras"):       # detección de palabras en audio: apagada por defecto
            c.execute("ALTER TABLE cameras ADD COLUMN kw_enabled INTEGER NOT NULL DEFAULT 0")
            c.execute("ALTER TABLE cameras ADD COLUMN kw_config TEXT NOT NULL DEFAULT '{}'")
        if "config" not in cols("zones"):             # funciones por zona (sexo, edad, historial)
            c.execute("ALTER TABLE zones ADD COLUMN config TEXT NOT NULL DEFAULT '{}'")
        if "zone_counts" not in cols("ai_latest"):
            c.execute("ALTER TABLE ai_latest ADD COLUMN zone_counts TEXT NOT NULL DEFAULT '{}'")
        if "demo" not in cols("ai_latest"):
            c.execute("ALTER TABLE ai_latest ADD COLUMN demo TEXT NOT NULL DEFAULT '[]'")
        if c.execute("PRAGMA user_version").fetchone()[0] < 1:   # v1: rangos de edad fijos de 20 años
            # Los rangos antiguos (<25, 25-34…) no se pueden reconvertir: se descarta solo la parte de edad
            # (age/cross) del historial por zona y el resumen por cámara; conteos y sexo se conservan.
            for r in c.execute("SELECT id,data FROM zone_history WHERE data LIKE '%\"age\"%' OR data LIKE '%\"cross\"%'").fetchall():
                d = json.loads(r["data"])
                d.pop("age", None)
                d.pop("cross", None)
                c.execute("UPDATE zone_history SET data=? WHERE id=?", (json.dumps(d), r["id"]))
            c.execute("DELETE FROM ai_demo_history")
            c.execute("PRAGMA user_version=1")

    @contextmanager
    def _conn(self):
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=10000")
        try:
            yield c
        finally:
            c.close()

    # ---------------------------------------------------------------- usuarios
    def user_count(self) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def create_user(self, username: str, password: str, role="admin") -> int:
        if len(password) < 10:
            raise ValueError("La contraseña debe tener al menos 10 caracteres")
        if not username.strip() or len(username) > 64:
            raise ValueError("Usuario inválido")
        with self._conn() as c:
            cur = c.execute("INSERT INTO users(username,pw_hash,role,created_at) VALUES(?,?,?,?)",
                            (username.strip(), hash_password(password), role, time.time()))
            return cur.lastrowid

    def authenticate(self, username: str, password: str):
        with self._conn() as c:
            row = c.execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        # Verificación aun si no existe, para no revelar usuarios por tiempo de respuesta.
        stored = row["pw_hash"] if row else hash_password("x" * 12)
        ok = verify_password(password, stored)
        return dict(row) if (row and ok) else None

    def create_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        with self._conn() as c:
            c.execute("DELETE FROM sessions WHERE expires_at<?", (time.time(),))
            c.execute("INSERT INTO sessions VALUES(?,?,?)",
                      (_token_hash(token), user_id, time.time() + SESSION_TTL))
        return token

    def session_user(self, token: str):
        if not token:
            return None
        with self._conn() as c:
            row = c.execute(
                "SELECT u.id,u.username,u.role FROM sessions s JOIN users u ON u.id=s.user_id "
                "WHERE s.token_hash=? AND s.expires_at>?", (_token_hash(token), time.time())).fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str):
        with self._conn() as c:
            c.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))

    # ---------------------------------------------------------------- cámaras
    def add_camera(self, **f) -> int:
        user, pwd = f.pop("username", ""), f.pop("password", "")
        cols = dict(f)
        cols["user_enc"] = self.box.encrypt(user) if user else ""
        cols["pass_enc"] = self.box.encrypt(pwd) if pwd else ""
        cols["created_at"] = time.time()
        names = ",".join(cols)
        with self._conn() as c:
            cur = c.execute(f"INSERT INTO cameras({names}) VALUES({','.join('?' * len(cols))})",
                            list(cols.values()))
            return cur.lastrowid

    def update_camera(self, cam_id: int, **f):
        if not f:
            return
        with self._conn() as c:
            c.execute(f"UPDATE cameras SET {','.join(k + '=?' for k in f)} WHERE id=?",
                      list(f.values()) + [cam_id])

    def list_cameras(self):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM cameras ORDER BY id").fetchall()
        return [_public(r) for r in rows]

    def get_camera(self, cam_id: int):
        with self._conn() as c:
            r = c.execute("SELECT * FROM cameras WHERE id=?", (cam_id,)).fetchone()
        return _public(r) if r else None

    def camera_credentials(self, cam_id: int):
        """Solo uso interno del servidor. Nunca se envía al navegador."""
        with self._conn() as c:
            r = c.execute("SELECT user_enc,pass_enc FROM cameras WHERE id=?", (cam_id,)).fetchone()
        if not r:
            return "", ""
        return (self.box.decrypt(r["user_enc"]) if r["user_enc"] else "",
                self.box.decrypt(r["pass_enc"]) if r["pass_enc"] else "")

    def delete_camera(self, cam_id: int):
        with self._conn() as c:
            for t in ("cameras", "ai_latest", "ai_history", "ai_demo_history", "zones", "ai_heat", "zone_history", "kw_events", "kw_status"):
                col = "id" if t == "cameras" else "camera_id"
                c.execute(f"DELETE FROM {t} WHERE {col}=?", (cam_id,))

    # ---------------------------------------------------------------- IA
    def ai_latest(self, cam_id: int):
        with self._conn() as c:
            r = c.execute("SELECT * FROM ai_latest WHERE camera_id=?", (cam_id,)).fetchone()
        if not r:
            return None
        return {"ts": r["ts"], "count": r["count"], "boxes": json.loads(r["boxes"]),
                "demo": json.loads(r["demo"]), "zones": json.loads(r["zone_counts"]), "fps": r["fps"], "model": r["model"], "age": round(time.time() - r["ts"], 1)}

    def ai_history(self, cam_id: int, minutes=60):
        with self._conn() as c:
            rows = c.execute("SELECT ts,count FROM ai_history WHERE camera_id=? AND ts>? ORDER BY ts",
                             (cam_id, time.time() - minutes * 60)).fetchall()
        return [{"ts": r["ts"], "count": r["count"]} for r in rows]

    def ai_write(self, cam_id: int, count: int, boxes: list, fps: float, model: str, history=False,
                 demo=None, demo_summary=None, zone_counts=None):
        """demo: atributos transitorios por persona (solo el último instante; no se acumulan).
        demo_summary: conteos agregados por género y rango de edad (sin datos por persona)."""
        now = time.time()
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO ai_latest(camera_id,ts,count,boxes,fps,model,demo,zone_counts) VALUES(?,?,?,?,?,?,?,?)",
                      (cam_id, now, count, json.dumps(boxes), fps, model, json.dumps(demo or []),
                       json.dumps(zone_counts or {})))
            if history:
                c.execute("INSERT INTO ai_history VALUES(?,?,?)", (cam_id, now, count))
                for (cid,) in c.execute("SELECT DISTINCT camera_id FROM ai_history").fetchall():
                    c.execute("DELETE FROM ai_history WHERE camera_id=? AND ts<?", (cid, self._cutoff(c, now, "count", cid)))
                if demo_summary is not None:
                    c.execute("INSERT INTO ai_demo_history VALUES(?,?,?)", (cam_id, now, json.dumps(demo_summary)))
                c.execute("DELETE FROM ai_demo_history WHERE ts<?", (now - RETENTION_SECONDS,))

    def _cutoff(self, c, now: float, src: str, cam_id: int = None) -> float:
        """Hasta qué instante se purga una fuente. Normal: 16 h. Con envío al servidor configurado, lo que aún no se
        envió (posterior al cursor) se conserva mientras no haya conexión, hasta 7 días como máximo; lo ya
        enviado sigue purgándose a las 16 h."""
        cutoff = now - RETENTION_SECONDS
        try:
            host = c.execute("SELECT value FROM settings WHERE key='server_host'").fetchone()
            key = c.execute("SELECT 1 FROM settings WHERE key='api_key_enc'").fetchone()
            if not key or not host or not json.loads(host["value"]):
                return cutoff
            r = c.execute("SELECT value FROM ingest_state WHERE key='cursors'").fetchone()
            cur = json.loads(r["value"]) if r else {}
            if src in ("count", "heat"):
                last = float(cur.get(src, {}).get(str(cam_id), 0))
            elif src == "kw":
                kws = c.execute("SELECT value FROM settings WHERE key='send_keywords'").fetchone()
                if not kws or not json.loads(kws["value"]):
                    return cutoff                       # palabras no autorizadas: nunca se envían, no se retienen más
                last = float((cur.get("kw") or [now])[0])
            else:
                last = float((cur.get(src) or [0])[0])
        except Exception:
            return cutoff
        return min(cutoff, max(last, now - UNSENT_SECONDS))

    def ai_demo_history(self, cam_id: int, minutes=60):
        with self._conn() as c:
            rows = c.execute("SELECT ts,data FROM ai_demo_history WHERE camera_id=? AND ts>? ORDER BY ts",
                             (cam_id, time.time() - minutes * 60)).fetchall()
        return [{"ts": r["ts"], "resumen": json.loads(r["data"])} for r in rows]

    # ---------------------------------------------------------------- palabras en audio (solo eventos)
    KW_KEEP = RETENTION_SECONDS

    def kw_event_add(self, cam_id: int, word: str, cat: str, conf: float, ts=None):
        now = ts or time.time()
        with self._conn() as c:
            c.execute("INSERT INTO kw_events(camera_id,ts,word,cat,conf) VALUES(?,?,?,?,?)", (cam_id, now, word, cat, conf))
            c.execute("DELETE FROM kw_events WHERE ts<?", (self._cutoff(c, now, "kw"),))

    def kw_status_set(self, cam_id: int, state: str):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO kw_status(camera_id,ts,state) VALUES(?,?,?)", (cam_id, time.time(), state))

    def kw_status_get(self, cam_id: int):
        with self._conn() as c:
            r = c.execute("SELECT ts,state FROM kw_status WHERE camera_id=?", (cam_id,)).fetchone()
        if not r or time.time() - r["ts"] > 20:
            return "inactivo"
        return r["state"]

    def kw_events_get(self, cam_id: int, minutes: int, limit=500):
        with self._conn() as c:
            rows = c.execute("SELECT ts,word,cat,conf FROM kw_events WHERE camera_id=? AND ts>? ORDER BY ts DESC LIMIT ?",
                             (cam_id, time.time() - minutes * 60, limit)).fetchall()
        return [{"ts": r["ts"], "word": r["word"], "cat": r["cat"], "conf": r["conf"]} for r in rows]

    def kw_counts(self, cam_id: int, minutes: int):
        with self._conn() as c:
            rows = c.execute("SELECT word,cat,COUNT(*) n FROM kw_events WHERE camera_id=? AND ts>? GROUP BY word,cat ORDER BY n DESC",
                             (cam_id, time.time() - minutes * 60)).fetchall()
        return [{"word": r["word"], "cat": r["cat"], "n": r["n"]} for r in rows]

    # ---------------------------------------------------------------- zonas y mapa de calor
    @staticmethod
    def _zone_row(r):
        cfg = json.loads(r["config"] or "{}")
        count = r["kind"] == "count"
        return {"id": r["id"], "name": r["name"], "kind": r["kind"], "points": json.loads(r["points"]),
                "gender": bool(cfg.get("gender")) and count, "age": bool(cfg.get("age")) and count,
                "store": bool(cfg.get("store", True)) and count,
                "interval": int(cfg.get("interval", 60)), "color": cfg.get("color")}

    def zones_get(self, cam_id: int):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM zones WHERE camera_id=? ORDER BY id", (cam_id,)).fetchall()
        return [self._zone_row(r) for r in rows]

    def zones_replace(self, cam_id: int, zones: list):
        """Reemplaza las zonas de la cámara en una sola transacción. Una zona con `id` existente se
        actualiza (conserva su historial); las nuevas se insertan; las ausentes se borran junto con su historial."""
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            have = {r["id"] for r in c.execute("SELECT id FROM zones WHERE camera_id=?", (cam_id,))}
            keep = set()
            for z in zones:
                cfg = json.dumps({"gender": z.get("gender", False), "age": z.get("age", False),
                                  "store": z.get("store", True), "interval": z.get("interval", 60),
                                  "color": z.get("color")})
                zid = z.get("id")
                if zid in have and zid not in keep:
                    c.execute("UPDATE zones SET name=?,kind=?,points=?,config=? WHERE id=? AND camera_id=?",
                              (z["name"], z["kind"], json.dumps(z["points"]), cfg, zid, cam_id))
                    keep.add(zid)
                else:
                    cur = c.execute("INSERT INTO zones(camera_id,name,kind,points,created_at,config) VALUES(?,?,?,?,?,?)",
                                    (cam_id, z["name"], z["kind"], json.dumps(z["points"]), time.time(), cfg))
                    keep.add(cur.lastrowid)
            for zid in have - keep:
                c.execute("DELETE FROM zones WHERE id=?", (zid,))
                c.execute("DELETE FROM zone_history WHERE camera_id=? AND zone_id=?", (cam_id, zid))
            c.execute("COMMIT")
        return self.zones_get(cam_id)

    ZONE_HISTORY_KEEP = RETENTION_SECONDS

    def zone_history_add(self, cam_id: int, zone_id: int, name: str, interval: int, data: dict, ts=None):
        now = ts or time.time()
        with self._conn() as c:
            c.execute("INSERT INTO zone_history(camera_id,zone_id,zone_name,ts,interval,data) VALUES(?,?,?,?,?,?)",
                      (cam_id, zone_id, name, now, interval, json.dumps(data)))
            c.execute("DELETE FROM zone_history WHERE ts<?", (self._cutoff(c, now, "zh"),))

    def zone_history_get(self, cam_id: int, zone_id: int, minutes: int, limit=200000):
        with self._conn() as c:
            rows = c.execute("SELECT ts,interval,zone_name,data FROM zone_history WHERE camera_id=? AND zone_id=? AND ts>? "
                             "ORDER BY ts LIMIT ?", (cam_id, zone_id, time.time() - minutes * 60, limit)).fetchall()
        return [{"ts": r["ts"], "interval": r["interval"], "zone_name": r["zone_name"], "data": json.loads(r["data"])}
                for r in rows]

    HEAT_BUCKET = 600                 # segundos por cubeta (10 min)
    HEAT_KEEP = RETENTION_SECONDS

    def heat_add(self, cam_id: int, cells: dict):
        if not cells:
            return
        now = time.time()
        bucket = int(now // self.HEAT_BUCKET * self.HEAT_BUCKET)
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute("SELECT cells FROM ai_heat WHERE camera_id=? AND bucket=?", (cam_id, bucket)).fetchone()
            cur = json.loads(r["cells"]) if r else {}
            for k, v in cells.items():
                cur[k] = round(cur.get(k, 0.0) + v, 3)
            c.execute("INSERT OR REPLACE INTO ai_heat VALUES(?,?,?)", (cam_id, bucket, json.dumps(cur)))
            for (cid,) in c.execute("SELECT DISTINCT camera_id FROM ai_heat").fetchall():
                c.execute("DELETE FROM ai_heat WHERE camera_id=? AND bucket<?", (cid, self._cutoff(c, now, "heat", cid)))
            c.execute("COMMIT")

    def heat_get(self, cam_id: int, minutes: int):
        """Suma de personas-segundo por celda en la ventana. Devuelve lista plana cols*rows."""
        from .ai.zones import HEAT_COLS, HEAT_ROWS
        since = time.time() - minutes * 60
        with self._conn() as c:
            rows = c.execute("SELECT cells FROM ai_heat WHERE camera_id=? AND bucket>=?",
                             (cam_id, int(since // self.HEAT_BUCKET * self.HEAT_BUCKET))).fetchall()
        grid = [0.0] * (HEAT_COLS * HEAT_ROWS)
        for r in rows:
            for k, v in json.loads(r["cells"]).items():
                grid[int(k)] += v
        return [round(v, 2) for v in grid]

    def heat_clear(self, cam_id: int):
        with self._conn() as c:
            c.execute("DELETE FROM ai_heat WHERE camera_id=?", (cam_id,))

    # ---------------------------------------------------------------- ajustes de la instalación
    def settings_get(self) -> dict:
        from .settings import BACKUP_MAX, DEFAULTS
        with self._conn() as c:
            rows = {r["key"]: json.loads(r["value"]) for r in c.execute("SELECT key,value FROM settings")}
        out = {k: rows.get(k, v) for k, v in DEFAULTS.items()}
        out["backup_minutes"] = min(int(out["backup_minutes"]), BACKUP_MAX)       # valores antiguos (hasta 24 h) se recortan a la retención
        return out

    def settings_set(self, values: dict):
        with self._conn() as c:
            for k, v in values.items():
                c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, json.dumps(v)))

    # API Key del servidor de ingesta: cifrada con la clave maestra; solo uso interno (nunca va al navegador)
    def api_key_set(self, key: str):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('api_key_enc',?)", (json.dumps(self.box.encrypt(key)),))

    def api_key_get(self) -> str:
        with self._conn() as c:
            r = c.execute("SELECT value FROM settings WHERE key='api_key_enc'").fetchone()
        try:
            return self.box.decrypt(json.loads(r["value"])) if r else ""
        except Exception:
            return ""

    def api_key_clear(self):
        with self._conn() as c:
            c.execute("DELETE FROM settings WHERE key='api_key_enc'")

    # estado persistente del emisor (cursores, resultado del último envío)
    def ingest_state_get(self, key: str, default=None):
        with self._conn() as c:
            r = c.execute("SELECT value FROM ingest_state WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def ingest_state_set(self, key: str, value):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO ingest_state(key,value) VALUES(?,?)", (key, json.dumps(value)))

    # ---------------------------------------------------------------- auditoría
    def log(self, username, action, camera_id=None, detail=""):
        with self._conn() as c:
            c.execute("INSERT INTO audit(ts,username,action,camera_id,detail) VALUES(?,?,?,?,?)",
                      (time.time(), username, action, camera_id, detail[:300]))
