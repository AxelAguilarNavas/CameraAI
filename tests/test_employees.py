"""Alta de empleados (plan 1): vectores faciales, selección de ráfaga, perfiles cifrados y permanentes,
consentimiento, envío al servidor (simulado con las reglas del contrato) y baja con aviso pendiente."""
import base64
import json
import sys
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cameraai import server
from cameraai.ai import faceburst, faceid
from cameraai.db import Database
from cameraai.ingest import IngestNetworkError
from cameraai.paths import PROJECT_ROOT
from cameraai.secrets_store import SecretBox

sys.path.insert(0, str(PROJECT_ROOT / "tools"))
import fake_ingest_server as fake  # noqa: E402

pytestmark = pytest.mark.skipif(not faceid.available(), reason="faltan los modelos de rostros (tools/fetch_models.py rostros)")
KEY = "ak_prueba_empleados_1234567890"
PASSWORD = "ClaveDePruebaLarga#1"


# ---------------------------------------------------------------- imágenes de prueba (recortes de tests/assets/zidane.jpg)
@pytest.fixture(scope="module")
def emb():
    return faceid.FaceEmbedder()


@pytest.fixture(scope="module")
def img():
    return cv2.imread(str(PROJECT_ROOT / "tests" / "assets" / "zidane.jpg"))


def crop(img, x1, y1, x2, y2, scale=2.0):
    return cv2.resize(img[y1:y2, x1:x2], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


@pytest.fixture(scope="module")
def rostro(img):
    return crop(img, 820, 20, 1090, 330)


@pytest.fixture(scope="module")
def otro(img):
    return crop(img, 450, 150, 700, 480)


def good_variants(z):
    """Fotogramas válidos de la misma persona con pequeñas diferencias (encuadre, espejo, luz)."""
    h, w = z.shape[:2]
    return [z, cv2.flip(z, 1), z[10:h - 10, 10:w - 10], z[20:h, 0:w - 20], cv2.convertScaleAbs(z, alpha=1.1, beta=10),
            cv2.convertScaleAbs(z, alpha=0.9, beta=-5), cv2.resize(z, None, fx=0.8, fy=0.8)]


def jpg_b64(frame):
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    return base64.b64encode(buf.tobytes()).decode()


# ---------------------------------------------------------------- T-050: vectores
def test_vector_128_normalizado_y_comparable(emb, rostro, otro):
    a = emb.embed(rostro, emb.detect(rostro)[0])
    b = emb.embed(cv2.flip(rostro, 1), emb.detect(cv2.flip(rostro, 1))[0])
    c = emb.embed(otro, emb.detect(otro)[0])
    assert a.shape == (faceid.DIMS,) and abs(float(np.linalg.norm(a)) - 1) < 1e-4
    assert faceid.cosine(a, b) > faceid.MATCH_COSINE + 0.2          # misma persona
    assert faceid.cosine(a, c) < faceid.MATCH_COSINE                # personas distintas


# ---------------------------------------------------------------- T-051: calidad de la ráfaga
@pytest.mark.parametrize("make,reason", [
    (lambda z: cv2.GaussianBlur(z, (0, 0), 9), "borrosa"),
    (lambda z: (z * 0.25).astype(np.uint8), "oscuro"),
    (lambda z: np.clip(z * 0.5 + 200, 0, 255).astype(np.uint8), "luz"),
    (lambda z: cv2.resize(z, None, fx=0.25, fy=0.25), "pequeño"),
    (lambda z: np.zeros_like(z), "ningún rostro"),
])
def test_fotograma_malo_se_descarta_con_motivo(emb, rostro, make, reason):
    r = faceburst.analyze_frame(make(rostro), emb)
    assert not r["ok"] and reason in r["reason"]


def test_dos_rostros_se_descartan(emb, img):
    r = faceburst.analyze_frame(img, emb)
    assert not r["ok"] and "más de un rostro" in r["reason"]


def test_rafaga_mezclada_conserva_solo_lo_bueno(emb, rostro, otro, img):
    frames = good_variants(rostro) + [cv2.GaussianBlur(rostro, (0, 0), 9), (rostro * 0.25).astype(np.uint8), img, otro, None]
    res = faceburst.process_burst(frames, emb)
    assert res["usable"] and faceburst.MIN_VECTORS <= res["accepted"] <= faceburst.MAX_VECTORS
    ref = emb.embed(rostro, emb.detect(rostro)[0])
    assert all(faceid.cosine(v, ref) > faceid.MATCH_COSINE for v in res["vectors"])          # nadie más se coló
    bad = {r["index"] for r in res["rejected"]}
    assert {7, 8, 9, 11} <= bad                                                              # borroso, oscuro, 2 rostros, ilegible
    assert res["accepted"] + len(res["rejected"]) == len(frames)


def test_rafaga_con_pocas_buenas_no_alcanza(emb, rostro):
    res = faceburst.process_burst([rostro, cv2.GaussianBlur(rostro, (0, 0), 9), (rostro * 0.25).astype(np.uint8)], emb)
    assert not res["usable"] and "al menos" in res["message"]


def test_seleccion_pura():
    rng = np.random.default_rng(1)
    base = faceid.normalize(rng.normal(size=128))

    def near(noise):
        return faceid.normalize(base + noise * rng.normal(size=128))
    items = [{"vec": near(0.05), "quality": q, "index": i} for i, q in enumerate(range(20))]
    chosen, rej = faceburst.select_vectors(items, max_n=10)
    assert len(chosen) == 10 and len(chosen) + len(rej) == 20                                # tope del servidor
    dup = [{"vec": base, "quality": 1, "index": i} for i in range(5)]
    chosen, rej = faceburst.select_vectors(dup)
    assert len(chosen) == 1 and len(rej) == 4                                                # idénticos: uno solo
    mixed = [{"vec": faceid.normalize(rng.normal(size=128)), "quality": 1, "index": i} for i in range(6)]
    chosen, rej = faceburst.select_vectors(mixed)
    assert chosen == [] and len(rej) == 6                                                    # ninguna coincide con otra


# ---------------------------------------------------------------- T-052: perfiles cifrados y permanentes
def test_perfil_cifrado_y_exento_de_purga(tmp_path):
    db = Database(tmp_path / "e.db", SecretBox())
    vec = [0.123456, -0.654321] + [0.01] * 126
    eid = db.employee_create("emp-1", "María Pérez Secreta", "maria@ejemplo.com", "+52 555 123 4567", "inscrito", 7,
                             "cai-v1-borrador", time.time(), "admin", [vec], "sface", "2021dec", sent=True)
    with db._conn() as c:                                        # 20 h después de crearlo (pasada la retención de 16 h)
        c.execute("UPDATE employees SET created_at=?", (time.time() - 20 * 3600,))
        c.execute("UPDATE employee_faces SET created_at=?", (time.time() - 20 * 3600,))
    db.kw_event_add(1, "x", "mal_sonante", 0.9)
    db.ai_write(1, 0, [], 1.0, "m", history=True)
    db.zone_history_add(1, 1, "z", 60, {"samples": 1, "avg": 1, "min": 1, "max": 1})
    db.heat_add(1, {"1": 1.0})                                     # cada escritura dispara su purga
    e = db.employee_get(eid)
    assert e["name"] == "María Pérez Secreta" and e["faces"] == 1                     # sigue ahí tras la purga
    raw = b"".join(open(f, "rb").read() for f in tmp_path.glob("e.db*"))
    for secreto in (b"Mar\xc3\xada", b"maria@ejemplo.com", b"555 123", b"0.123456"):
        assert secreto not in raw                                # en el archivo no hay nada legible
    assert db.employee_faces_unsent(eid) == []                    # ya enviados


def test_baja_borra_todo_y_deja_solo_el_id(tmp_path):
    db = Database(tmp_path / "e.db", SecretBox())
    eid = db.employee_create("emp-2", "Luis", "", "", "inscrito", 1, "v", time.time(), "admin", [[0.1] * 128], "sface", "1")
    assert db.employee_delete(eid) == "emp-2"
    assert db.employee_list() == [] and db.employee_get(eid) is None
    with db._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM employee_faces").fetchone()[0] == 0
    assert [w["external_id"] for w in db.withdrawals_pending()] == ["emp-2"]


# ---------------------------------------------------------------- servidor simulado en proceso
class FakeServer:
    def __init__(self):
        self.state, self.down, self.calls = fake.new_employee_state(), False, []
        self.fail_faces_after = None                              # número de vectores tras el que falla `faces`

    def __call__(self, method, url, key, body=None, timeout=30):
        if self.down:
            raise IngestNetworkError("sin red")
        if key != KEY:
            return 401, {"error": "token"}
        if method == "GET":
            from urllib.parse import urlparse, parse_qs
            self.calls.append("list")
            return fake.employees_list(self.state, parse_qs(urlparse(url).query))
        action = url.rsplit("/", 1)[-1]
        self.calls.append(action)
        if action == "faces" and self.fail_faces_after is not None and self.calls.count("faces") > self.fail_faces_after:
            return 503, {"error": "caído"}
        return fake.employees_endpoint(self.state, action, json.loads(body))


@pytest.fixture
def ctx(tmp_path, emb):
    db = Database(tmp_path / "s.db", SecretBox())
    srv = FakeServer()
    app = server.create_app(db, None, start_gateway=False, ingest_poster=srv, face_embedder=emb)
    c = TestClient(app, headers={"X-CameraAI": "1"})
    assert c.post("/api/setup", json={"username": "admin", "password": PASSWORD}).status_code == 200
    assert c.put("/api/settings", json={"server_host": "127.0.0.1:9", "server_https": False, "api_key": KEY}).status_code == 200
    return c, db, srv


def body(rostro, **kw):
    d = {"name": "María Pérez", "email": "maria@ejemplo.com", "phone": "+52 555 123 4567", "consent_accepted": True,
         "policy_version": "cai-v1-borrador", "frames": [jpg_b64(f) for f in good_variants(rostro)]}
    d.update(kw)
    return d


# ---------------------------------------------------------------- T-053/T-055: alta
def test_alta_completa(ctx, rostro):
    c, db, srv = ctx
    r = c.post("/api/employees", json=body(rostro, external_id="emp-77"))
    assert r.status_code == 200, r.text
    e = r.json()["employee"]
    assert e["status"] == "inscrito" and e["external_id"] == "emp-77" and e["faces"] >= 3 and e["faces_pending"] == 0
    assert srv.calls[0] == "register" and srv.calls.count("faces") == e["faces"]
    person = srv.state["people"]["emp-77"]
    assert person["consent"]["policy_version"] == "cai-v1-borrador" and len(person["faces"]) == e["faces"]
    assert {k: person["faces"][0][k] for k in ("model", "model_version", "dims")} == {"model": "sface", "model_version": "2021dec", "dims": 128}
    lst = c.get("/api/employees").json()
    assert [x["external_id"] for x in lst["employees"]] == ["emp-77"] and lst["consent"]["draft"] is True
    assert "email" not in lst["employees"][0] and c.get(f"/api/employees/{e['id']}").json()["email"] == "maria@ejemplo.com"
    assert KEY not in r.text and KEY not in json.dumps(lst)
    with db._conn() as cn:
        rows = [dict(x) for x in cn.execute("SELECT action, detail FROM audit")]
    assert "empleado_alta" in [r["action"] for r in rows]
    assert "María" not in " ".join(r["detail"] or "" for r in rows)        # la auditoría no lleva nombres


def test_id_generado_y_duplicado(ctx, rostro):
    c, _, _ = ctx
    r = c.post("/api/employees", json=body(rostro))
    assert r.json()["employee"]["external_id"].startswith("emp-")
    ext = r.json()["employee"]["external_id"]
    assert c.post("/api/employees", json=body(rostro, external_id=ext)).status_code == 409
    assert c.post("/api/employees", json=body(rostro, external_id="con espacio")).status_code == 422


def test_sin_consentimiento_no_hay_alta(ctx, rostro):
    c, db, srv = ctx
    assert c.post("/api/employees", json=body(rostro, consent_accepted=False)).status_code == 422
    assert c.post("/api/employees", json=body(rostro, policy_version="otra")).status_code == 422
    assert srv.calls == [] and db.employee_list() == []


def test_validaciones_de_datos(ctx, rostro):
    c, _, _ = ctx
    assert c.post("/api/employees", json=body(rostro, email="no-es-correo")).status_code == 422
    assert c.post("/api/employees", json=body(rostro, phone="abc")).status_code == 422
    assert c.post("/api/employees", json=body(rostro, name="   ")).status_code == 422
    assert c.post("/api/employees", json=body(rostro, frames=[])).status_code == 422


def test_ráfaga_mala_no_envía_nada(ctx, rostro):
    c, db, srv = ctx
    bad = [jpg_b64(cv2.GaussianBlur(rostro, (0, 0), 9))] * 5
    r = c.post("/api/employees", json=body(rostro, frames=bad))
    assert r.status_code == 422 and "borrosa" in r.json()["detail"]
    assert srv.calls == [] and db.employee_list() == []


def test_check_informa_sin_guardar(ctx, rostro):
    c, db, srv = ctx
    frames = [jpg_b64(f) for f in good_variants(rostro)] + [jpg_b64(cv2.GaussianBlur(rostro, (0, 0), 9))]
    r = c.post("/api/employees/check", json={"frames": frames}).json()
    assert r["usable"] and r["total"] == 8 and any(x["index"] == 7 and "borrosa" in x["reason"] for x in r["rejected"])
    assert srv.calls == [] and db.employee_list() == []


def test_sin_servidor_configurado(ctx, rostro):
    c, db, srv = ctx
    c.put("/api/settings", json={"clear_api_key": True})
    r = c.post("/api/employees", json=body(rostro))
    assert r.status_code == 409 and "Configuración" in r.json()["detail"] and db.employee_list() == []


def test_servidor_caido_no_guarda_nada(ctx, rostro):
    c, db, srv = ctx
    srv.down = True
    r = c.post("/api/employees", json=body(rostro))
    assert r.status_code == 502 and "Sin conexión" in r.json()["detail"] and db.employee_list() == []


@pytest.mark.parametrize("setup,status", [("blocked", 409), ("badkey", 502)])
def test_rechazos_del_servidor(ctx, rostro, setup, status):
    c, db, srv = ctx
    if setup == "blocked":
        srv.state["blocked"].add("emp-9")
    else:
        c.put("/api/settings", json={"api_key": "otra_clave_incorrecta_123456"})
    r = c.post("/api/employees", json=body(rostro, external_id="emp-9"))
    assert r.status_code == status and db.employee_list() == []
    if setup == "blocked":
        assert "baja" in r.json()["detail"]


def test_falla_a_medio_envio_y_reintento(ctx, rostro):
    c, db, srv = ctx
    srv.fail_faces_after = 1
    r = c.post("/api/employees", json=body(rostro, external_id="emp-5"))
    assert r.status_code == 200 and r.json()["warning"]
    e = r.json()["employee"]
    assert e["status"] == "registrado" and e["faces_pending"] == e["faces"] - 1 and e["last_error"]
    assert c.post(f"/api/employees/{e['id']}/retry").status_code == 502
    srv.fail_faces_after = None
    done = c.post(f"/api/employees/{e['id']}/retry")
    assert done.status_code == 200 and done.json()["status"] == "inscrito" and done.json()["faces_pending"] == 0
    assert len(srv.state["people"]["emp-5"]["faces"]) == e["faces"]            # sin duplicar los ya enviados


# ---------------------------------------------------------------- T-056: baja
def test_baja_con_servidor(ctx, rostro):
    c, db, srv = ctx
    eid = c.post("/api/employees", json=body(rostro, external_id="emp-6")).json()["employee"]["id"]
    r = c.delete(f"/api/employees/{eid}")
    assert r.json() == {"deleted": True, "server_notified": True, "pending_withdrawals": 0}
    assert db.employee_list() == [] and "emp-6" not in srv.state["people"] and db.withdrawals_pending() == []


def test_baja_con_servidor_caido_queda_pendiente_y_se_reintenta(ctx, rostro):
    c, db, srv = ctx
    eid = c.post("/api/employees", json=body(rostro, external_id="emp-7")).json()["employee"]["id"]
    srv.down = True
    r = c.delete(f"/api/employees/{eid}")
    assert r.json()["deleted"] and not r.json()["server_notified"]
    assert db.employee_list() == []                                          # el vector ya no está en el equipo
    assert [w["external_id"] for w in db.withdrawals_pending()] == ["emp-7"]
    assert c.get("/api/employees").json()["pending_withdrawals"] == 1
    srv.down, n = False, srv.calls.count("withdraw")
    assert c.post("/api/employee-withdrawals/retry").json() == {"pending_withdrawals": 0}
    assert srv.calls.count("withdraw") == n + 1 and srv.state["people"].get("emp-7") is None
    c.post("/api/employee-withdrawals/retry")
    assert srv.calls.count("withdraw") == n + 1                              # avisado una sola vez


def test_alta_nueva_primero_avisa_la_baja_anterior(ctx, rostro):
    c, db, srv = ctx
    eid = c.post("/api/employees", json=body(rostro, external_id="emp-8")).json()["employee"]["id"]
    srv.down = True
    c.delete(f"/api/employees/{eid}")
    srv.down = False
    r = c.post("/api/employees", json=body(rostro, external_id="emp-8"))
    assert r.status_code == 200 and db.withdrawals_pending() == []
    assert srv.state["people"]["emp-8"]["faces"], "el alta nueva no debe borrarse con la baja vieja"


# ---------------------------------------------------------------- seguridad
def test_solo_administradores_y_sesion(ctx, rostro):
    c, db, _ = ctx
    anon = TestClient(c.app, headers={"X-CameraAI": "1"})
    for method, path in [("get", "/api/employees"), ("post", "/api/employees"), ("post", "/api/employees/check"),
                         ("delete", "/api/employees/1"), ("post", "/api/employees/1/retry"), ("get", "/api/employees/1"), ("put", "/api/employees/1")]:
        kw = {"json": {"name": "x"}} if method in ("post", "put") else {}
        assert getattr(anon, method)(path, **kw).status_code == 401, path
    db.create_user("operador", PASSWORD, "viewer")
    op = TestClient(c.app, headers={"X-CameraAI": "1"})
    assert op.post("/api/login", json={"username": "operador", "password": PASSWORD}).status_code == 200
    assert op.get("/api/employees").status_code == 403
    assert op.post("/api/employees", json=body(rostro)).status_code == 403
    assert op.delete("/api/employees/1").status_code == 403
    assert op.put("/api/employees/1", json={"name": "x"}).status_code == 403


def test_no_se_guardan_imagenes(ctx, rostro, tmp_path):
    c, _, _ = ctx
    before = {p.name for p in tmp_path.rglob("*")}
    c.post("/api/employees", json=body(rostro))
    new = {p.name for p in tmp_path.rglob("*")} - before
    assert not any(n.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")) for n in new)


# ---------------------------------------------------------------- edición de contacto
def test_editar_contacto_sincroniza(ctx, rostro):
    c, db, srv = ctx
    e = c.post("/api/employees", json=body(rostro, external_id="emp-ed")).json()["employee"]
    caras = len(srv.state["people"]["emp-ed"]["faces"])
    r = c.put(f"/api/employees/{e['id']}", json={"name": "María Gómez", "email": "nuevo@ejemplo.com", "phone": ""})
    assert r.status_code == 200, r.text
    assert r.json()["email"] == "nuevo@ejemplo.com" and r.json()["name"] == "María Gómez"
    p = srv.state["people"]["emp-ed"]
    assert p["name"] == "María Gómez" and p["email"] == "nuevo@ejemplo.com" and len(p["faces"]) == caras   # rostros intactos
    assert p["consent"]["policy_version"] == "cai-v1-borrador"
    assert c.get(f"/api/employees/{e['id']}").json()["email"] == "nuevo@ejemplo.com"
    with db._conn() as cn:
        rows = [dict(x) for x in cn.execute("SELECT action, detail FROM audit")]
    assert "empleado_edicion" in [x["action"] for x in rows]
    assert "Gómez" not in " ".join(x["detail"] or "" for x in rows) and "nuevo@" not in " ".join(x["detail"] or "" for x in rows)


def test_editar_contacto_sin_cambios_no_llama(ctx, rostro):
    c, _, srv = ctx
    e = c.post("/api/employees", json=body(rostro, external_id="emp-nc")).json()["employee"]
    n = len(srv.calls)
    assert c.put(f"/api/employees/{e['id']}", json={"name": "María Pérez", "email": "maria@ejemplo.com", "phone": "+52 555 123 4567"}).status_code == 200
    assert len(srv.calls) == n


def test_editar_contacto_fallos_no_cambian_local(ctx, rostro):
    c, _, srv = ctx
    e = c.post("/api/employees", json=body(rostro, external_id="emp-f1")).json()["employee"]
    e2 = c.post("/api/employees", json=body(rostro, external_id="emp-f2", email="otra@ejemplo.com")).json()["employee"]
    r = c.put(f"/api/employees/{e['id']}", json={"name": "María Pérez", "email": "otra@ejemplo.com"})   # correo de otra persona
    assert r.status_code == 409 and "correo" in r.json()["detail"].lower()
    srv.down = True
    r = c.put(f"/api/employees/{e['id']}", json={"name": "Otro Nombre", "email": "maria@ejemplo.com"})
    assert r.status_code == 502
    srv.down = False
    d = c.get(f"/api/employees/{e['id']}").json()
    assert d["name"] == "María Pérez" and d["email"] == "maria@ejemplo.com"                  # local intacto
    assert c.put(f"/api/employees/{e['id']}", json={"name": "X", "email": "malcorreo"}).status_code == 422
    assert c.put("/api/employees/9999", json={"name": "X"}).status_code == 404
    srv.state["blocked"].add("emp-f1")
    assert c.put(f"/api/employees/{e['id']}", json={"name": "Nuevo"}).status_code == 409



# ---------------------------------------------------------------- sincronización manual
def _alta(c, rostro, ext, **kw):
    r = c.post("/api/employees", json=body(rostro, external_id=ext, **kw))
    assert r.status_code == 200, r.text
    return r.json()["employee"]


def test_sync_todo_igual(ctx, rostro):
    c, _, _ = ctx
    _alta(c, rostro, "emp-s1")
    r = c.post("/api/employees/sync")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["checked"] == 1 and j["ok"] == 1 and not j["resent"] and not j["revoked"] and not j["failed"] and not j["imported"]


def test_sync_el_servidor_manda_si_tiene_vectores_distintos(ctx, rostro):
    c, db, srv = ctx
    e = _alta(c, rostro, "emp-s2")
    srv.state["people"]["emp-s2"]["faces"] = srv.state["people"]["emp-s2"]["faces"][:2]      # otro local reemplazó los vectores
    j = c.post("/api/employees/sync").json()
    assert j["updated"] == ["emp-s2"] and not j["failed"]
    assert c.get("/api/employees").json()["employees"][0]["faces"] == 2                      # el servidor es la verdad compartida
    assert c.post("/api/employees/sync").json()["ok"] == 1                                   # y la siguiente ya está al día


def test_sync_sin_vectores_en_servidor_usa_pendientes(ctx, rostro):
    c, _, srv = ctx
    e = _alta(c, rostro, "emp-s3")
    srv.state["people"]["emp-s3"]["faces"] = []                                               # consentimiento sin vectores
    j = c.post("/api/employees/sync").json()
    assert j["resent"] == ["emp-s3"] and len(srv.state["people"]["emp-s3"]["faces"]) == e["faces"]


def test_sync_revocado_en_el_servidor_borra_vectores_locales(ctx, rostro):
    c, db, srv = ctx
    e = _alta(c, rostro, "emp-s4")
    srv.state["people"]["emp-s4"]["withdrawn"] = True                                         # baja por el portal
    j = c.post("/api/employees/sync").json()
    assert j["revoked"] == ["emp-s4"]
    with db._conn() as cn:
        assert cn.execute("SELECT COUNT(*) FROM employee_faces").fetchone()[0] == 0
    got = c.get("/api/employees").json()["employees"][0]
    assert got["status"] == "revocado" and got["faces"] == 0
    assert c.post("/api/employees/sync").json()["ok"] == 1                                    # segunda vez: ya está al día
    assert c.delete(f"/api/employees/{e['id']}").status_code == 200                           # la baja local sigue funcionando


def test_sync_importa_el_100_por_ciento(ctx, rostro):
    c, db, srv = ctx
    _alta(c, rostro, "emp-s5")
    vec = [0.1] * 128
    srv.state["people"]["emp-otro"] = {"person_id": 98, "withdrawn": False, "name": "De Otro Local",
        "faces": [{"model": "sface", "model_version": "2021dec", "dims": 128, "embedding": vec} for _ in range(3)]}
    srv.state["people"]["emp-pend"] = {"person_id": 99, "faces": [], "withdrawn": False, "name": "Del Portal"}
    srv.state["people"]["emp-raro"] = {"person_id": 97, "withdrawn": False, "name": "x",
        "faces": [{"model": "arcface", "model_version": "1", "dims": 128, "embedding": vec}]}   # otro modelo: no comparable
    j = c.post("/api/employees/sync").json()
    assert sorted(j["imported"]) == ["emp-otro", "emp-pend"] and [f["external_id"] for f in j["failed"]] == ["emp-raro"]
    by = {x["external_id"]: x for x in c.get("/api/employees").json()["employees"]}
    assert by["emp-otro"]["faces"] == 3 and by["emp-otro"]["status"] == "inscrito" and by["emp-otro"]["source"] == "servidor"
    assert by["emp-pend"]["faces"] == 0 and by["emp-pend"]["status"] == "pendiente" and by["emp-pend"]["name"] == "Del Portal"
    assert "emp-raro" not in by and by["emp-s5"]["source"] == "local"
    with db._conn() as cn:
        assert cn.execute("SELECT COUNT(*) FROM employee_faces WHERE employee_id=? AND sent=1", (by["emp-otro"]["id"],)).fetchone()[0] == 3
    # ni se edita ni se da de baja desde aquí (la baja revocaría a la persona en todos los locales)
    assert c.put(f"/api/employees/{by['emp-otro']['id']}", json={"name": "Z"}).status_code == 409
    assert c.delete(f"/api/employees/{by['emp-otro']['id']}").status_code == 409
    assert "emp-otro" in srv.state["people"] and srv.state["people"]["emp-otro"]["withdrawn"] is False
    # cuando desaparece del servidor se quita de aquí y queda al día
    srv.state["people"]["emp-otro"]["withdrawn"] = True
    j = c.post("/api/employees/sync").json()
    assert j["removed"] == ["emp-otro"] and "emp-otro" not in {x["external_id"] for x in c.get("/api/employees").json()["employees"]}
    # lo que le toca a otro local y luego se captura allá: de pendiente a inscrito
    srv.state["people"]["emp-pend"]["faces"] = [{"model": "sface", "model_version": "2021dec", "dims": 128, "embedding": vec}]
    assert c.post("/api/employees/sync").json()["updated"] == ["emp-pend"]


def test_sync_importa_persona_sin_consentimiento_del_servidor_no(ctx, rostro):
    c, _, srv = ctx
    srv.state["people"]["emp-w"] = {"person_id": 5, "faces": [], "withdrawn": True, "name": "Revocada"}   # consentimiento revocado
    assert c.post("/api/employees/sync").json()["imported"] == []


def test_sync_automatica_3am_con_reintentos(ctx, rostro):
    from datetime import datetime, timezone
    c, db, srv = ctx
    c.put("/api/settings", json={"timezone": "UTC"})
    tick = c.app.state.emp_sync_tick
    t = lambda h, m=0, d=10: datetime(2027, 1, d, h, m, tzinfo=timezone.utc).timestamp()
    _alta(c, rostro, "emp-a")
    srv.down = True
    assert tick(t(2, 59)) == ""                                            # antes de las 3:00 no hace nada
    assert tick(t(3, 0)) == "fallo" and srv.calls.count("list") == 0       # intento 1 (sin red)
    assert tick(t(3, 0)) == ""                                             # debe esperar un tiempo aleatorio
    wait = c.app.state.emp_sync_wait()
    assert 30 <= wait <= 20 * 60
    srv.down = False
    srv.state["people"]["emp-nuevo"] = {"person_id": 55, "faces": [], "withdrawn": False, "name": "Nuevo"}
    assert tick(t(3, 0) + wait + 1) == "ok" and srv.calls.count("list") == 1  # reintento correcto: importa
    assert tick(t(4, 0)) == "" and srv.calls.count("list") == 1               # ya se hizo hoy
    assert tick(t(3, 5, 11)) == "ok"                                          # al día siguiente vuelve a correr
    with db._conn() as cn:
        assert cn.execute("SELECT COUNT(*) FROM employees WHERE external_id='emp-nuevo'").fetchone()[0] == 1


def test_sync_automatica_agota_3_intentos(ctx, rostro):
    from datetime import datetime, timezone
    c, db, srv = ctx
    c.put("/api/settings", json={"timezone": "UTC"})
    tick = c.app.state.emp_sync_tick
    base = datetime(2027, 2, 1, 3, 0, tzinfo=timezone.utc).timestamp()
    _alta(c, rostro, "emp-b")
    srv.down = True
    now, res = base, []
    for _ in range(6):
        res.append(tick(now))
        now += 21 * 60                                                      # siempre más que la espera máxima (20 min)
    assert res[:3] == ["fallo", "fallo", "agotado"] and res[3:] == ["", "", ""]   # 1 intento + 2 reintentos, luego espera al día siguiente
    with db._conn() as cn:
        acts = [r[0] for r in cn.execute("SELECT action FROM audit")]
    assert acts.count("empleado_sync_agotada") == 1 and acts.count("empleado_sync_fallida") == 3


def test_sync_errores_y_permisos(ctx, rostro):
    c, db, srv = ctx
    _alta(c, rostro, "emp-s6")
    srv.down = True
    assert c.post("/api/employees/sync").status_code == 502
    srv.down = False
    assert c.get("/api/employees").json()["employees"][0]["status"] == "inscrito"             # sin red no se toca nada
    db.create_user("operador", PASSWORD, "viewer")
    op = TestClient(c.app, headers={"X-CameraAI": "1"})
    op.post("/api/login", json={"username": "operador", "password": PASSWORD})
    assert op.post("/api/employees/sync").status_code == 403
    assert TestClient(c.app, headers={"X-CameraAI": "1"}).post("/api/employees/sync").status_code == 401
