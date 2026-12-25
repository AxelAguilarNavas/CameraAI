import json
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cameraai import server
from cameraai.ai import detector
from cameraai.db import Database
from cameraai.paths import PROJECT_ROOT, model_path
from cameraai.secrets_store import SecretBox

PASSWORD = "ClaveDePruebaLarga#1"
CAM_SECRET = "clave_camara_ultra_secreta"


class StubGateway:
    def __init__(self):
        self.streams, self.offers = {}, []

    def set_stream(self, name, src): self.streams[name] = src
    def delete_stream(self, name): self.streams.pop(name, None)
    def stream_info(self, name): return {"consumers": []}
    def webrtc_offer(self, name, sdp): self.offers.append(name); return "v=0 answer"
    def frame_jpeg(self, name): return b"\xff\xd8\xff\xe0fake"
    def start(self): pass
    def stop(self): pass


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    db = Database(tmp_path / "s.db", SecretBox())
    gw = StubGateway()
    monkeypatch.setattr(server, "describe_camera", lambda *a, **k: {
        "columns": {"ip": a[0], "brand": "generica", "kind": "camara", "http_port": 80, "rtsp_port": 554,
                    "onvif_port": 80, "main_path": "/Streaming/Channels/101", "sub_path": "/Streaming/Channels/102",
                    "audio_codec": "aac", "video_codec": "h264", "width": 1280, "height": 720, "ptz_path": "",
                    "ptz_profile": "", "verdict": "VERDE", "model": "M", "notes": ""}, "audit": {}})
    app = server.create_app(db, gw, start_gateway=False)
    c = TestClient(app, headers={"X-CameraAI": "1"})
    return c, db, gw


def login(c):
    assert c.post("/api/setup", json={"username": "admin", "password": PASSWORD}).status_code == 200


def add(c, ip="192.168.1.50"):
    return c.post("/api/cameras", json={"name": "Caja", "ip": ip, "username": "ro", "password": CAM_SECRET})


# ------------------------------------------------------------------ seguridad
def test_api_exige_sesion(ctx):
    c, _, _ = ctx
    for method, path in [("get", "/api/cameras"), ("get", "/api/doctor"), ("post", "/api/discover"),
                         ("get", "/api/cameras/1/snapshot"), ("post", "/api/cameras/1/webrtc"),
                         ("get", "/api/discover/report.csv"), ("post", "/api/cameras/1/ptz/move")]:
        r = getattr(c, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 401, (method, path, r.status_code)


def test_csrf_exige_cabecera(ctx):
    c, _, _ = ctx
    r = TestClient(c.app).post("/api/setup", json={"username": "a", "password": PASSWORD})
    assert r.status_code == 403


def test_setup_una_sola_vez_y_contrasena_minima(ctx):
    c, _, _ = ctx
    assert c.post("/api/setup", json={"username": "a", "password": "corta"}).status_code == 422
    login(c)
    assert c.post("/api/setup", json={"username": "b", "password": PASSWORD}).status_code == 409


def test_login_bloquea_fuerza_bruta(ctx):
    c, _, _ = ctx
    login(c)
    anon = TestClient(c.app, headers={"X-CameraAI": "1"})
    codes = [anon.post("/api/login", json={"username": "admin", "password": "mala"}).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
    assert anon.post("/api/login", json={"username": "admin", "password": PASSWORD}).status_code == 429


def test_cookie_httponly_samesite(ctx):
    c, _, _ = ctx
    r = c.post("/api/setup", json={"username": "admin", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_cabeceras_de_seguridad(ctx):
    c, _, _ = ctx
    r = c.get("/")
    assert r.headers["x-content-type-options"] == "nosniff" and "default-src 'self'" in r.headers["content-security-policy"]
    assert c.get("/api/state").headers["cache-control"] == "no-store"


def test_ssrf_ip_publica_rechazada(ctx, monkeypatch):
    c, _, _ = ctx
    login(c)
    from cameraai import service
    monkeypatch.undo()                                    # usa la validación real
    for ip in ("8.8.8.8", "169.254.169.254", "intranet.local"):
        assert c.post("/api/cameras", json={"name": "x", "ip": ip}).status_code == 422


# ------------------------------------------------------------------ credenciales
def test_las_credenciales_nunca_salen_del_servidor(ctx):
    c, db, gw = ctx
    login(c)
    r = add(c)
    assert r.status_code == 200
    cid = r.json()["id"]
    outputs = [r.text, c.get("/api/cameras").text, c.get(f"/api/cameras/{cid}/info").text,
               c.get(f"/api/cameras/{cid}/ptz").text, c.get("/api/discover/report.csv").text]
    c.post(f"/api/cameras/{cid}/webrtc?quality=sub", json={"sdp": "v=0"})
    for out in outputs:
        assert CAM_SECRET not in out and "pass_enc" not in out and "user_enc" not in out
    # go2rtc sí recibe la URL con credenciales, solo en memoria del proceso
    assert CAM_SECRET in next(iter(gw.streams.values()))


def test_flujo_camara_video_captura_ia(ctx):
    c, db, gw = ctx
    login(c)
    cid = add(c).json()["id"]
    assert add(c).status_code == 409                       # duplicada
    assert "ffmpeg:" in gw.streams[f"cam{cid}_main"] and "#audio=opus" in gw.streams[f"cam{cid}_main"]
    assert c.post(f"/api/cameras/{cid}/webrtc?quality=sub", json={"sdp": "v=0"}).json() == {"sdp": "v=0 answer"}
    assert gw.offers == [f"cam{cid}_sub"]
    assert c.post(f"/api/cameras/{cid}/webrtc?quality=raro", json={"sdp": "v=0"}).status_code == 422
    snap = c.get(f"/api/cameras/{cid}/snapshot")
    assert snap.status_code == 200 and snap.headers["content-type"] == "image/jpeg"
    assert c.get(f"/api/cameras/{cid}/ptz").json() == {"supported": False}
    assert c.post(f"/api/cameras/{cid}/ptz/move", json={"pan": 1}).status_code == 409
    assert c.post(f"/api/cameras/{cid}/ai", json={"enabled": True}).json() == {"enabled": True, "demographics": False, "model": "nano"}
    db.ai_write(cid, 3, [[0.1, 0.1, 0.2, 0.4, 0.9]], 5.0, "yolox_s")
    assert c.get(f"/api/cameras/{cid}/ai").json()["latest"]["count"] == 3
    assert c.delete(f"/api/cameras/{cid}").status_code == 200
    assert f"cam{cid}_main" not in gw.streams and c.get("/api/cameras").json() == []


def test_informe_de_descubrimiento_sin_claves(ctx, monkeypatch):
    c, _, _ = ctx
    login(c)
    cid = add(c, "192.168.1.50").json()["id"]
    monkeypatch.setattr(server.discovery_mod, "discover", lambda **k: {"networks": ["192.168.1.0/24"], "methods": {}, "devices": [
        {"ip": "192.168.1.50", "state": "onvif_rtsp", "open_ports": [554], "onvif_port": 80, "rtsp_port": 554,
         "brand_hint": "", "name": "", "hardware": ""},
        {"ip": "192.168.1.51", "state": "rtsp", "open_ports": [554], "onvif_port": 0, "rtsp_port": 554,
         "brand_hint": "", "name": "", "hardware": ""}]})
    res = c.post("/api/discover", json={}).json()
    assert [d["registered"] for d in res["devices"]] == [True, False]
    csv_text = c.get("/api/discover/report.csv").text
    assert "VERDE" in csv_text and "PENDIENTE DE CREDENCIALES" in csv_text and CAM_SECRET not in csv_text


def test_auditoria_registra_acciones(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    c.post(f"/api/cameras/{cid}/webrtc?quality=main", json={"sdp": "v=0"})
    with db._conn() as conn:
        actions = [r["action"] for r in conn.execute("SELECT action FROM audit")]
    assert {"setup", "camara_agregada", "ver_camara"} <= set(actions)


# ------------------------------------------------------------------ IA
def test_postprocess_sintetico():
    size, n = 416, 3549
    out = np.zeros((1, n, 85), dtype=np.float32)
    out[0, :, 4] = 0.0
    # una detección de persona en la celda 10 del primer nivel (stride 8): centro (84, 84), 40x80 px
    out[0, 10, :4] = [(84 - 0) / 8 - 10 % 52, (84 - 0) / 8 - 10 // 52, np.log(40 / 8), np.log(80 / 8)]
    out[0, 10, 4], out[0, 10, 5] = 0.9, 0.95
    boxes = detector.postprocess(out, size, ratio=0.5)
    assert len(boxes) == 1
    assert boxes[0][4] > 0.8


def test_selecciona_proveedor_disponible():
    assert detector.pick_providers(["CPUExecutionProvider", "CoreMLExecutionProvider"])[0] == "CoreMLExecutionProvider"
    assert detector.pick_providers(["CPUExecutionProvider", "CUDAExecutionProvider"])[0] == "CUDAExecutionProvider"
    assert detector.pick_providers([]) == ["CPUExecutionProvider"]


@pytest.mark.skipif(not model_path("yolox_s").exists(), reason="falta el modelo yolox_s")
@pytest.mark.parametrize("imagen,esperadas", [("bus.jpg", 4), ("zidane.jpg", 2)])
def test_conteo_en_imagenes_de_referencia(imagen, esperadas):
    import cv2
    det = detector.PersonDetector("s", providers=["CPUExecutionProvider"])
    frame = cv2.imread(str(PROJECT_ROOT / "tests" / "assets" / imagen))
    assert len(det.detect(frame)) == esperadas


# ------------------------------------------------------------------ edad y género (opt-in)
def test_demografia_apagada_por_defecto_y_requiere_modelos(ctx, monkeypatch):
    from cameraai.ai import demographics
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    st = c.get(f"/api/cameras/{cid}/ai").json()
    assert st["demographics"] is False and c.get("/api/cameras").json()[0]["ai_demo"] == 0
    monkeypatch.setattr(demographics, "available", lambda: False)
    assert c.post(f"/api/cameras/{cid}/ai", json={"demographics": True}).status_code == 409
    monkeypatch.setattr(demographics, "available", lambda: True)
    assert c.post(f"/api/cameras/{cid}/ai", json={"demographics": True}).json()["demographics"] is True
    assert c.get(f"/api/cameras/{cid}/ai").json()["demographics"] is True
    assert c.post(f"/api/cameras/{cid}/ai", json={"demographics": False}).json()["demographics"] is False
    with db._conn() as conn:
        acciones = [r["action"] for r in conn.execute("SELECT action FROM audit")]
    assert "demografia_on" in acciones and "demografia_off" in acciones


def test_ia_puede_activarse_sin_tocar_demografia(ctx, monkeypatch):
    from cameraai.ai import demographics
    c, _, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    monkeypatch.setattr(demographics, "available", lambda: True)
    c.post(f"/api/cameras/{cid}/ai", json={"demographics": True})
    r = c.post(f"/api/cameras/{cid}/ai", json={"enabled": False}).json()
    assert r == {"enabled": False, "demographics": True, "model": "nano"}


def test_demografia_solo_guarda_agregados(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    demo = [{"g": "M", "gc": 0.9, "a": "21-40", "ae": 29}, None]
    db.ai_write(cid, 2, [[0, 0, .1, .1, .9], [.5, .5, .7, .9, .8]], 5.0, "yolox_nano", history=True,
                demo=demo, demo_summary={"F": {}, "M": {"21-40": 1}, "?": 0, "sin_rostro": 1})
    assert c.get(f"/api/cameras/{cid}/ai").json()["latest"]["demo"] == demo
    hist = c.get(f"/api/cameras/{cid}/ai/demographics").json()
    assert hist[0]["resumen"]["M"] == {"21-40": 1} and set(hist[0]) == {"ts", "resumen"}
    assert c.get("/api/cameras/9999/ai/demographics").status_code == 404


def test_migracion_agrega_columnas_a_bd_antigua(tmp_path):
    import sqlite3
    path = tmp_path / "vieja.db"
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE cameras(id INTEGER PRIMARY KEY, name TEXT NOT NULL, ip TEXT NOT NULL, brand TEXT NOT NULL,
      kind TEXT NOT NULL DEFAULT 'camara', http_port INTEGER, rtsp_port INTEGER, onvif_port INTEGER,
      user_enc TEXT NOT NULL DEFAULT '', pass_enc TEXT NOT NULL DEFAULT '', main_path TEXT NOT NULL DEFAULT '',
      sub_path TEXT NOT NULL DEFAULT '', audio_codec TEXT NOT NULL DEFAULT '', video_codec TEXT NOT NULL DEFAULT '',
      width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0, ptz_path TEXT NOT NULL DEFAULT '',
      ptz_profile TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
      notes TEXT NOT NULL DEFAULT '', ai_enabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
      CREATE TABLE ai_latest(camera_id INTEGER PRIMARY KEY, ts REAL NOT NULL, count INTEGER NOT NULL,
      boxes TEXT NOT NULL, fps REAL NOT NULL DEFAULT 0, model TEXT NOT NULL DEFAULT '');
      INSERT INTO cameras(id,name,ip,brand,created_at) VALUES(1,'vieja','192.168.1.9','generica',0);""")
    con.commit(); con.close()
    db = Database(path, SecretBox())
    assert db.get_camera(1)["ai_demo"] == 0
    db.ai_write(1, 0, [], 1.0, "m")
    assert db.ai_latest(1)["demo"] == []


def test_edad_por_rangos_y_resumen_agregado():
    from cameraai.ai import demographics as d
    assert [d.age_bucket(a) for a in (5, 20.4, 20.6, 40, 41, 60, 61, 80, 95)] == ["0-20", "0-20", "21-40", "21-40", "41-60", "41-60", "61-80", "61-80", "81-100"]
    res = d.summarize([{"g": "F", "gc": .9, "a": "21-40", "ae": 30}, {"g": "F", "gc": .9, "a": "21-40", "ae": 31},
                       {"g": "?", "gc": .5, "a": "0-20", "ae": 20}, None])
    assert res == {"F": {"21-40": 2}, "M": {}, "?": 1, "sin_rostro": 1}
    # el resumen no contiene datos individuales (ni confianza ni edad exacta)
    assert "ae" not in str(res) and "gc" not in str(res)


@pytest.mark.skipif(not (model_path("face_yunet_2023mar").exists() and model_path("age_gender_retail_0013").exists()
                         and model_path("yolox_s").exists()),
                    reason="faltan modelos de edad/género o yolox_s (python tools/fetch_models.py demografia s)")
def test_demografia_en_imagen_de_referencia():
    import cv2
    from cameraai.ai import demographics as d
    img = cv2.imread(str(PROJECT_ROOT / "tests" / "assets" / "zidane.jpg"))
    det = detector.PersonDetector("s")
    personas = det.detect(img)
    attrs = d.DemographicsEstimator().estimate(img, personas)
    assert len(attrs) == len(personas) == 2
    estimados = [a for a in attrs if a]
    assert len(estimados) >= 1 and all(a["g"] == "M" for a in estimados)        # ambos son hombres
    assert all(a["a"] in d.BUCKETS and 18 <= a["ae"] <= 80 for a in estimados)


# ------------------------------------------------------------------ zonas y mapa de calor
CUADRO = [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0], [0.0, 1.0]]            # mitad izquierda
MITAD_DER = [[0.5, 0.0], [1.0, 0.0], [1.0, 1.0], [0.5, 1.0]]


def caja(x1, y1, x2, y2):
    return [x1, y1, x2, y2, 0.9]


def test_punto_en_poligono_y_area():
    from cameraai.ai import zones as z
    assert z.point_in_polygon(0.25, 0.5, CUADRO) and not z.point_in_polygon(0.75, 0.5, CUADRO)
    tri = [[0, 0], [1, 0], [0, 1]]
    assert z.point_in_polygon(0.2, 0.2, tri) and not z.point_in_polygon(0.8, 0.8, tri)
    assert z.polygon_area(CUADRO) == pytest.approx(0.5) and z.polygon_area([[0, 0], [1, 1], [2, 2]]) == 0


def test_sin_zonas_se_cuentan_todos():
    from cameraai.ai import zones as z
    boxes = [caja(.1, .1, .2, .5), caja(.7, .1, .8, .5)]
    assert z.apply_zones(boxes, []) == ([0, 1], {}, 0)


def test_zona_contar_limita_el_conteo_y_cuenta_por_zona():
    from cameraai.ai import zones as z
    zonas = [{"id": 1, "kind": "count", "points": CUADRO}]
    boxes = [caja(.1, .1, .2, .5), caja(.7, .1, .8, .5), caja(.3, .2, .4, .9)]
    kept, per, fuera = z.apply_zones(boxes, zonas)
    assert kept == [0, 2] and per == {1: 2} and fuera == 1


def test_zona_ignorar_gana_a_contar_y_se_usan_los_pies():
    from cameraai.ai import zones as z
    zonas = [{"id": 1, "kind": "count", "points": CUADRO}, {"id": 2, "kind": "ignore", "points": [[0, 0.8], [1, 0.8], [1, 1], [0, 1]]}]
    # cabeza dentro de contar pero pies (y2=0.9) dentro de ignorar -> excluida
    kept, per, fuera = z.apply_zones([caja(.1, .3, .2, .9), caja(.1, .1, .2, .5)], zonas)
    assert kept == [1] and per == {1: 1} and fuera == 1


def test_zonas_solapadas_cuentan_en_ambas_pero_una_vez_en_total():
    from cameraai.ai import zones as z
    zonas = [{"id": 1, "kind": "count", "points": CUADRO}, {"id": 2, "kind": "count", "points": [[0.2, 0], [0.8, 0], [0.8, 1], [0.2, 1]]}]
    kept, per, _ = z.apply_zones([caja(.3, .1, .4, .5)], zonas)
    assert kept == [0] and per == {1: 1, 2: 1}


def test_calor_acumula_personas_segundo_y_limita_huecos():
    from cameraai.ai import zones as z
    h = z.HeatAccumulator()
    b = caja(.0, .1, .1, .5)                       # pies en (0.05, 0.5) -> columna 1, fila 9
    h.add([b], 0.2); h.add([b], 0.2); h.add([b], 30.0)       # el hueco de 30 s cuenta como máximo 1 s
    celdas = h.take()
    assert celdas == {str(9 * z.HEAT_COLS + 1): pytest.approx(1.4)} and h.take() == {}


def test_api_zonas_valida_y_persiste(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    assert c.get(f"/api/cameras/{cid}/zones").json() == []
    ok = {"zones": [{"name": "  Caja   1 ", "kind": "count", "points": CUADRO},
                    {"name": "Cocina", "kind": "ignore", "points": MITAD_DER}]}
    res = c.put(f"/api/cameras/{cid}/zones", json=ok).json()
    assert [z["name"] for z in res] == ["Caja 1", "Cocina"] and res[0]["kind"] == "count"
    assert c.get(f"/api/cameras/{cid}/zones").json() == res
    # reemplaza (no acumula)
    assert len(c.put(f"/api/cameras/{cid}/zones", json={"zones": ok["zones"][:1]}).json()) == 1
    malos = [
        {"zones": [{"name": "x", "kind": "otra", "points": CUADRO}]},
        {"zones": [{"name": "x", "kind": "count", "points": CUADRO[:2]}]},
        {"zones": [{"name": "x", "kind": "count", "points": [[0, 0], [2, 0], [1, 1]]}]},       # fuera de 0-1
        {"zones": [{"name": "x", "kind": "count", "points": [[0, 0], [0.5, 0.5], [1, 1]]}]},   # sin área
        {"zones": [{"name": "", "kind": "count", "points": CUADRO}]},
        {"zones": [{"name": "x", "kind": "count", "points": CUADRO}] * 21},
    ]
    for m in malos:
        assert c.put(f"/api/cameras/{cid}/zones", json=m).status_code == 422, m
    assert len(c.get(f"/api/cameras/{cid}/zones").json()) == 1          # lo inválido no tocó lo guardado
    assert c.get("/api/cameras/999/zones").status_code == 404
    assert c.delete(f"/api/cameras/{cid}").status_code == 200
    assert db.zones_get(cid) == []                                       # se borran con la cámara


def test_api_zonas_y_calor_exigen_sesion(ctx):
    c, _, _ = ctx
    anon = TestClient(c.app, headers={"X-CameraAI": "1"})
    for m, p in [("get", "/api/cameras/1/zones"), ("put", "/api/cameras/1/zones"), ("get", "/api/cameras/1/heatmap"),
                 ("delete", "/api/cameras/1/heatmap")]:
        assert getattr(anon, m)(p, **({"json": {"zones": []}} if m == "put" else {})).status_code == 401


def test_mapa_de_calor_api_agrega_cubetas_y_se_borra(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    assert c.get(f"/api/cameras/{cid}/heatmap").json()["total"] == 0
    db.heat_add(cid, {"5": 2.0, "40": 1.5})
    db.heat_add(cid, {"5": 1.0})                                         # misma cubeta: suma
    r = c.get(f"/api/cameras/{cid}/heatmap?minutes=60").json()
    assert (r["cols"], r["rows"]) == (32, 18) and len(r["cells"]) == 576
    assert r["cells"][5] == 3.0 and r["cells"][40] == 1.5 and r["max"] == 3.0 and r["total"] == 4.5
    assert c.delete(f"/api/cameras/{cid}/heatmap").json() == {"ok": True}
    assert c.get(f"/api/cameras/{cid}/heatmap").json()["total"] == 0


def test_ai_latest_incluye_conteo_por_zona(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    db.ai_write(cid, 2, [], 5.0, "m", zone_counts={"zones": {"7": 2}, "excluded": 1})
    assert c.get(f"/api/cameras/{cid}/ai").json()["latest"]["zones"] == {"zones": {"7": 2}, "excluded": 1}


def test_migracion_agrega_zone_counts(tmp_path):
    import sqlite3
    path = tmp_path / "v2.db"
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE ai_latest(camera_id INTEGER PRIMARY KEY, ts REAL NOT NULL, count INTEGER NOT NULL,
      boxes TEXT NOT NULL, fps REAL NOT NULL DEFAULT 0, model TEXT NOT NULL DEFAULT '', demo TEXT NOT NULL DEFAULT '[]');""")
    con.commit(); con.close()
    db = Database(path, SecretBox())
    db.ai_write(1, 0, [], 1.0, "m", zone_counts={"zones": {}, "excluded": 0})
    assert db.ai_latest(1)["zones"] == {"zones": {}, "excluded": 0}


def test_reload_detecta_cambios_de_codigo(tmp_path):
    from cameraai.__main__ import snapshot_py
    (tmp_path / "a.py").write_text("x = 1\n")
    antes = snapshot_py(tmp_path)
    assert snapshot_py(tmp_path) == antes
    (tmp_path / "a.py").write_text("x = 22\n")
    assert snapshot_py(tmp_path) != antes
    (tmp_path / "b.py").write_text("")
    (tmp_path / "nota.txt").write_text("ignorado")
    assert set(snapshot_py(tmp_path)) == {str(tmp_path / "a.py"), str(tmp_path / "b.py")}


# ------------------------------------------------------------------ configuración por zona e historial
def at(g, a):
    return {"g": g, "gc": 0.9, "a": a, "ae": 30}


def zona(id=1, gender=True, age=True, interval=10, store=True):
    return {"id": id, "name": "Caja", "kind": "count", "points": CUADRO, "gender": gender, "age": age,
            "store": store, "interval": interval}


def test_registro_por_zona_promedia_y_da_desglose_completo():
    from cameraai.ai import zones as z
    rec = z.ZoneRecorder()
    zn = zona()
    rec.sample(zn, [at("F", "21-40"), at("M", "41-60"), None], 0.0)      # 3 personas, una sin rostro
    rec.sample(zn, [at("F", "21-40")], 5.0)                              # 1 persona
    assert not rec.due(zn, 9.9) and rec.due(zn, 10.0)
    r = rec.flush(zn, 10.0)
    assert (r["samples"], r["avg"], r["min"], r["max"], r["window"]) == (2, 2.0, 1, 3, 10.0)
    assert r["gender"] == {"F": 1.0, "M": 0.5, "sin_rostro": 0.5}
    assert r["age"] == {"21-40": 1.0, "41-60": 0.5, "sin_rostro": 0.5}
    assert r["cross"] == {"F|21-40": 1.0, "M|41-60": 0.5, "sin_rostro": 0.5}
    assert rec.flush(zn, 11.0) is None                                   # tras volcar, empieza de cero


def test_registro_solo_incluye_las_funciones_activadas():
    from cameraai.ai import zones as z
    rec = z.ZoneRecorder()
    solo_sexo = zona(gender=True, age=False)
    rec.sample(solo_sexo, [at("M", "21-40")], 0.0)
    r = rec.flush(solo_sexo, 10.0)
    assert "gender" in r and "age" not in r and "cross" not in r
    solo_n = zona(id=2, gender=False, age=False)
    rec.sample(solo_n, [at("M", "21-40")], 0.0)
    assert set(rec.flush(solo_n, 10.0)) == {"samples", "window", "avg", "min", "max"}


def test_cambiar_las_funciones_reinicia_el_acumulado():
    from cameraai.ai import zones as z
    rec = z.ZoneRecorder()
    rec.sample(zona(gender=False, age=False), [None, None], 0.0)
    rec.sample(zona(gender=True, age=False), [None], 1.0)                # cambió la configuración
    assert rec.flush(zona(gender=True, age=False), 10.0)["samples"] == 1


def test_union_ponderada_y_reduccion_de_puntos():
    from cameraai.ai import zones as z
    a = {"samples": 10, "avg": 2.0, "min": 1, "max": 3, "gender": {"F": 1.0, "M": 1.0}}
    b = {"samples": 30, "avg": 4.0, "min": 2, "max": 6, "gender": {"F": 3.0}}
    m = z.merge_records([a, b])
    assert m["samples"] == 40 and m["avg"] == 3.5 and (m["min"], m["max"]) == (1, 6)
    assert m["gender"] == {"F": 2.5, "M": 0.25}
    pts = [{"ts": i, "data": {"samples": 1, "avg": float(i), "min": i, "max": i}} for i in range(1000)]
    red = z.downsample(pts, 100)
    assert len(red) == 100 and red[-1]["ts"] == 999 and sum(p["samples"] for p in red) == 1000


def test_zonas_conservan_id_e_historial_al_editar(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    z0 = c.put(f"/api/cameras/{cid}/zones", json={"zones": [
        {"name": "Caja", "kind": "count", "points": CUADRO, "interval": 30},
        {"name": "Mesas", "kind": "count", "points": MITAD_DER}]}).json()
    assert z0[0]["interval"] == 30 and z0[0]["store"] is True and z0[0]["gender"] is False
    db.zone_history_add(cid, z0[0]["id"], "Caja", 30, {"samples": 3, "avg": 1.0, "min": 0, "max": 2})
    db.zone_history_add(cid, z0[1]["id"], "Mesas", 30, {"samples": 3, "avg": 1.0, "min": 0, "max": 2})
    # renombrar la primera conservando su id; quitar la segunda
    z1 = c.put(f"/api/cameras/{cid}/zones", json={"zones": [
        {"id": z0[0]["id"], "name": "Caja principal", "kind": "count", "points": CUADRO, "interval": 120}]}).json()
    assert [z["id"] for z in z1] == [z0[0]["id"]] and z1[0]["name"] == "Caja principal" and z1[0]["interval"] == 120
    assert len(db.zone_history_get(cid, z0[0]["id"], 60)) == 1            # el historial sigue ahí
    assert db.zone_history_get(cid, z0[1]["id"], 60) == []                # zona quitada: historial borrado
    # un id ajeno se trata como zona nueva (no toca zonas de otra cámara)
    z2 = c.put(f"/api/cameras/{cid}/zones", json={"zones": [{"id": 9999, "name": "N", "kind": "count", "points": CUADRO}]}).json()
    assert z2[0]["id"] != 9999


def test_zona_ignorar_no_acepta_funciones_ni_historial(ctx, monkeypatch):
    from cameraai.ai import demographics
    monkeypatch.setattr(demographics, "available", lambda: True)
    c, _, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    z = c.put(f"/api/cameras/{cid}/zones", json={"zones": [
        {"name": "Cocina", "kind": "ignore", "points": CUADRO, "gender": True, "age": True, "store": True}]}).json()[0]
    assert (z["gender"], z["age"], z["store"]) == (False, False, False)


def test_sexo_y_edad_por_zona_exigen_modelos_e_intervalo_valido(ctx, monkeypatch):
    from cameraai.ai import demographics
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    cuerpo = lambda **k: {"zones": [{"name": "Caja", "kind": "count", "points": CUADRO, **k}]}
    monkeypatch.setattr(demographics, "available", lambda: False)
    assert c.put(f"/api/cameras/{cid}/zones", json=cuerpo(gender=True)).status_code == 409
    assert c.put(f"/api/cameras/{cid}/zones", json=cuerpo(interval=60)).status_code == 200
    monkeypatch.setattr(demographics, "available", lambda: True)
    ok = c.put(f"/api/cameras/{cid}/zones", json=cuerpo(gender=True, age=True, interval=600)).json()[0]
    assert (ok["gender"], ok["age"], ok["interval"]) == (True, True, 600)
    for malo in (9, 601, 0, -5):
        assert c.put(f"/api/cameras/{cid}/zones", json=cuerpo(interval=malo)).status_code == 422
    with db._conn() as conn:
        assert any("1 con sexo/edad" in (r["detail"] or "") for r in conn.execute("SELECT detail FROM audit WHERE action='zonas_guardadas'"))


def test_api_historial_de_zona_y_csv(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    zid = c.put(f"/api/cameras/{cid}/zones", json={"zones": [{"name": "=Caja", "kind": "count", "points": CUADRO}]}).json()[0]["id"]
    base = {"samples": 10, "window": 10.0, "avg": 2.0, "min": 1, "max": 3,
            "gender": {"F": 1.0, "M": 1.0}, "age": {"21-40": 2.0}, "cross": {"F|21-40": 1.0, "M|21-40": 1.0}}
    db.zone_history_add(cid, zid, "=Caja", 10, base)
    db.zone_history_add(cid, zid, "=Caja", 10, {**base, "avg": 4.0, "max": 5})
    h = c.get(f"/api/cameras/{cid}/zones/{zid}/history?minutes=60").json()
    assert h["records"] == 2 and h["summary"]["avg"] == 3.0 and h["summary"]["max"] == 5
    assert len(h["points"]) == 2 and h["points"][0]["gender"] == {"F": 1.0, "M": 1.0}
    r = c.get(f"/api/cameras/{cid}/zones/{zid}/history.csv?minutes=60")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lineas = r.text.strip().splitlines()
    assert lineas[0].startswith("fecha_hora_utc,fecha_hora_local,zona,intervalo_s,muestras") and "sexo_F" in lineas[0] and "sexo_edad_F|21-40" in lineas[0]
    assert len(lineas) == 3 and "'=Caja" in lineas[1] and "=Caja" not in lineas[1].replace("'=Caja", "")   # anti inyección de fórmulas
    assert c.get(f"/api/cameras/{cid}/zones/9999/history").status_code == 404
    assert c.get(f"/api/cameras/{cid}/zones/{zid}/history.csv").status_code == 200


def test_historial_de_zona_exige_sesion(ctx):
    c, _, _ = ctx
    anon = TestClient(c.app, headers={"X-CameraAI": "1"})
    assert anon.get("/api/cameras/1/zones/1/history").status_code == 401
    assert anon.get("/api/cameras/1/zones/1/history.csv").status_code == 401


def test_migracion_agrega_config_a_zonas_antiguas(tmp_path):
    import sqlite3
    path = tmp_path / "z.db"
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE zones(id INTEGER PRIMARY KEY, camera_id INTEGER NOT NULL, name TEXT NOT NULL,
      kind TEXT NOT NULL, points TEXT NOT NULL, created_at REAL NOT NULL);
      INSERT INTO zones(camera_id,name,kind,points,created_at) VALUES(1,'vieja','count','[[0,0],[1,0],[1,1]]',0);""")
    con.commit(); con.close()
    z = Database(path, SecretBox()).zones_get(1)[0]
    assert (z["gender"], z["age"], z["store"], z["interval"]) == (False, False, True, 60)


def test_worker_registra_historial_por_zona_con_su_intervalo():
    from cameraai.ai import worker
    class FakeDb:
        def __init__(self): self.hist = []
        def zone_history_add(self, *a): self.hist.append(a)
    lp = worker.CameraLoop(FakeDb(), None, 7, 5.0)
    lp.zones = [zona(id=3, gender=True, age=False, interval=10), {**zona(id=4), "kind": "ignore", "gender": False, "age": False, "store": False}]
    norm = [caja(.1, .1, .2, .5), caja(.2, .2, .3, .6)]                  # ambas con los pies dentro de la zona
    detail = lp._zone_stats(norm, [at("F", "21-40"), at("M", "41-60")], 100.0)
    assert detail == {"3": {"gender": {"F": 1, "M": 1}}} and lp.db.hist == []
    lp._zone_stats(norm, [at("F", "21-40"), None], 105.0)
    lp._zone_stats(norm, [at("M", "21-40"), None], 110.0)                # cumple los 10 s
    (cam, zid, nombre, intervalo, rec), = lp.db.hist
    assert (cam, zid, nombre, intervalo) == (7, 3, "Caja", 10) and rec["samples"] == 3 and rec["avg"] == 2.0
    assert rec["gender"]["F"] == pytest.approx(0.667, abs=0.001) and "age" not in rec


# ------------------------------------------------------------------ palabras en el audio (POC)
def test_coincidencia_por_palabra_completa_y_confianza():
    from cameraai.ai import keywords as kw
    tgt = kw.targets(True, ["robo", "gracias señor"])
    toks = [("Esto", .9), ("es", .9), ("una", .9), ("MIERDA", .95), ("robot", .9), ("gracias", .8), ("señor", .7), ("puta", .3)]
    got = {(s, c) for s, c, _ in kw.find_matches(toks, tgt)}
    assert got == {("mierda", "mal_sonante"), ("gracias señor", "personalizada")}        # «robot» no activa «robo»; «puta» con baja confianza no cuenta
    assert kw.normalize("¡Cabrón! Ñandú") == "cabron nandu"


def test_validacion_de_palabras_del_usuario():
    from cameraai.ai import keywords as kw
    assert kw.clean_words([" Robo ", "robo", "ayuda  ya"]) == ["robo", "ayuda ya"]
    for malo in (["=cmd"], ["a"], ["x" * 41], ["robo;drop"], [str(i) + "a" for i in range(3)]):
        with pytest.raises(ValueError):
            kw.clean_words(malo)
    with pytest.raises(ValueError):
        kw.clean_words(["palabra"] * 1 + [f"palabra{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(60)])


def test_api_palabras_flujo_y_privacidad(ctx, monkeypatch):
    from cameraai.ai import keywords as kw
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    assert c.get(f"/api/cameras/{cid}/keywords").json()["enabled"] is False                  # apagado por defecto
    monkeypatch.setattr(kw, "available", lambda: False)
    assert c.post(f"/api/cameras/{cid}/keywords", json={"enabled": True, "words": ["robo"]}).status_code == 409
    monkeypatch.setattr(kw, "available", lambda: True)
    assert c.post(f"/api/cameras/{cid}/keywords", json={"enabled": True}).status_code == 422   # sin palabras no se activa
    assert c.post(f"/api/cameras/{cid}/keywords", json={"words": ["=cmd"]}).status_code == 422
    r = c.post(f"/api/cameras/{cid}/keywords", json={"enabled": True, "profanity": True, "words": ["Robo"]}).json()
    assert r["enabled"] and r["profanity"] and r["words"] == ["robo"]
    db.kw_event_add(cid, "robo", "personalizada", 0.9)
    db.kw_event_add(cid, "=x", "personalizada", 0.9)
    st = c.get(f"/api/cameras/{cid}/keywords").json()
    assert {x["word"]: x["n"] for x in st["counts"]} == {"robo": 1, "=x": 1} and st["recent"][0]["word"] in ("robo", "=x")
    csvt = c.get(f"/api/cameras/{cid}/keywords/events.csv").text
    assert "fecha_hora_utc,fecha_hora_local,palabra" in csvt and "'=x" in csvt
    with db._conn() as conn:                                              # la base no guarda texto ni audio: solo estas columnas
        assert [r[1] for r in conn.execute("PRAGMA table_info(kw_events)")] == ["id", "camera_id", "ts", "word", "cat", "conf"]
        assert {r["action"] for r in conn.execute("SELECT action FROM audit")} >= {"palabras_on", "palabras_config"}
    c.post(f"/api/cameras/{cid}/keywords", json={"enabled": False})
    assert c.get(f"/api/cameras/{cid}/keywords").json()["enabled"] is False
    anon = TestClient(c.app, headers={"X-CameraAI": "1"})
    assert anon.get(f"/api/cameras/{cid}/keywords").status_code == 401


def test_estado_del_canal_y_borrado_de_camara(ctx):
    c, db, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    assert db.kw_status_get(cid) == "inactivo"
    db.kw_status_set(cid, "escuchando")
    db.kw_event_add(cid, "robo", "personalizada", 1.0)
    assert db.kw_status_get(cid) == "escuchando"
    assert c.delete(f"/api/cameras/{cid}").status_code == 200
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM kw_events").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM kw_status").fetchone()[0] == 0


def test_color_de_zona_se_guarda_y_valida(ctx):
    c, _, _ = ctx
    login(c)
    cid = add(c).json()["id"]
    z = c.put(f"/api/cameras/{cid}/zones", json={"zones": [
        {"name": "Caja", "kind": "count", "points": CUADRO, "color": "#A78BFA"},
        {"name": "Mesas", "kind": "count", "points": MITAD_DER}]}).json()
    assert z[0]["color"] == "#a78bfa" and z[1]["color"] is None
    assert [x["color"] for x in c.get(f"/api/cameras/{cid}/zones").json()] == ["#a78bfa", None]
    for malo in ("red", "#12345", "#gggggg", "javascript:1", "#12345678"):
        r = c.put(f"/api/cameras/{cid}/zones", json={"zones": [{"name": "X", "kind": "count", "points": CUADRO, "color": malo}]})
        assert r.status_code == 422


def test_migracion_rangos_de_edad_descarta_solo_la_edad_antigua(tmp_path):
    import sqlite3
    path = tmp_path / "v.db"
    db = Database(path, SecretBox())
    cid = db.add_camera(name="c", ip="10.0.0.1", brand="x", created_at=time.time())
    old = {"samples": 3, "window": 30, "avg": 2.0, "min": 1, "max": 3, "gender": {"F": 1.0, "M": 1.0},
           "age": {"<25": 2.0}, "cross": {"F|<25": 1.0, "M|<25": 1.0}}
    db.zone_history_add(cid, 1, "Z", 10, old, ts=time.time())
    with sqlite3.connect(path) as c:                      # simula una base creada antes de los rangos fijos
        c.execute("PRAGMA user_version=0")
        c.execute("INSERT INTO ai_demo_history VALUES(?,?,?)", (cid, time.time(), "{}"))
    db2 = Database(path, SecretBox())
    d = db2.zone_history_get(cid, 1, 60)[0]["data"]
    assert "age" not in d and "cross" not in d and d["gender"] == {"F": 1.0, "M": 1.0} and d["avg"] == 2.0
    assert db2.ai_demo_history(cid, 60) == []
    new = {"samples": 1, "window": 10, "avg": 1.0, "min": 1, "max": 1, "age": {"21-40": 1.0}}
    db2.zone_history_add(cid, 1, "Z", 10, new, ts=time.time())
    Database(path, SecretBox())              # segunda apertura: no vuelve a borrar
    assert any("age" in r["data"] for r in Database(path, SecretBox()).zone_history_get(cid, 1, 60))


def test_ajustes_requieren_sesion_y_tienen_valores_por_defecto(ctx):
    c, db, gw = ctx
    assert c.get("/api/settings").status_code == 401
    assert c.put("/api/settings", json={"site_name": "x"}).status_code == 401
    login(c)
    assert c.get("/api/settings").json() == {"site_name": "", "server_host": "", "backup_minutes": 60, "server_https": True,
                                             "send_keywords": False, "api_key_set": False, "timezone": "", "delete_after_send": False}


def test_ajustes_guardan_normalizan_y_auditan(ctx):
    c, db, gw = ctx
    login(c)
    r = c.put("/api/settings", json={"site_name": "  Farmacia   Centro ", "server_host": " Eventos.Ejemplo.com:8443 ", "backup_minutes": 120})
    assert r.status_code == 200
    assert r.json()["site_name"] == "Farmacia Centro" and r.json()["server_host"] == "eventos.ejemplo.com:8443"
    assert r.json()["backup_minutes"] == 120
    assert c.get("/api/settings").json() == r.json()
    assert c.get("/api/state").json()["site_name"] == "Farmacia Centro"
    # actualización parcial: lo no enviado se conserva
    assert c.put("/api/settings", json={"backup_minutes": 5}).json()["site_name"] == "Farmacia Centro"
    # vacío = sin servidor
    assert c.put("/api/settings", json={"server_host": ""}).json()["server_host"] == ""
    with db._conn() as con:
        acts = [r["action"] for r in con.execute("SELECT action FROM audit")]
    assert "ajustes" in acts


@pytest.mark.parametrize("host", ["10.0.0.256", "a b", "x@y.com", "host:99999", "host/ruta", "-a.com", "1.2.3"])
def test_ajustes_rechazan_servidor_invalido(ctx, host):
    c, db, gw = ctx
    login(c)
    assert c.put("/api/settings", json={"server_host": host}).status_code == 422
    assert c.get("/api/settings").json()["server_host"] == ""


@pytest.mark.parametrize("host,esperado", [("192.168.1.50", "192.168.1.50"), ("192.168.1.50:8443", "192.168.1.50:8443"),
                                           ("[::1]:8443", "[::1]:8443"), ("eventos.ejemplo.com.", "eventos.ejemplo.com")])
def test_ajustes_aceptan_ip_y_nombres(ctx, host, esperado):
    c, db, gw = ctx
    login(c)
    assert c.put("/api/settings", json={"server_host": host}).json()["server_host"] == esperado


@pytest.mark.parametrize("campo,valor", [("backup_minutes", 4), ("backup_minutes", 961), ("backup_minutes", "abc"), ("site_name", "x" * 61)])
def test_ajustes_rechazan_valores_fuera_de_rango(ctx, campo, valor):
    c, db, gw = ctx
    login(c)
    assert c.put("/api/settings", json={campo: valor}).status_code == 422


def _editar_ctx(ctx, monkeypatch, verdict="VERDE"):
    """Cámara agregada; devuelve (cliente, db, gw, id, llamadas a describe_camera)."""
    c, db, gw = ctx
    login(c)
    cid = add(c).json()["id"]
    llamadas = []
    base = server.describe_camera

    def espia(*a, **k):
        llamadas.append(a)
        r = base(*a, **k)
        r["columns"]["verdict"] = verdict
        return r
    monkeypatch.setattr(server, "describe_camera", espia)
    return c, db, gw, cid, llamadas


def test_editar_nombre_no_vuelve_a_probar_la_camara(ctx, monkeypatch):
    c, db, gw, cid, llamadas = _editar_ctx(ctx, monkeypatch)
    r = c.put(f"/api/cameras/{cid}", json={"name": "  Caja 2 "})
    assert r.status_code == 200 and r.json()["name"] == "Caja 2" and llamadas == []
    assert db.camera_credentials(cid) == ("ro", CAM_SECRET)
    with db._conn() as con:
        assert "camara_editada" in [x["action"] for x in con.execute("SELECT action FROM audit")]


def test_editar_conexion_reprueba_conserva_credenciales_y_rehace_streams(ctx, monkeypatch):
    c, db, gw, cid, llamadas = _editar_ctx(ctx, monkeypatch)
    gw.streams.clear()
    r = c.put(f"/api/cameras/{cid}", json={"ip": "192.168.1.77"})
    assert r.status_code == 200
    cam = r.json()
    assert cam["ip"] == "192.168.1.77"
    assert len(llamadas) == 1 and llamadas[0][6:8] == ("ro", CAM_SECRET)          # usó las credenciales guardadas
    assert db.camera_credentials(cid) == ("ro", CAM_SECRET)
    assert len(gw.streams) == 2 and all("192.168.1.77" in v for v in gw.streams.values())   # streams rehechos
    assert "user_enc" not in cam and "pass_enc" not in cam and CAM_SECRET not in json.dumps(cam)


def test_editar_credenciales_nuevas_se_guardan_cifradas(ctx, monkeypatch):
    c, db, gw, cid, llamadas = _editar_ctx(ctx, monkeypatch)
    nueva = "otra-clave-de-prueba-9"
    assert c.put(f"/api/cameras/{cid}", json={"username": "lector", "password": nueva}).status_code == 200
    assert db.camera_credentials(cid) == ("lector", nueva)
    with db._conn() as con:
        fila = con.execute("SELECT user_enc,pass_enc FROM cameras WHERE id=?", (cid,)).fetchone()
    assert nueva not in fila["pass_enc"] and "lector" not in fila["user_enc"]
    assert c.put(f"/api/cameras/{cid}", json={"username": "", "password": ""}).status_code == 200   # vacío: conserva
    assert db.camera_credentials(cid) == ("lector", nueva)


def test_editar_rechaza_ip_duplicada_ip_publica_y_datos_invalidos(ctx, monkeypatch):
    c, db, gw, cid, llamadas = _editar_ctx(ctx, monkeypatch)
    otra = add(c, "192.168.1.20").json()["id"]
    assert c.put(f"/api/cameras/{otra}", json={"ip": db.get_camera(cid)["ip"]}).status_code == 409
    assert c.put(f"/api/cameras/{cid}", json={"name": "   "}).status_code == 422
    assert c.put("/api/cameras/9999", json={"name": "x"}).status_code == 404
    assert db.get_camera(cid)["ip"] == "192.168.1.50" and db.get_camera(otra)["ip"] == "192.168.1.20"


def test_editar_valida_la_ip_con_la_funcion_real(ctx, monkeypatch):
    from cameraai import service
    c, db, gw, cid, llamadas = _editar_ctx(ctx, monkeypatch)
    monkeypatch.setattr(server, "describe_camera", service.describe_camera)       # la validación ocurre antes de tocar la red
    for ip in ("8.8.8.8", "cam.ejemplo.com", "169.254.1.1"):
        assert c.put(f"/api/cameras/{cid}", json={"ip": ip}).status_code == 422
    assert db.get_camera(cid)["ip"] == "192.168.1.50"


def test_editar_camara_roja_requiere_forzar(ctx, monkeypatch):
    c, db, gw, cid, llamadas = _editar_ctx(ctx, monkeypatch, verdict="ROJO")
    assert c.put(f"/api/cameras/{cid}", json={"ip": "192.168.1.88"}).status_code == 422
    assert db.get_camera(cid)["ip"] == "192.168.1.50"
    assert c.put(f"/api/cameras/{cid}", json={"ip": "192.168.1.88", "force": True}).status_code == 200
    assert db.get_camera(cid)["ip"] == "192.168.1.88"


def test_editar_requiere_sesion(ctx):
    c, db, gw = ctx
    assert c.put("/api/cameras/1", json={"name": "x"}).status_code == 401
