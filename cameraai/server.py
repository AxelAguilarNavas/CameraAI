"""Backend web: API autenticada + archivos estáticos del visor.

Seguridad: login obligatorio (cookie HttpOnly SameSite=Strict), cabecera anti-CSRF en
operaciones que modifican, credenciales de cámaras solo en el servidor, IP validadas
(solo red privada), límite de intentos de login y registro de auditoría.
"""
import base64
import csv
import io
import json
import os
import random
import re
import secrets
import threading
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
from . import webcams as webcams_mod
from .stays_sync import flush_stays
from .db import Database
from . import consent as consent_mod
from .ingest import Sender, http_request
from .staff_api import StaffApiError, StaffClient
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
    device: str = Field(default="", max_length=200)      # solo webcams: identificador del dispositivo (kind="webcam")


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
    model: Optional[Literal["nano", "s"]] = None   # modelo de detección de personas de esta cámara


class RecogToggle(BaseModel):
    enabled: bool
    acknowledged: bool = False        # el administrador confirmó el aviso/consentimiento (obligatorio para activar)


class RecogConfigIn(BaseModel):
    similarity: Optional[float] = None
    margin: Optional[float] = None
    min_obs: Optional[int] = None
    reverify_s: Optional[float] = None
    contradict_n: Optional[int] = None
    check_every_s: Optional[float] = None
    min_face_px: Optional[int] = None
    min_face_score: Optional[float] = None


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
    recog: bool = False                       # reconocer empleados inscritos dentro de la zona (opt-in)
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
    recog_ack: bool = False           # el administrador confirmó el aviso/consentimiento del reconocimiento (zona con «Rostro»)


def detector_models_available() -> list:
    from .ai.detector import MODELS
    from .paths import model_path
    return [k for k, (name, _) in MODELS.items() if model_path(name).exists()]


EXTERNAL_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,200}\.[^@\s]{2,}$")
PHONE = re.compile(r"^[0-9+()\-. ]{5,40}$")
MAX_FRAMES, MAX_FRAME_B64 = 30, 1_400_000          # fotogramas por solicitud y tamaño máximo de cada uno (base64)


EMP_SYNC_TRIES = 3                                      # 1 intento + 2 reintentos
EMP_SYNC_MAX_WAIT = 20 * 60                             # espera aleatoria entre intentos: nunca más de 20 min
RECOG_SYNC_MINUTES = 15                                 # mientras haya reconocimiento activo, el equipo se sincroniza con el servidor cada tanto
EMP_SYNC_HOUR = 3                                       # sincronización diaria de empleados: 3:00 a.m.


class FramesIn(BaseModel):
    frames: list[str] = Field(min_length=1, max_length=MAX_FRAMES)


class EmployeeIn(FramesIn):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=40)
    external_id: Optional[str] = Field(default=None, max_length=64)    # vacío: lo genera CameraAI
    consent_accepted: bool = False                                     # lo marca la propia persona
    policy_version: str = Field(default="", max_length=60)


class EmployeeContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=40)


class DiscoverIn(BaseModel):
    scan: bool = True
    ws: bool = True


def create_app(db: Database = None, gateway: gw_mod.Gateway = None, start_gateway=True, start_ingest=None,
               ingest_poster=None, face_embedder=None) -> FastAPI:
    db = db or Database()
    sender = Sender(db, poster=ingest_poster or http_request)
    staff = StaffClient(ingest_poster or http_request)
    emp_lock = Lock()                                  # una operación de empleados a la vez (alta, baja, reintento)
    embedder_box = {"e": face_embedder}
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
        if cam["kind"] == "webcam":
            return ensure_webcam_streams(cam, force)
        user, pwd = db.camera_credentials(cam_id)
        with reg_lock:
            for quality in ("main", "sub"):
                name = gw_mod.stream_name(cam_id, quality)
                if name in registered and not force:
                    continue
                src = gw_mod.go2rtc_source(source_url(cam, user, pwd, quality),
                                           cam["audio_codec"], cam["video_codec"] or "h264")
                try:
                    gateway.delete_stream(name)          # evita que quede una fuente anterior (p. ej. de una webcam que tuvo ese id)
                except Exception:
                    pass
                gateway.set_stream(name, src)
                registered.add(name)

    def ensure_webcam_streams(cam: dict, force=False):
        """Una webcam admite un solo lector: el flujo principal abre el dispositivo y el secundario lo reutiliza."""
        main, sub = gw_mod.stream_name(cam["id"], "main"), gw_mod.stream_name(cam["id"], "sub")
        with reg_lock:
            if main in registered and not force:
                return
            plat = webcams_mod.system()
            dev = webcams_mod.resolve(cam["device"], webcams_mod.list_webcams(), plat)
            if not dev:
                raise RuntimeError("La webcam no está conectada o no hay permiso de cámara.")
            gateway.set_stream(main, webcams_mod.go2rtc_source(plat, dev, cam["width"] or 1280, cam["height"] or 720))
            gateway.set_stream(sub, gw_mod.local_rtsp_url(cam["id"], "main"))     # reutiliza el flujo ya abierto (un solo lector)
            registered.update((main, sub))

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
        wd_stop = threading.Event()
        if start_ingest:
            sender.start()

            def wd_loop():                              # avisa al servidor de las bajas pendientes cada 5 min
                while not wd_stop.wait(300):
                    try:
                        flush_withdrawals()
                    except Exception:
                        pass
            threading.Thread(target=wd_loop, name="bajas", daemon=True).start()

            def sync_loop():                            # sincronización diaria de empleados a las 3:00 (hora del negocio)
                while not wd_stop.wait(60):
                    try:
                        emp_sync_tick(time.time())
                    except Exception:
                        pass
            threading.Thread(target=sync_loop, name="sync-empleados", daemon=True).start()

            def stays_loop():                           # envía estancias cada minuto y sincroniza empleados cada 15 min mientras haya reconocimiento
                last_sync = 0.0
                while not wd_stop.wait(60):
                    try:
                        cfg = sender.config()
                        if not cfg["configured"] or not any(c["ai_recog"] for c in db.list_cameras()):
                            continue
                        if time.time() - last_sync >= RECOG_SYNC_MINUTES * 60:
                            last_sync = time.time()
                            try:
                                run_sync("automático")
                            except StaffApiError:
                                pass
                        flush_stays(db, ingest_poster or http_request, cfg)
                    except Exception:
                        pass
            threading.Thread(target=stays_loop, name="estancias", daemon=True).start()
        yield
        wd_stop.set()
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
        if c.kind == "webcam":
            return add_webcam(c, user)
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

    def add_webcam(c: CameraIn, user):
        if not c.device.strip():
            raise HTTPException(422, "Elija una webcam de la lista.")
        plat = webcams_mod.system()
        dev = webcams_mod.resolve(c.device.strip(), webcams_mod.list_webcams(), plat)
        if not dev and not c.force:
            raise HTTPException(422, "No se encontró esa webcam. Revise que esté conectada y que CameraAI tenga permiso de cámara.")
        if any(o["kind"] == "webcam" and o["device"] == c.device.strip() for o in db.list_cameras()):
            raise HTTPException(409, "Esa webcam ya está registrada")
        cam_id = db.add_camera(name=c.name.strip(), ip=webcams_mod.WEBCAM_IP, brand="generica", kind="webcam", http_port=None,
                               rtsp_port=None, onvif_port=None, main_path=c.device.strip(), sub_path=c.device.strip(),
                               device=c.device.strip(), audio_codec="", video_codec="h264", width=1280, height=720, ptz_path="",
                               ptz_profile="", verdict="VERDE" if dev else "ROJO", model="Webcam",
                               notes=webcams_mod.exclusive_note(plat), username="", password="")
        db.log(user["username"], "webcam_agregada", cam_id, c.device.strip()[:80])
        if dev:
            try:
                ensure_streams(cam_id)
            except Exception as e:
                db.update_camera(cam_id, notes=mask_url(f"gateway: {e}"))
        return db.get_camera(cam_id)

    @app.get("/api/webcams")
    def list_webcams_ep(user=Depends(user_dep)):
        plat = webcams_mod.system()
        have = {o["device"] for o in db.list_cameras() if o["kind"] == "webcam"}
        devs = webcams_mod.list_webcams()
        return {"platform": plat, "note": webcams_mod.exclusive_note(plat),
                "webcams": [{"name": d["name"], "device": d["device"], "registered": d["device"] in have} for d in devs]}

    @app.put("/api/cameras/{cam_id}")
    def edit_camera(c: CameraEdit, cam=Depends(camera_dep), user=Depends(user_dep)):
        changed = []
        if cam["kind"] == "webcam" and any(getattr(c, k) is not None for k in ("ip", "brand", "kind", "http_port", "rtsp_port", "onvif_port")):
            raise HTTPException(422, "Una webcam solo permite cambiar el nombre.")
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
        if cam["kind"] == "webcam":
            dev = webcams_mod.resolve(cam["device"], webcams_mod.list_webcams())
            db.update_camera(cam["id"], verdict="VERDE" if dev else "ROJO",
                             notes=webcams_mod.exclusive_note() if dev else "Webcam no encontrada o sin permiso de cámara.")
            if dev:
                try:
                    ensure_streams(cam["id"], force=True)
                except Exception as e:
                    db.update_camera(cam["id"], notes=mask_url(f"gateway: {e}"))
            return db.get_camera(cam["id"])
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
        if not cam["ptz_path"] or cam["kind"] == "webcam":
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
                "model": cam["ai_model"], "models_available": detector_models_available(),
                "demographics_available": demographics.available(), "latest": db.ai_latest(cam["id"])}

    @app.post("/api/cameras/{cam_id}/ai")
    def ai_toggle(t: AiToggle, cam=Depends(camera_dep), user=Depends(user_dep)):
        from .ai import demographics
        if t.demographics and not demographics.available():
            raise HTTPException(409, "Faltan los modelos de edad/género. Ejecute: python tools/fetch_models.py demografia")
        changes = {}
        if t.model is not None:
            if t.model not in detector_models_available():
                raise HTTPException(409, f"Falta el modelo {t.model}. Ejecute: python tools/fetch_models.py")
            changes["ai_model"] = t.model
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
        if t.model is not None:
            db.log(user["username"], "ia_modelo", cam["id"], t.model)
        if t.demographics is not None:
            db.log(user["username"], "demografia_on" if t.demographics else "demografia_off", cam["id"])
        return {"enabled": bool(changes.get("ai_enabled", cam["ai_enabled"])),
                "demographics": bool(changes.get("ai_demo", cam["ai_demo"])), "model": changes.get("ai_model", cam["ai_model"])}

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
        if any(z.kind == "count" and z.recog for z in body.zones):
            from .ai import faceid
            if not faceid.available():
                raise HTTPException(409, "Faltan los modelos de rostros. Ejecute: python tools/fetch_models.py rostros")
        want_recog = any(z.kind == "count" and z.recog for z in body.zones)
        if want_recog and not cam["ai_recog"]:     # «Rostro» en una zona enciende el reconocimiento de la cámara (con su consentimiento)
            if user.get("role") != "admin":
                raise HTTPException(403, "Solo un administrador puede activar el reconocimiento facial.")
            if not body.recog_ack:
                raise HTTPException(422, "Confirme el aviso/consentimiento para activar el reconocimiento facial.")
            if not cam["ai_enabled"]:
                raise HTTPException(409, "Active primero la IA de conteo en esta cámara (botón «IA»).")
            from .ai import faceid as _fid
            if not db.recog_gallery(_fid.MODEL, _fid.MODEL_VERSION):
                raise HTTPException(409, "No hay empleados inscritos todavía. Registre empleados primero.")
            try:
                ensure_streams(cam["id"])
            except Exception as e:
                raise HTTPException(502, mask_url(str(e)))
        res = db.zones_replace(cam["id"], [
            {"id": z.id, "name": z.name, "kind": z.kind, "points": [list(p) for p in z.points],
             "gender": z.gender and z.kind == "count", "age": z.age and z.kind == "count",
             "store": z.store and z.kind == "count", "recog": z.recog and z.kind == "count", "interval": z.interval,
             "color": z.color.lower() if z.color else None} for z in body.zones])
        if want_recog and not cam["ai_recog"]:
            db.update_camera(cam["id"], ai_recog=1)
            db.log(user["username"], "reconocimiento_on", cam["id"], f"desde zonas; aviso confirmado; política={consent_mod.POLICY_VERSION}")
        feats = sum(1 for z in res if z["gender"] or z["age"])
        db.log(user["username"], "zonas_guardadas", cam["id"], f"{len(res)} zonas, {feats} con sexo/edad, {sum(1 for z in res if z['recog'])} con rostro")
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

    # ------------------------------------------------------------ empleados (alta con consentimiento)
    def admin_dep(user=Depends(user_dep)):
        if user["role"] != "admin":
            raise HTTPException(403, "Solo un administrador puede gestionar empleados.")
        return user

    def embedder():
        from .ai import faceid
        if embedder_box["e"] is None:
            if not faceid.available():
                raise HTTPException(503, "Falta el modelo de rostros. Instálelo con: python tools/fetch_models.py rostros")
            embedder_box["e"] = faceid.FaceEmbedder()
        return embedder_box["e"]

    def decode_frames(frames: list):
        import cv2
        import numpy as np
        out = []
        for f in frames:
            if len(f) > MAX_FRAME_B64:
                out.append(None)
                continue
            try:
                raw = base64.b64decode(f.split(",", 1)[1] if f.startswith("data:") else f, validate=False)
                out.append(cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR))
            except Exception:
                out.append(None)
        return out

    def emp_public(e: dict, detail=False):
        keys = ("id", "external_id", "name", "status", "policy_version", "consent_at", "created_at", "created_by",
                "faces", "faces_pending", "last_error", "source")
        d = {k: e[k] for k in keys}
        if detail:
            d["email"], d["phone"] = e["email"], e["phone"]
        return d

    def staff_http(e: StaffApiError):
        code = 409 if str(e.code).startswith("409") else (503 if e.code == "sin_servidor" else 502)
        return HTTPException(code, str(e))

    def flush_withdrawals():
        """Avisa al servidor de las bajas ya aplicadas en el equipo. Devuelve cuántas quedan pendientes."""
        cfg = sender.config()
        if not cfg["configured"]:
            return len(db.withdrawals_pending())
        for w in db.withdrawals_pending():
            try:
                staff.withdraw(cfg, w["external_id"], delete=True)
                db.withdrawal_done(w["external_id"])
            except StaffApiError as e:
                if e.code == "404":                      # el servidor no la conoce: nada que avisar
                    db.withdrawal_done(w["external_id"])
                    continue
                db.withdrawal_failed(w["external_id"], str(e))
                if e.retry or e.code in ("401", "sin_servidor"):
                    break                                # sin servidor no tiene caso seguir con las demás
        return len(db.withdrawals_pending())

    def send_faces(cfg, emp_id: int, replace_first: bool = False) -> str:
        """Envía los vectores aún no enviados. Devuelve '' si todo salió bien o el motivo del fallo."""
        emp = db.employee_get(emp_id)
        for fid, model, ver, vec in db.employee_faces_unsent(emp_id):
            try:
                staff.add_face(cfg, emp["external_id"], model, ver, vec, replace=replace_first)
                replace_first = False
            except StaffApiError as e:
                db.employee_set_state(emp_id, "registrado", str(e))
                return str(e)
            db.employee_face_sent(fid)
        db.employee_set_state(emp_id, "inscrito", "")
        return ""

    @app.get("/api/employees")
    def employees_list(user=Depends(admin_dep)):
        from .ai import faceid
        cfg = sender.config()
        pending = flush_withdrawals() if cfg["configured"] and db.withdrawals_pending() else len(db.withdrawals_pending())
        return {"employees": [emp_public(e) for e in db.employee_list()], "consent": consent_mod.current(),
                "faces_available": embedder_box["e"] is not None or faceid.available(),
                "server_configured": cfg["configured"], "pending_withdrawals": pending,
                "last_sync": db.ingest_state_get("emp_sync_last")}

    @app.get("/api/employees/{emp_id}")
    def employee_get(emp_id: int, user=Depends(admin_dep)):
        e = db.employee_get(emp_id)
        if not e:
            raise HTTPException(404, "Empleado no encontrado")
        return emp_public(e, detail=True)

    @app.post("/api/employees/check")
    def employees_check(body: FramesIn, user=Depends(admin_dep)):
        """Revisa la calidad de la ráfaga sin guardar ni enviar nada (para repetir la captura si hace falta)."""
        from .ai import faceburst
        r = faceburst.process_burst(decode_frames(body.frames), embedder())
        return {"accepted": r["accepted"], "total": len(body.frames), "usable": r["usable"],
                "message": r["message"], "rejected": r["rejected"]}

    @app.post("/api/employees")
    def employees_create(body: EmployeeIn, user=Depends(admin_dep)):
        from .ai import faceburst, faceid
        name = " ".join(body.name.split())
        email, phone = body.email.strip(), body.phone.strip()
        if not name or any(ord(ch) < 32 for ch in name):
            raise HTTPException(422, "El nombre no es válido.")
        if email and not EMAIL.match(email):
            raise HTTPException(422, "El correo no es válido.")
        if phone and not PHONE.match(phone):
            raise HTTPException(422, "El teléfono no es válido.")
        if not body.consent_accepted or body.policy_version != consent_mod.POLICY_VERSION:
            raise HTTPException(422, "La persona debe aceptar el consentimiento vigente antes del registro.")
        ext = (body.external_id or "").strip() or "emp-" + secrets.token_hex(6)
        if not EXTERNAL_ID.match(ext):
            raise HTTPException(422, "El id solo admite letras, números, punto, guion y guion bajo (hasta 64).")
        cfg = sender.config()
        if not cfg["configured"]:
            raise HTTPException(409, "Configure primero el servidor y la API Key en Configuración: el alta se envía al servidor.")
        emb = embedder()
        with emp_lock:
            if db.employee_by_external(ext):
                raise HTTPException(409, "Ya existe un empleado con ese id en este equipo.")
            res = faceburst.process_burst(decode_frames(body.frames), emb)
            if not res["usable"]:
                raise HTTPException(422, res["message"])
            if any(w["external_id"] == ext for w in db.withdrawals_pending()):    # una baja anterior sin avisar: primero se avisa
                if flush_withdrawals() and any(w["external_id"] == ext for w in db.withdrawals_pending()):
                    raise HTTPException(503, "Hay una baja anterior con ese id que aún no se pudo avisar al servidor; reintente.")
            accepted_at = int(time.time())
            try:
                reg = staff.register(cfg, ext, name, email, phone, consent_mod.POLICY_VERSION, accepted_at)
            except StaffApiError as e:
                db.log(user["username"], "empleado_alta_fallida", None, f"{ext}: {e}")
                raise staff_http(e)
            emp_id = db.employee_create(ext, name, email, phone, "registrado", reg["person_id"], consent_mod.POLICY_VERSION,
                                        accepted_at, user["username"], res["vectors"], faceid.MODEL, faceid.MODEL_VERSION)
            err = send_faces(cfg, emp_id)
            db.log(user["username"], "empleado_alta", None,
                   f"{ext} consentimiento={consent_mod.POLICY_VERSION} vectores={res['accepted']}" + ("" if not err else " (faltan por enviar)"))
        return {"employee": emp_public(db.employee_get(emp_id)), "warning": err, "accepted": res["accepted"],
                "rejected": res["rejected"]}

    @app.put("/api/employees/{emp_id}")
    def employee_update(emp_id: int, body: EmployeeContactIn, user=Depends(admin_dep)):
        """Edita nombre/correo/teléfono. Primero se avisa al servidor (register es idempotente por external_id) y solo si
        lo acepta se guarda aquí: así ambos lados nunca quedan distintos. No toca rostros ni consentimiento."""
        name = " ".join(body.name.split())
        email, phone = body.email.strip(), body.phone.strip()
        if not name or any(ord(ch) < 32 for ch in name):
            raise HTTPException(422, "El nombre no es válido.")
        if email and not EMAIL.match(email):
            raise HTTPException(422, "El correo no es válido.")
        if phone and not PHONE.match(phone):
            raise HTTPException(422, "El teléfono no es válido.")
        cfg = sender.config()
        if not cfg["configured"]:
            raise HTTPException(409, "Configure primero el servidor y la API Key en Configuración: el cambio se envía al servidor.")
        with emp_lock:
            e = db.employee_get(emp_id)
            if not e:
                raise HTTPException(404, "Empleado no encontrado")
            if e["source"] == "servidor":
                raise HTTPException(409, "Este perfil viene del servidor (se inscribió en otro local): edítelo donde se inscribió.")
            if (name, email, phone) == (e["name"], e["email"] or "", e["phone"] or ""):
                return emp_public(e, detail=True)
            try:
                staff.register(cfg, e["external_id"], name, email, phone, e["policy_version"], e["consent_at"])
            except StaffApiError as x:
                db.log(user["username"], "empleado_edicion_fallida", None, f"{e['external_id']}: {x}")
                raise staff_http(x)
            db.employee_update_contact(emp_id, name, email, phone)
            db.log(user["username"], "empleado_edicion", None, e["external_id"])
        return emp_public(db.employee_get(emp_id), detail=True)

    @app.post("/api/employees/{emp_id}/retry")
    def employee_retry(emp_id: int, user=Depends(admin_dep)):
        cfg = sender.config()
        if not cfg["configured"]:
            raise HTTPException(409, "Configure primero el servidor y la API Key en Configuración.")
        with emp_lock:
            e = db.employee_get(emp_id)
            if not e:
                raise HTTPException(404, "Empleado no encontrado")
            err = send_faces(cfg, emp_id)
            db.log(user["username"], "empleado_reintento", None, f"{e['external_id']}: " + (err or "ok"))
        if err:
            raise HTTPException(502, err)
        return emp_public(db.employee_get(emp_id))

    @app.delete("/api/employees/{emp_id}")
    def employee_delete(emp_id: int, user=Depends(admin_dep)):
        """Baja: el equipo borra de inmediato el perfil y los vectores; luego avisa al servidor (con reintento)."""
        with emp_lock:
            cur = db.employee_get(emp_id)
            if cur and cur["source"] == "servidor":
                raise HTTPException(409, "Este perfil viene del servidor (se inscribió en otro local). La baja se hace donde se inscribió o en el portal; "
                                         "al desaparecer del servidor se quita de aquí en la próxima sincronización.")
            ext = db.employee_delete(emp_id)
            if ext is None:
                raise HTTPException(404, "Empleado no encontrado")
            db.log(user["username"], "empleado_baja", None, ext)
            pending = flush_withdrawals()
            notified = not any(w["external_id"] == ext for w in db.withdrawals_pending())
        return {"deleted": True, "server_notified": notified, "pending_withdrawals": pending}

    def srv_vectors(item) -> list:
        """Vectores válidos (mismo modelo y dimensión) de un empleado devuelto por el servidor."""
        from .ai import faceid
        out = []
        for f in (item.get("faces") or []):
            e = f.get("embedding") if isinstance(f, dict) else None
            if (isinstance(f, dict) and f.get("model") == faceid.MODEL and f.get("model_version") == faceid.MODEL_VERSION
                    and isinstance(e, list) and len(e) == faceid.DIMS
                    and all(isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) < 1e3 for x in e)):
                out.append([float(x) for x in e])
        return out

    def sig(vs) -> list:
        return sorted(tuple(round(float(x), 4) for x in v) for v in vs)

    def run_sync(actor: str) -> dict:
        """Sincronización completa con el servidor (manual o diaria). Lanza StaffApiError si el servidor no responde.
        El servidor es la fuente compartida entre locales: se importa el 100 % de sus empleados autorizados con sus
        vectores (para reconocerlos aquí); CameraAI sigue siendo la fuente de nombre/contacto de los que inscribe."""
        from .ai import faceid
        cfg = sender.config()
        if not cfg["configured"]:
            raise StaffApiError("Configure primero el servidor y la API Key en Configuración.", "sin_servidor")
        with emp_lock:
            flush_withdrawals()
            skip = {w["external_id"] for w in db.withdrawals_pending()}
            try:
                srv = staff.list_employees(cfg, faceid.MODEL, faceid.MODEL_VERSION)
            except StaffApiError as e:
                db.log(actor, "empleado_sync_fallida", None, str(e))
                db.ingest_state_set("emp_sync_last", {"ts": time.time(), "by": actor, "error": str(e)})
                raise
            policy = str(srv.get("policy_version") or "")[:60]
            gap, excl = srv.get("max_gap_seconds"), srv.get("excluded_zones")
            db.ingest_state_set("emp_policy", {      # lo que el reconocimiento en cámara debe respetar (Plan 2, T-066)
                "max_gap_seconds": gap if isinstance(gap, (int, float)) and not isinstance(gap, bool) and 10 <= gap <= 86400 else 300,
                "excluded_zones": [{"camera_id": z["camera_id"], "zone_id": z["zone_id"]} for z in (excl if isinstance(excl, list) else [])
                                   if isinstance(z, dict) and isinstance(z.get("camera_id"), int) and isinstance(z.get("zone_id"), int)][:500]})
            auth = {x["external_id"]: x for x in srv["employees"] if isinstance(x, dict) and isinstance(x.get("external_id"), str)}
            pend = {x["external_id"]: x for x in srv.get("pending_enrollment", []) if isinstance(x, dict) and isinstance(x.get("external_id"), str)}
            res = {"checked": 0, "ok": 0, "updated": [], "imported": [], "resent": [], "revoked": [], "removed": [], "failed": []}
            local = set()
            for e in db.employee_list():
                ext = e["external_id"]
                local.add(ext)
                if ext in skip:
                    continue
                res["checked"] += 1
                full = db.employee_get(e["id"])
                if ext in auth:
                    vs = srv_vectors(auth[ext])
                    if not vs:
                        res["failed"].append({"external_id": ext, "error": "El servidor tiene vectores de otro modelo; no se pueden usar aquí."})
                        continue
                    if full["status"] == "inscrito" and sig(vs) == sig(v for _, _, v in db.employee_faces_all(e["id"])):
                        res["ok"] += 1
                        continue
                    db.employee_faces_replace(e["id"], vs, faceid.MODEL, faceid.MODEL_VERSION)
                    db.employee_set_state(e["id"], "inscrito", "", person_id=auth[ext].get("person_id") if isinstance(auth[ext].get("person_id"), int) else None)
                    if e["source"] == "servidor" and policy:
                        db.employee_set_meta(e["id"], policy)
                    res["updated"].append(ext)
                elif ext in pend:
                    if full["faces"] == 0:
                        res["ok"] += 1                    # con consentimiento, sin captura todavía (en ninguno de los dos lados)
                        continue
                    db.employee_faces_mark_unsent(e["id"])           # solo aquí hay vectores: se envían
                    err = send_faces(cfg, e["id"])
                    (res["failed"].append({"external_id": ext, "error": err}) if err else res["resent"].append(ext))
                elif e["source"] == "servidor":           # importado y ya no existe allá: se quita de este equipo
                    db.employee_remove_local(e["id"])
                    db.log(actor, "empleado_sync_quitado", None, ext)
                    res["removed"].append(ext)
                elif full["status"] == "revocado":
                    res["ok"] += 1
                else:                                     # inscrito aquí y el servidor ya no lo autoriza: baja o revocación allá
                    db.employee_faces_delete(e["id"])
                    db.employee_set_state(e["id"], "revocado", "El servidor ya no lo tiene autorizado (baja o revocación).")
                    db.log(actor, "empleado_sync_revocado", None, ext)
                    res["revoked"].append(ext)
            now = time.time()
            for ext, item in {**pend, **auth}.items():    # el 100 % de los empleados del servidor que aún no están aquí
                if ext in local or ext in skip or not EXTERNAL_ID.match(ext):
                    continue
                person_id = item.get("person_id") if isinstance(item.get("person_id"), int) else None
                if ext in auth:
                    vs = srv_vectors(auth[ext])
                    if not vs:
                        res["failed"].append({"external_id": ext, "error": "El servidor tiene vectores de otro modelo; no se pueden usar aquí."})
                        continue
                    name = (pend.get(ext) or {}).get("name") or ext
                    db.employee_create(ext, " ".join(str(name).split())[:120] or ext, "", "", "inscrito", person_id, policy, 0,
                                       actor, vs, faceid.MODEL, faceid.MODEL_VERSION, sent=True, source="servidor")
                else:
                    name = " ".join(str(item.get("name") or ext).split())[:120] or ext
                    db.employee_create(ext, name, "", "", "pendiente", person_id, policy, 0, actor, [], faceid.MODEL,
                                       faceid.MODEL_VERSION, sent=True, source="servidor")
                res["imported"].append(ext)
            db.log(actor, "empleado_sync", None, f"revisados={res['checked']} importados={len(res['imported'])} "
                   f"actualizados={len(res['updated'])} reenviados={len(res['resent'])} revocados={len(res['revoked'])} "
                   f"quitados={len(res['removed'])} fallidos={len(res['failed'])}")
            db.ingest_state_set("emp_sync_last", {"ts": now, "by": actor, **{k: (len(v) if isinstance(v, list) else v) for k, v in res.items()}})
        return res

    sync_state = {"day": "", "attempts": 0, "next": 0.0, "last": 0.0}

    def emp_sync_tick(now: float) -> str:
        """Se llama cada minuto. A partir de las 3:00 (hora del negocio) intenta la sincronización diaria una vez; si el
        servidor falla, reintenta hasta 2 veces más, esperando entre cada intento un tiempo aleatorio de 30 s a 20 min.
        Tras 3 intentos fallidos lo anota en la auditoría y espera al día siguiente. Si el equipo estaba apagado a las 3:00,
        se pone al día al arrancar. Devuelve 'ok' | 'fallo' | 'agotado' | '' (nada que hacer)."""
        from datetime import datetime
        local_now = datetime.fromtimestamp(now, st_mod.tz_for(db.settings_get()["timezone"]))
        today = local_now.strftime("%Y-%m-%d")
        if sync_state["day"] != today:
            sync_state.update(day=today, attempts=0, next=0.0)
        if (local_now.hour < EMP_SYNC_HOUR or sync_state["attempts"] >= EMP_SYNC_TRIES or now < sync_state["next"]
                or db.ingest_state_get("emp_sync_day") == today or not sender.config()["configured"]):
            return ""
        sync_state["attempts"] += 1
        try:
            run_sync("automático")
        except StaffApiError as e:
            if sync_state["attempts"] >= EMP_SYNC_TRIES:
                db.log("automático", "empleado_sync_agotada", None, f"{EMP_SYNC_TRIES} intentos fallidos: {e}")
                return "agotado"
            sync_state.update(last=now, next=now + random.uniform(30, EMP_SYNC_MAX_WAIT))
            return "fallo"
        db.ingest_state_set("emp_sync_day", today)
        return "ok"

    app.state.emp_sync_tick = emp_sync_tick
    app.state.emp_sync_wait = lambda: max(0.0, sync_state["next"] - sync_state["last"])

    @app.post("/api/employees/sync")
    def employees_sync(user=Depends(admin_dep)):
        try:
            return run_sync(user["username"])
        except StaffApiError as e:
            raise staff_http(e)

    @app.post("/api/employee-withdrawals/retry")
    def withdrawals_retry(user=Depends(admin_dep)):
        return {"pending_withdrawals": flush_withdrawals()}

    # ------------------------------------------------------------ reconocimiento en cámara (Plan 2, opt-in por cámara)
    def recog_state(cam):
        from .ai import faceid
        return {"enabled": bool(cam["ai_recog"]), "models_available": faceid.available(), "ai_enabled": bool(cam["ai_enabled"]),
                "employees": len(db.recog_gallery(faceid.MODEL, faceid.MODEL_VERSION)), "draft": consent_mod.DRAFT,
                "notice": consent_mod.current()["text"]}

    @app.get("/api/cameras/{cam_id}/recognition")
    def recog_get(cam=Depends(camera_dep), user=Depends(user_dep)):
        return recog_state(cam)

    @app.post("/api/cameras/{cam_id}/recognition")
    def recog_set(t: RecogToggle, cam=Depends(camera_dep), user=Depends(admin_dep)):
        from .ai import faceid
        if t.enabled:
            if not t.acknowledged:
                raise HTTPException(422, "Confirme que el local informó a su personal y cuenta con su consentimiento antes de activar el reconocimiento.")
            if not faceid.available():
                raise HTTPException(409, "Faltan los modelos de rostros. Ejecute: python tools/fetch_models.py rostros")
            if not cam["ai_enabled"]:
                raise HTTPException(409, "Active primero la IA de conteo en esta cámara.")
            if not db.recog_gallery(faceid.MODEL, faceid.MODEL_VERSION):
                raise HTTPException(409, "No hay empleados inscritos todavía. Registre empleados primero.")
            try:
                ensure_streams(cam["id"])
            except Exception as e:
                raise HTTPException(502, mask_url(str(e)))
        db.update_camera(cam["id"], ai_recog=1 if t.enabled else 0)
        db.log(user["username"], "reconocimiento_on" if t.enabled else "reconocimiento_off", cam["id"],
               f"aviso confirmado; política={consent_mod.POLICY_VERSION}" if t.enabled else "")
        if not t.enabled:
            db.recog_present_set(cam["id"], [])
        return recog_state(db.get_camera(cam["id"]))

    @app.get("/api/recognition/present")
    def recog_present(user=Depends(user_dep)):
        """Quién está ahora en cada cámara (últimos segundos). Solo nombres de empleados inscritos."""
        return {"present": db.recog_present_all(), "pending_stays": db.stays_count_pending(),
                "status": db.ingest_state_get("stays_status", {})}

    @app.get("/api/recognition/config")
    def recog_config_get(user=Depends(user_dep)):
        from .ai.gallery import RecogConfig
        from .ai.recognition import load_config, load_policy
        pol = load_policy(db)
        return {"config": load_config(db).to_dict(), "limits": {k: list(v) for k, v in RecogConfig.LIMITS.items()},
                "max_gap_seconds": pol["max_gap"], "excluded_zones": len(pol["excluded"])}

    @app.put("/api/recognition/config")
    def recog_config_put(body: RecogConfigIn, user=Depends(admin_dep)):
        from .ai.gallery import RecogConfig
        from .ai.recognition import load_config
        new = {k: v for k, v in body.model_dump().items() if v is not None}
        for k, v in new.items():
            lo, hi = RecogConfig.LIMITS[k]
            if not lo <= v <= hi:
                raise HTTPException(422, f"{k} debe estar entre {lo} y {hi}")
        cfg = {**load_config(db).to_dict(), **new}
        db.ingest_state_set("recog_config", cfg)
        db.log(user["username"], "reconocimiento_config", None, ", ".join(f"{k}={v}" for k, v in new.items()))
        return {"config": load_config(db).to_dict()}

    @app.post("/api/recognition/flush")
    def recog_flush(user=Depends(admin_dep)):
        return flush_stays(db, ingest_poster or http_request, sender.config())

    # ------------------------------------------------------------ estáticos
    app.mount("/static", StaticFiles(directory=str(web_dir())), name="static")

    @app.get("/")
    def index():
        return FileResponse(web_dir() / "index.html")

    return app
