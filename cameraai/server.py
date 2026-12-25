"""Backend web: API autenticada + archivos estáticos del visor.

Seguridad: login obligatorio (cookie HttpOnly SameSite=Strict), cabecera anti-CSRF en
operaciones que modifican, credenciales de cámaras solo en el servidor, IP validadas
(solo red privada), límite de intentos de login y registro de auditoría.
"""
import csv
import io
import json
import os
import time
from contextlib import asynccontextmanager
from threading import Lock
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import doctor as doctor_mod
from . import discovery as discovery_mod
from . import gateway as gw_mod
from .db import Database
from .ingest import Sender, http_request
from . import settings as st_mod
from .netutil import mask_url
from .paths import web_dir
from .ai import zones as zonelib
from .ptz import ptz_move, ptz_stop
from .service import describe_camera, source_url

COOKIE = "cameraai_session"
LOGIN_WINDOW, LOGIN_MAX = 300, 5


# ------------------------------------------------------------------ modelos
class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class CameraIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    ip: str = Field(max_length=45)
    brand: str = "hikvision"
    kind: str = "camara"
    http_port: int | None = None
    rtsp_port: int | None = None
    onvif_port: int | None = None
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256)
    rtsp_url: str = Field(default="", max_length=300)
    force: bool = False


class CameraEdit(BaseModel):
    """Edición parcial: lo no enviado se conserva. Usuario/clave vacíos = conservar los guardados."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    ip: Optional[str] = Field(default=None, max_length=45)
    brand: Optional[str] = None
    kind: Optional[str] = None
    http_port: Optional[int] = None
    rtsp_port: Optional[int] = None
    onvif_port: Optional[int] = None
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=256)
    rtsp_url: str = Field(default="", max_length=300)
    force: bool = False


class Offer(BaseModel):
    sdp: str = Field(max_length=30000)


class PtzMove(BaseModel):
    pan: float = 0.0
    tilt: float = 0.0
    zoom: float = 0.0


class AiToggle(BaseModel):
    enabled: Optional[bool] = None
    demographics: Optional[bool] = None       # estimación aproximada de edad/género (opt-in)


class SettingsIn(BaseModel):
    site_name: Optional[str] = Field(default=None, max_length=200)
    server_host: Optional[str] = Field(default=None, max_length=300)
    backup_minutes: Optional[int] = None
    api_key: Optional[str] = Field(default=None, max_length=400)   # solo escritura: nunca se devuelve
    clear_api_key: bool = False
    server_https: Optional[bool] = None
    send_keywords: Optional[bool] = None
    timezone: Optional[str] = Field(default=None, max_length=80)
    delete_after_send: Optional[bool] = None


class KeywordsIn(BaseModel):
    enabled: Optional[bool] = None
    profanity: Optional[bool] = None          # lista básica de palabras mal sonantes
    words: Optional[list[str]] = None         # palabras o frases específicas (hasta 50)


class ZoneIn(BaseModel):
    id: Optional[int] = None                  # zona existente: se actualiza y conserva su historial
    name: str = Field(min_length=1, max_length=40)
    kind: Literal["count", "ignore"]
    points: list[tuple[float, float]] = Field(min_length=3, max_length=60)
    gender: bool = False                      # estimar sexo (aprox.) dentro de la zona
    age: bool = False                         # estimar rango de edad (aprox.) dentro de la zona
    store: bool = True                        # guardar historial de la zona
    interval: int = Field(default=zonelib.DEFAULT_INTERVAL, ge=zonelib.MIN_INTERVAL, le=zonelib.MAX_INTERVAL)
    color: Optional[str] = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")   # color para identificar la zona

    @field_validator("name")
    @classmethod
    def clean_name(cls, v):
        v = " ".join(v.split())
        if not v or any(ord(ch) < 32 for ch in v):
            raise ValueError("nombre inválido")
        return v

    @field_validator("points")
    @classmethod
    def check_points(cls, pts):
        if any(not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) for x, y in pts):
            raise ValueError("los puntos deben estar entre 0 y 1")
        if zonelib.polygon_area(pts) < zonelib.MIN_AREA:
            raise ValueError("la zona es demasiado pequeña")
        return pts


class ZonesIn(BaseModel):
    zones: list[ZoneIn] = Field(max_length=zonelib.MAX_ZONES)


class DiscoverIn(BaseModel):
    scan: bool = True
    ws: bool = True


def create_app(db: Database = None, gateway: gw_mod.Gateway = None, start_gateway=True, start_ingest=None,
               ingest_poster=None) -> FastAPI:
    db = db or Database()
    sender = Sender(db, poster=ingest_poster or http_request)
    start_ingest = start_gateway if start_ingest is None else start_ingest
    gateway = gateway or gw_mod.Gateway(external=os.environ.get("CAMERAAI_EXTERNAL_GO2RTC") == "1")
    registered = set()
    reg_lock = Lock()
    attempts = {}
    last_discovery = {"result": None, "ts": 0}

    def ensure_streams(cam_id: int, force=False):
        cam = db.get_camera(cam_id)
        if not cam:
            return
        user, pwd = db.camera_credentials(cam_id)
        with reg_lock:
            for quality in ("main", "sub"):
                name = gw_mod.stream_name(cam_id, quality)
                if name in registered and not force:
                    continue
                src = gw_mod.go2rtc_source(source_url(cam, user, pwd, quality),
                                           cam["audio_codec"], cam["video_codec"] or "h264")
                gateway.set_stream(name, src)
                registered.add(name)

    def drop_streams(cam_id: int):
        with reg_lock:
            for quality in ("main", "sub"):
                name = gw_mod.stream_name(cam_id, quality)
                registered.discard(name)
                try:
                    gateway.delete_stream(name)
                except Exception:
                    pass

    @asynccontextmanager
    async def lifespan(app):
        if start_gateway:
            gateway.start()
            for cam in db.list_cameras():
                try:
                    ensure_streams(cam["id"], force=True)
                except Exception:
                    pass
        if start_ingest:
            sender.start()
        yield
        if start_ingest:
            sender.stop()
        if start_gateway:
            gateway.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db, app.state.gateway, app.state.sender = db, gateway, sender

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def security(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-cameraai") != "1":
            return JSONResponse({"detail": "Falta cabecera anti-CSRF"}, status_code=403)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def user_dep(request: Request):
        user = db.session_user(request.cookies.get(COOKIE, ""))
        if not user:
            raise HTTPException(401, "Sesión requerida")
        return user

    def camera_dep(cam_id: int, user=Depends(user_dep)):
        cam = db.get_camera(cam_id)
        if not cam:
            raise HTTPException(404, "Cámara no encontrada")
        return cam

    # ------------------------------------------------------------ sesión
    @app.get("/api/state")
    def state(request: Request):
        user = db.session_user(request.cookies.get(COOKIE, ""))
        return {"setup_needed": db.user_count() == 0,
                "user": {"username": user["username"], "role": user["role"]} if user else None,
                "site_name": db.settings_get()["site_name"] if user else "",
                "timezone": db.settings_get()["timezone"] if user else ""}

    @app.post("/api/setup")
    def setup(c: Credentials, response: Response):
        if db.user_count() > 0:
            raise HTTPException(409, "Ya existe un administrador")
        try:
            uid = db.create_user(c.username, c.password, "admin")
        except ValueError as e:
            raise HTTPException(422, str(e))
        db.log(c.username, "setup")
        response.set_cookie(COOKIE, db.create_session(uid), httponly=True, samesite="strict", max_age=43200)
        return {"ok": True}

    @app.post("/api/login")
    def login(c: Credentials, request: Request, response: Response):
        key = (request.client.host if request.client else "?", c.username.lower())
        now = time.time()
        recent = [t for t in attempts.get(key, []) if now - t < LOGIN_WINDOW]
        if len(recent) >= LOGIN_MAX:
            raise HTTPException(429, "Demasiados intentos; espere unos minutos")
        user = db.authenticate(c.username, c.password)
        if not user:
            attempts[key] = recent + [now]
            db.log(c.username, "login_fallido")
            raise HTTPException(401, "Usuario o contraseña incorrectos")
        attempts.pop(key, None)
        db.log(user["username"], "login")
        response.set_cookie(COOKIE, db.create_session(user["id"]), httponly=True,
                            samesite="strict", max_age=43200)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        tok = request.cookies.get(COOKIE, "")
        if tok:
            db.delete_session(tok)
        response.delete_cookie(COOKIE)
        return {"ok": True}

    # ------------------------------------------------------------ cámaras
    @app.get("/api/cameras")
    def list_cameras(user=Depends(user_dep)):
        return db.list_cameras()

    @app.post("/api/cameras")
    def add_camera(c: CameraIn, user=Depends(user_dep)):
        try:
            info = describe_camera(c.ip, c.brand, c.kind, c.http_port, c.rtsp_port, c.onvif_port,
                                   c.username, c.password, c.rtsp_url)
        except ValueError as e:
            raise HTTPException(422, str(e))
        cols = info["columns"]
        if cols["verdict"] == "ROJO" and not c.force:
            raise HTTPException(422, f"La cámara no responde ({cols['notes']}). Use «forzar» para guardarla igual.")
        for other in db.list_cameras():
            if (other["ip"], other["rtsp_port"], other["main_path"]) == (cols["ip"], cols["rtsp_port"], cols["main_path"]):
                raise HTTPException(409, "Esa cámara ya está registrada")
        cam_id = db.add_camera(name=c.name.strip(), username=c.username, password=c.password, **cols)
        db.log(user["username"], "camara_agregada", cam_id, f'{cols["ip"]} {cols["verdict"]}')
        if cols["verdict"] != "ROJO":
            try:
                ensure_streams(cam_id)
            except Exception as e:
                db.update_camera(cam_id, notes=mask_url(f"gateway: {e}"))
        return db.get_camera(cam_id)

    @app.put("/api/cameras/{cam_id}")
    def edit_camera(c: CameraEdit, cam=Depends(camera_dep), user=Depends(user_dep)):
        changed = []
        name = c.name.strip() if c.name is not None else None
        if name is not None and not name:
            raise HTTPException(422, "El nombre no puede estar vacío")
        if name is not None and name != cam["name"]:
            changed.append("nombre")
        conn = {k: getattr(c, k) for k in ("ip", "brand", "kind", "http_port", "rtsp_port", "onvif_port")}
        conn_changed = [k for k, v in conn.items() if v is not None and v != cam[k]]
        if c.username or c.password:
            conn_changed.append("credenciales")
        if c.rtsp_url:
            conn_changed.append("rtsp_url")
        cols, creds = {}, {}
        if conn_changed:                       # cambió algo de conexión: se vuelve a probar la cámara
            old_u, old_p = db.camera_credentials(cam["id"])
            u = c.username if c.username else old_u
            p = c.password if c.password else old_p
            m = {k: (v if v is not None else cam[k]) for k, v in conn.items()}
            try:
                info = describe_camera(m["ip"], m["brand"], m["kind"], m["http_port"], m["rtsp_port"], m["onvif_port"],
                                       u, p, c.rtsp_url)
            except ValueError as e:
                raise HTTPException(422, str(e))
            cols = info["columns"]
            if cols["verdict"] == "ROJO" and not c.force:
                raise HTTPException(422, f"La cámara no responde ({cols['notes']}). Use «forzar» para guardarla igual.")
            for other in db.list_cameras():
                if other["id"] != cam["id"] and (other["ip"], other["rtsp_port"], other["main_path"]) == (
                        cols["ip"], cols["rtsp_port"], cols["main_path"]):
                    raise HTTPException(409, "Otra cámara ya usa esa dirección")
            if c.username:
                creds["user_enc"] = db.box.encrypt(c.username)
            if c.password:
                creds["pass_enc"] = db.box.encrypt(c.password)
            changed += conn_changed
        fields = {**cols, **creds}
        if name is not None:
            fields["name"] = name
        if fields:
            db.update_camera(cam["id"], **fields)
        if conn_changed:                       # los streams del gateway se rehacen con la nueva fuente
            drop_streams(cam["id"])
            if cols["verdict"] != "ROJO":
                try:
                    ensure_streams(cam["id"])
                except Exception as e:
                    db.update_camera(cam["id"], notes=mask_url(f"gateway: {e}"))
        if changed:
            db.log(user["username"], "camara_editada", cam["id"], ", ".join(changed))
        return db.get_camera(cam["id"])

    @app.delete("/api/cameras/{cam_id}")
    def delete_camera(cam=Depends(camera_dep), user=Depends(user_dep)):
        drop_streams(cam["id"])
        db.delete_camera(cam["id"])
        db.log(user["username"], "camara_eliminada", cam["id"], cam["ip"])
        return {"ok": True}

    @app.post("/api/cameras/{cam_id}/test")
    def retest(cam=Depends(camera_dep), user=Depends(user_dep)):
        u, p = db.camera_credentials(cam["id"])
        try:
            info = describe_camera(cam["ip"], cam["brand"], cam["kind"], cam["http_port"],
                                   cam["rtsp_port"], cam["onvif_port"], u, p)
        except ValueError as e:
            raise HTTPException(422, str(e))
        c = info["columns"]
        db.update_camera(cam["id"], verdict=c["verdict"], notes=c["notes"], model=c["model"],
                         audio_codec=c["audio_codec"], video_codec=c["video_codec"],
                         width=c["width"], height=c["height"])
        return db.get_camera(cam["id"])

    # ------------------------------------------------------------ descubrimiento
    @app.post("/api/discover")
    def discover(body: DiscoverIn, user=Depends(user_dep)):
        result = discovery_mod.discover(scan=body.scan, ws=body.ws)
        known = {(c["ip"]) for c in db.list_cameras()}
        for d in result["devices"]:
            d["registered"] = d["ip"] in known
        last_discovery.update(result=result, ts=time.time())
        db.log(user["username"], "descubrimiento", None, f'{len(result["devices"])} equipos')
        return result

    @app.get("/api/discover/report.csv")
    def discovery_report(user=Depends(user_dep)):
        """Informe exportable para reuniones de venta (T-030): sin credenciales."""
        res = last_discovery["result"] or {"devices": [], "networks": []}
        cams = {c["ip"]: c for c in db.list_cameras()}
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["ip", "estado_descubrimiento", "puertos_abiertos", "onvif", "rtsp", "marca_probable",
                    "nombre", "registrada", "semaforo", "modelo", "video", "audio", "observaciones"])
        for d in res["devices"]:
            c = cams.get(d["ip"])
            w.writerow([d["ip"], d["state"], " ".join(map(str, d["open_ports"])),
                        d["onvif_port"] or "", d["rtsp_port"] or "", d["brand_hint"], d["name"],
                        "si" if c else "no",
                        c["verdict"] if c else "PENDIENTE DE CREDENCIALES",
                        c["model"] if c else d["hardware"],
                        f'{c["video_codec"]} {c["width"]}x{c["height"]}' if c and c["width"] else "",
                        c["audio_codec"] if c else "", c["notes"] if c else ""])
        return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="descubrimiento.csv"'})

    # ------------------------------------------------------------ video
    @app.post("/api/cameras/{cam_id}/webrtc")
    def webrtc(offer: Offer, quality: str = "main", cam=Depends(camera_dep), user=Depends(user_dep)):
        if quality not in ("main", "sub"):
            raise HTTPException(422, "Calidad no válida")
        name = gw_mod.stream_name(cam["id"], quality)
        try:
            ensure_streams(cam["id"])
            answer = gateway.webrtc_offer(name, offer.sdp)
        except Exception as e:
            with reg_lock:
                registered.discard(name)
            raise HTTPException(502, mask_url(f"No se pudo iniciar el video: {e}"))
        db.log(user["username"], "ver_camara", cam["id"], quality)
        return {"sdp": answer}

    @app.get("/api/cameras/{cam_id}/snapshot")
    def snapshot(quality: str = "main", cam=Depends(camera_dep), user=Depends(user_dep)):
        if quality not in ("main", "sub"):
            raise HTTPException(422, "Calidad no válida")
        try:
            ensure_streams(cam["id"])
            jpg = gateway.frame_jpeg(gw_mod.stream_name(cam["id"], quality))
        except Exception as e:
            raise HTTPException(502, mask_url(f"No se pudo capturar: {e}"))
        db.log(user["username"], "captura", cam["id"], quality)
        fname = f'camara{cam["id"]}_{st_mod.fmt_ts(time.time(), db.settings_get()["timezone"], "%Y%m%d_%H%M%S")}.jpg'
        return Response(jpg, media_type="image/jpeg",
                        headers={"Content-Disposition": f'inline; filename="{fname}"'})

    @app.get("/api/cameras/{cam_id}/info")
    def info(cam=Depends(camera_dep), user=Depends(user_dep)):
        data = gateway.stream_info(gw_mod.stream_name(cam["id"], "main"))
        return {"camera": cam, "consumers": len(data.get("consumers") or []),
                "local_rtsp": gw_mod.local_rtsp_url(cam["id"], "sub")}

    # ------------------------------------------------------------ PTZ
    @app.get("/api/cameras/{cam_id}/ptz")
    def ptz_caps(cam=Depends(camera_dep), user=Depends(user_dep)):
        return {"supported": bool(cam["ptz_path"])}

    def _ptz_args(cam):
        if not cam["ptz_path"]:
            raise HTTPException(409, "Esta cámara no tiene PTZ")
        u, p = db.camera_credentials(cam["id"])
        return cam["ip"], cam["onvif_port"], cam["ptz_path"], cam["ptz_profile"], u, p

    @app.post("/api/cameras/{cam_id}/ptz/move")
    def ptz_move_ep(m: PtzMove, cam=Depends(camera_dep), user=Depends(user_dep)):
        ok = ptz_move(*_ptz_args(cam), pan=m.pan, tilt=m.tilt, zoom=m.zoom)
        db.log(user["username"], "ptz", cam["id"])
        return {"ok": ok}

    @app.post("/api/cameras/{cam_id}/ptz/stop")
    def ptz_stop_ep(cam=Depends(camera_dep), user=Depends(user_dep)):
        return {"ok": ptz_stop(*_ptz_args(cam))}

    # ------------------------------------------------------------ IA
    @app.get("/api/cameras/{cam_id}/ai")
    def ai_state(cam=Depends(camera_dep), user=Depends(user_dep)):
        from .ai import demographics
        return {"enabled": bool(cam["ai_enabled"]), "demographics": bool(cam["ai_demo"]),
                "demographics_available": demographics.available(), "latest": db.ai_latest(cam["id"])}

    @app.post("/api/cameras/{cam_id}/ai")
    def ai_toggle(t: AiToggle, cam=Depends(camera_dep), user=Depends(user_dep)):
        from .ai import demographics
        if t.demographics and not demographics.available():
            raise HTTPException(409, "Faltan los modelos de edad/género. Ejecute: python tools/fetch_models.py demografia")
        changes = {}
        if t.enabled is not None:
            changes["ai_enabled"] = 1 if t.enabled else 0
        if t.demographics is not None:
            changes["ai_demo"] = 1 if t.demographics else 0
        if changes:
            db.update_camera(cam["id"], **changes)
        if t.enabled:
            try:
                ensure_streams(cam["id"])
            except Exception as e:
                raise HTTPException(502, mask_url(str(e)))
        if t.enabled is not None:
            db.log(user["username"], "ia_on" if t.enabled else "ia_off", cam["id"])
        if t.demographics is not None:
            db.log(user["username"], "demografia_on" if t.demographics else "demografia_off", cam["id"])
        return {"enabled": bool(changes.get("ai_enabled", cam["ai_enabled"])),
                "demographics": bool(changes.get("ai_demo", cam["ai_demo"]))}

    # ------------------------------------------------------------ palabras en el audio (POC, opt-in)
    def _kw_state(cam):
        from .ai import keywords as kwlib
        cfg = cam["kw_config"]
        return {"available": kwlib.available(), "enabled": bool(cam["kw_enabled"]), "status": db.kw_status_get(cam["id"]),
                "profanity": bool(cfg.get("profanity")), "words": cfg.get("words", []), "profanity_list": list(kwlib.PROFANITY)}

    @app.get("/api/cameras/{cam_id}/keywords")
    def kw_state(minutes: int = 60, cam=Depends(camera_dep), user=Depends(user_dep)):
        minutes = min(max(minutes, 1), st_mod.RETENTION_MINUTES)
        return {**_kw_state(cam), "minutes": minutes, "counts": db.kw_counts(cam["id"], minutes),
                "recent": db.kw_events_get(cam["id"], minutes, 20)}

    @app.post("/api/cameras/{cam_id}/keywords")
    def kw_set(t: KeywordsIn, cam=Depends(camera_dep), user=Depends(user_dep)):
        from .ai import keywords as kwlib
        cfg = dict(cam["kw_config"])
        changes = {}
        if t.enabled and not kwlib.available():
            raise HTTPException(409, "Faltan vosk o el modelo de voz. Ejecute: python tools/fetch_models.py voz")
        if t.profanity is not None:
            cfg["profanity"] = bool(t.profanity)
        if t.words is not None:
            try:
                cfg["words"] = kwlib.clean_words(t.words)
            except ValueError as e:
                raise HTTPException(422, str(e))
        if t.profanity is not None or t.words is not None:
            changes["kw_config"] = json.dumps(cfg)
        if t.enabled is not None:
            changes["kw_enabled"] = 1 if t.enabled else 0
        if t.enabled and not (cfg.get("profanity") or cfg.get("words")):
            raise HTTPException(422, "Elija al menos una palabra o active la lista de palabras mal sonantes.")
        if changes:
            db.update_camera(cam["id"], **changes)
        if t.enabled:
            try:
                ensure_streams(cam["id"])
            except Exception as e:
                raise HTTPException(502, mask_url(str(e)))
        if t.enabled is not None:
            db.log(user["username"], "palabras_on" if t.enabled else "palabras_off", cam["id"])
        if t.profanity is not None or t.words is not None:
            db.log(user["username"], "palabras_config", cam["id"], f"{len(cfg.get('words', []))} palabras, lista básica={'sí' if cfg.get('profanity') else 'no'}")
        return _kw_state(db.get_camera(cam["id"]))

    @app.get("/api/cameras/{cam_id}/keywords/events.csv")
    def kw_events_csv(minutes: int = 960, cam=Depends(camera_dep), user=Depends(user_dep)):
        rows = db.kw_events_get(cam["id"], min(max(minutes, 1), st_mod.RETENTION_MINUTES), 100000)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["fecha_hora_utc", "fecha_hora_local", "palabra", "categoria", "confianza"])
        tzn = db.settings_get()["timezone"]
        safe = lambda t: ("'" + t) if t[:1] in ("=", "+", "-", "@") else t
        for r in reversed(rows):
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r["ts"])), st_mod.fmt_ts(r["ts"], tzn),
                        safe(r["word"]), r["cat"], r["conf"]])
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="palabras_detectadas.csv"'})

    @app.get("/api/cameras/{cam_id}/ai/demographics")
    def ai_demographics_history(minutes: int = 60, cam=Depends(camera_dep), user=Depends(user_dep)):
        """Conteos agregados por género y rango de edad (muestras cada ~10 s). Sin datos por persona."""
        return db.ai_demo_history(cam["id"], min(max(minutes, 1), st_mod.RETENTION_MINUTES))

    @app.get("/api/cameras/{cam_id}/zones")
    def zones_get(cam=Depends(camera_dep), user=Depends(user_dep)):
        return db.zones_get(cam["id"])

    @app.put("/api/cameras/{cam_id}/zones")
    def zones_put(body: ZonesIn, cam=Depends(camera_dep), user=Depends(user_dep)):
        """Reemplaza todas las zonas de la cámara (coordenadas normalizadas 0-1 del fotograma)."""
        from .ai import demographics
        if any(z.kind == "count" and (z.gender or z.age) for z in body.zones) and not demographics.available():
            raise HTTPException(409, "Faltan los modelos de edad/género. Ejecute: python tools/fetch_models.py demografia")
        res = db.zones_replace(cam["id"], [
            {"id": z.id, "name": z.name, "kind": z.kind, "points": [list(p) for p in z.points],
             "gender": z.gender and z.kind == "count", "age": z.age and z.kind == "count",
             "store": z.store and z.kind == "count", "interval": z.interval,
             "color": z.color.lower() if z.color else None} for z in body.zones])
        feats = sum(1 for z in res if z["gender"] or z["age"])
        db.log(user["username"], "zonas_guardadas", cam["id"], f"{len(res)} zonas, {feats} con sexo/edad")
        return res

    def _zone_of(cam_id: int, zone_id: int):
        z = next((z for z in db.zones_get(cam_id) if z["id"] == zone_id), None)
        if not z:
            raise HTTPException(404, "Zona no encontrada")
        return z

    @app.get("/api/cameras/{cam_id}/zones/{zone_id}/history")
    def zone_history(zone_id: int, minutes: int = 60, cam=Depends(camera_dep), user=Depends(user_dep)):
        """Historial de la zona con su desglose completo (promedios de ocupación por registro).
        Los periodos largos se unen en ≤300 puntos; `summary` resume todo el periodo."""
        z = _zone_of(cam["id"], zone_id)
        minutes = min(max(minutes, 1), st_mod.RETENTION_MINUTES)
        rows = db.zone_history_get(cam["id"], zone_id, minutes)
        return {"zone": z, "minutes": minutes, "records": len(rows),
                "summary": zonelib.merge_records([r["data"] for r in rows]),
                "points": zonelib.downsample(rows)}

    @app.get("/api/cameras/{cam_id}/zones/{zone_id}/history.csv")
    def zone_history_csv(zone_id: int, minutes: int = 960, cam=Depends(camera_dep), user=Depends(user_dep)):
        z = _zone_of(cam["id"], zone_id)
        minutes = min(max(minutes, 1), st_mod.RETENTION_MINUTES)
        rows = db.zone_history_get(cam["id"], zone_id, minutes)
        cols = {f: sorted({k for r in rows for k in r["data"].get(f, {})}) for f in ("gender", "age", "cross")}
        tzn = db.settings_get()["timezone"]
        head = ["fecha_hora_utc", "fecha_hora_local", "zona", "intervalo_s", "muestras", "ventana_s", "promedio", "minimo", "maximo"]
        head += [f"sexo_{k}" for k in cols["gender"]] + [f"edad_{k}" for k in cols["age"]] + [f"sexo_edad_{k}" for k in cols["cross"]]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(head)
        safe = lambda t: ("'" + t) if t[:1] in ("=", "+", "-", "@") else t          # anti inyección de fórmulas
        for r in rows:
            d = r["data"]
            line = [time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r["ts"])), st_mod.fmt_ts(r["ts"], tzn), safe(r["zone_name"]), r["interval"],
                    d.get("samples"), d.get("window"), d.get("avg"), d.get("min"), d.get("max")]
            line += [d.get("gender", {}).get(k, "") for k in cols["gender"]]
            line += [d.get("age", {}).get(k, "") for k in cols["age"]]
            line += [d.get("cross", {}).get(k, "") for k in cols["cross"]]
            w.writerow(line)
        name = "".join(ch if ch.isalnum() else "_" for ch in z["name"]) or "zona"
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="historial_{name}.csv"'})

    @app.get("/api/cameras/{cam_id}/heatmap")
    def heatmap(minutes: int = 60, cam=Depends(camera_dep), user=Depends(user_dep)):
        """Personas-segundo por celda de una cuadrícula cols x rows (lista plana). Sin imágenes."""
        minutes = min(max(minutes, 1), st_mod.RETENTION_MINUTES)
        cells = db.heat_get(cam["id"], minutes)
        return {"cols": zonelib.HEAT_COLS, "rows": zonelib.HEAT_ROWS, "minutes": minutes,
                "max": max(cells), "total": round(sum(cells), 1), "cells": cells}

    @app.delete("/api/cameras/{cam_id}/heatmap")
    def heatmap_clear(cam=Depends(camera_dep), user=Depends(user_dep)):
        db.heat_clear(cam["id"])
        db.log(user["username"], "mapa_calor_borrado", cam["id"])
        return {"ok": True}

    @app.get("/api/cameras/{cam_id}/ai/history")
    def ai_history(minutes: int = 60, cam=Depends(camera_dep), user=Depends(user_dep)):
        return db.ai_history(cam["id"], min(max(minutes, 1), st_mod.RETENTION_MINUTES))

    # ------------------------------------------------------------ ajustes de la instalación
    def settings_public():
        return {**db.settings_get(), "api_key_set": bool(db.api_key_get())}      # la API Key nunca se devuelve

    @app.get("/api/settings")
    def settings_get(user=Depends(user_dep)):
        return settings_public()

    @app.put("/api/settings")
    def settings_put(t: SettingsIn, user=Depends(user_dep)):
        from . import settings as st
        if user["role"] != "admin":
            raise HTTPException(403, "Solo un administrador puede cambiar los ajustes.")
        if t.api_key and t.clear_api_key:
            raise HTTPException(422, "Indique una API Key nueva o quítela, no ambas cosas.")
        before, key_before = db.settings_get(), db.api_key_get()
        new, key = {}, None
        try:
            if t.site_name is not None:
                new["site_name"] = st.clean_site_name(t.site_name)
            if t.server_host is not None:
                host, url_https = st.split_server_url(t.server_host)      # acepta URL pegada: el esquema fija HTTPS
                new["server_host"] = st.clean_server_host(host)
                if url_https is not None:
                    t.server_https = url_https
            if t.backup_minutes is not None:
                new["backup_minutes"] = st.clean_backup_minutes(t.backup_minutes)
            if t.server_https is not None:
                new["server_https"] = bool(t.server_https)
            if t.send_keywords is not None:
                new["send_keywords"] = bool(t.send_keywords)
            if t.delete_after_send is not None:
                new["delete_after_send"] = bool(t.delete_after_send)
            if t.timezone is not None:
                new["timezone"] = st.clean_timezone(t.timezone)
            if t.api_key:
                key = st.clean_api_key(t.api_key)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if new:
            db.settings_set(new)
        if key:
            db.api_key_set(key)
        elif t.clear_api_key:
            db.api_key_clear()
        after, key_after = db.settings_get(), db.api_key_get()
        detail = [f"{k}={v}" for k, v in new.items() if before.get(k) != v]
        if key_after != key_before:
            detail.append("api_key=" + ("configurada" if key_after else "quitada"))         # nunca el valor
        if detail:
            db.log(user["username"], "ajustes", None, ", ".join(detail))
        # efectos sobre el emisor
        if after["server_host"] != before["server_host"] or key_after != key_before:
            sender.reset_cursors()                  # otro servidor o negocio: se reenvía lo retenido (se deduplica)
        if after["send_keywords"] != before["send_keywords"]:
            sender.keywords_changed(after["send_keywords"])
        if after["server_host"] and key_after and (
                after["server_host"] != before["server_host"] or key_after != key_before
                or after["server_https"] != before["server_https"]):
            sender.kick()
        elif after["backup_minutes"] != before["backup_minutes"]:
            sender.reschedule(after["backup_minutes"])
        return settings_public()

    @app.get("/api/timezones")
    def timezones(user=Depends(user_dep)):
        from . import settings as st
        sysmin = st.utc_offset_min("")
        return {"system": {"name": st.system_timezone_label(), "offset_min": sysmin}, "zones": st.list_timezones()}

    # ------------------------------------------------------------ envío de eventos al servidor
    @app.get("/api/ingest/status")
    def ingest_status(user=Depends(user_dep)):
        return sender.status()

    @app.post("/api/ingest/test")
    def ingest_test(user=Depends(user_dep)):
        if user["role"] != "admin":
            raise HTTPException(403, "Solo un administrador puede probar la conexión.")
        res = sender.test()
        db.log(user["username"], "ingesta_prueba", None, "ok" if res["ok"] else "falló")
        return res

    @app.post("/api/ingest/send-now")
    def ingest_send_now(user=Depends(user_dep)):
        if user["role"] != "admin":
            raise HTTPException(403, "Solo un administrador puede forzar el envío.")
        if not sender.config()["configured"]:
            raise HTTPException(409, "Configure primero la dirección del servidor y la API Key.")
        sender.send_now()
        db.log(user["username"], "ingesta_enviar_ahora")
        return {"queued": True}

    @app.get("/api/doctor")
    def doctor(user=Depends(user_dep)):
        return doctor_mod.run()

    # ------------------------------------------------------------ estáticos
    app.mount("/static", StaticFiles(directory=str(web_dir())), name="static")

    @app.get("/")
    def index():
        return FileResponse(web_dir() / "index.html")

    return app
