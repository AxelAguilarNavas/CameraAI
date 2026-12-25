"""Reconocimiento en la cámara (plan 2): webcams, tracker, galería, identidad, estancias, envío y API."""
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cameraai import server, stays_sync, webcams
from cameraai.ai import faceid
from cameraai.ai.gallery import Gallery, RecogConfig
from cameraai.ai.identity import ANON, CONFIRMED, RECONFIRM, IdentityManager
from cameraai.ai.recognition import CameraRecognizer, load_policy
from cameraai.ai.stays import StayManager, zones_of_box
from cameraai.ai.tracker import Tracker, iou
from cameraai.db import Database
from cameraai.ingest import IngestNetworkError
from cameraai.paths import PROJECT_ROOT
from cameraai.secrets_store import SecretBox

sys.path.insert(0, str(PROJECT_ROOT / "tools"))
import fake_ingest_server as fake  # noqa: E402
import fake_scene  # noqa: E402

ASSETS = Path(__file__).parent / "assets"
KEY = "ak_prueba_reconocimiento_123456"
PASSWORD = "ClaveDePruebaLarga#1"
needs_models = pytest.mark.skipif(not faceid.available(), reason="faltan los modelos de rostros (tools/fetch_models.py rostros)")


# ================================================================ T-062: webcams
def test_parser_avfoundation_real_del_mac():
    devs = webcams.parse_avfoundation((ASSETS / "ffmpeg_avfoundation_macos.txt").read_text())
    assert devs == [{"index": 0, "name": "Cámara FaceTime HD"}]          # el micrófono no aparece


def test_parser_avfoundation_omite_capturas_de_pantalla_y_audio():
    txt = ("[AVFoundation indev @ 0x1] AVFoundation video devices:\n[AVFoundation indev @ 0x1] [0] FaceTime HD Camera\n"
           "[AVFoundation indev @ 0x1] [1] Logitech C920\n[AVFoundation indev @ 0x1] [2] Capture screen 0\n"
           "[AVFoundation indev @ 0x1] AVFoundation audio devices:\n[AVFoundation indev @ 0x1] [0] Built-in Microphone\n")
    assert [d["name"] for d in webcams.parse_avfoundation(txt)] == ["FaceTime HD Camera", "Logitech C920"]
    assert webcams.parse_avfoundation("") == []


def test_parser_dshow_formato_nuevo_y_antiguo():
    nuevo = webcams.parse_dshow((ASSETS / "ffmpeg_dshow_windows_nuevo.txt").read_text())
    assert [d["name"] for d in nuevo] == ["Integrated Camera", "OBS Virtual Camera"]       # el micrófono se descarta
    antiguo = webcams.parse_dshow((ASSETS / "ffmpeg_dshow_windows_antiguo.txt").read_text())
    assert antiguo == [{"index": 0, "name": "USB2.0 HD UVC WebCam"}]


def test_parser_v4l2_ignora_nodos_de_metadatos():
    entries = [("/dev/video0", "Integrated Camera: Integrated C", "0"), ("/dev/video1", "Integrated Camera: Integrated C", "1"),
               ("/dev/video2", "UVC Camera (046d:0825)", "0")]
    devs = webcams.parse_v4l2(entries)
    assert [d["path"] for d in devs] == ["/dev/video0", "/dev/video2"]


def test_list_webcams_por_sistema_y_fuente_go2rtc():
    mac = webcams.list_webcams(runner=lambda a: (ASSETS / "ffmpeg_avfoundation_macos.txt").read_text(), platform="macos")
    assert mac[0]["device"] == "Cámara FaceTime HD"
    assert webcams.go2rtc_source("macos", mac[0], 1280, 720, 15) == "ffmpeg:device?video=0&video_size=1280x720&framerate=15#video=h264"
    win = webcams.list_webcams(runner=lambda a: (ASSETS / "ffmpeg_dshow_windows_nuevo.txt").read_text(), platform="windows")
    assert "video=Integrated%20Camera" in webcams.go2rtc_source("windows", win[0])
    lin = webcams.list_webcams(linux_entries=[("/dev/video0", "Cam", "0")], platform="linux")
    assert lin[0]["device"] == "/dev/video0" and "video=/dev/video0" in webcams.go2rtc_source("linux", lin[0])
    assert webcams.resolve("Cámara FaceTime HD", mac, "macos")["index"] == 0 and webcams.resolve("otra", mac, "macos") is None
    assert webcams.list_webcams(runner=lambda a: "", platform="macos") == []


# ================================================================ T-068: tracker
def box_at(x, y, w=0.1, h=0.3):
    return [x, y, x + w, y + h]


def test_tracker_mantiene_el_id_al_caminar():
    tr, ids = Tracker(), set()
    for k in range(40):
        out = tr.update([box_at(0.02 + 0.02 * k, 0.3)], k * 0.2)       # 0.1 de ancho por segundo
        ids.add(out[0].id)
    assert ids == {1}


def test_tracker_dos_personas_separadas_no_se_mezclan():
    tr = Tracker()
    for k in range(30):
        a, b = box_at(0.05 + 0.01 * k, 0.1), box_at(0.7 - 0.01 * k, 0.55)
        out = tr.update([a, b], k * 0.2)
        assert [t.id for t in out] == [1, 2] and not any(t.crossed for t in out)


def test_tracker_cruce_marca_y_no_transfiere_en_cruce_simple():
    tr = Tracker()
    last = None
    flagged = False
    for k in range(40):                                # se cruzan en k=20 con diferencia de altura
        a, b = box_at(0.05 + 0.02 * k, 0.30), box_at(0.85 - 0.02 * k, 0.36)
        out = tr.update([a, b], k * 0.2)
        flagged = flagged or any(t.crossed for t in out)
        last = out
    assert flagged                                      # avisa del cruce
    assert [t.id for t in last] == [1, 2]               # y cada uno conserva su id


def test_tracker_persona_que_sale_y_vuelve_es_track_nuevo():
    tr = Tracker(max_age=1.0)
    tr.update([box_at(0.4, 0.3)], 0.0)
    assert tr.update([], 0.5) == []
    tr.update([], 3.0)                                  # pasó max_age: el track se olvida
    assert tr.update([box_at(0.4, 0.3)], 3.5)[0].id == 2


def test_iou():
    assert iou([0, 0, 1, 1], [0, 0, 1, 1]) == 1 and iou([0, 0, 1, 1], [2, 2, 3, 3]) == 0


# ================================================================ T-067: galería
def vec(seed, dims=128):
    return faceid.normalize(np.random.default_rng(seed).normal(size=dims))


def noisy(v, amount, seed):
    return faceid.normalize(v + np.random.default_rng(seed).normal(size=len(v)) * amount)


def test_galeria_acierta_rechaza_desconocidos_y_exige_ventaja():
    a, b = vec(1), vec(2)
    g, cfg = Gallery({"ana": [a, noisy(a, 0.05, 9)], "beto": [b]}), RecogConfig()
    assert g.match(noisy(a, 0.1, 3), cfg)[0] == "ana"
    assert g.match(noisy(b, 0.1, 4), cfg)[0] == "beto"
    assert g.match(vec(99), cfg)[0] is None                                    # desconocido
    mix = faceid.normalize(a + b)                                              # parecido a ambos: sin ventaja suficiente
    who, best, second = g.match(mix, RecogConfig(similarity=0.3, margin=0.2))
    assert who is None and abs(best - second) < 0.2
    assert Gallery({}).match(a, cfg) == (None, 0.0, 0.0)


def test_configuracion_valida_limites():
    c = RecogConfig.from_dict({"similarity": 0.5, "min_obs": 99, "margin": "x", "reverify_s": True})
    assert c.similarity == 0.5 and c.min_obs == 3 and c.margin == 0.05 and c.reverify_s == 10.0


# ================================================================ T-069: identidad
def im(**kw):
    return IdentityManager(RecogConfig(**kw))


def test_identificacion_con_votos():
    m = im(min_obs=3)
    for k in range(2):
        m.observe(1, k, "ana", 0.6)
    assert m.state_of(1) == ANON and m.name_of(1) is None
    m.observe(1, 2, "ana", 0.6)
    assert m.state_of(1) == CONFIRMED and m.name_of(1) == "ana"


def test_desconocido_no_se_confirma_y_la_duda_entre_dos_tampoco():
    m = im(min_obs=3)
    for k in range(10):
        m.observe(1, k, None)
    assert m.name_of(1) is None
    for k in range(6):
        m.observe(2, k, "ana" if k % 2 == 0 else "beto", 0.5)
    assert m.name_of(2) is None


def test_reverificacion_cada_x_segundos_y_perdida_de_rostro():
    m = im(min_obs=1, reverify_s=10, check_every_s=0.5)
    m.observe(1, 0, "ana", 0.7)
    assert m.state_of(1) == CONFIRMED
    assert not m.needs_check(1, 5) and m.needs_check(1, 10.5)                  # ya confirmado: solo cada X s
    m.mark_try(1, 10.5)                                                        # no se vio el rostro: no cuenta en contra
    assert m.name_of(1) == "ana" and m.needs_check(1, 11.1)


def test_contradiccion_sostenida_descarta_el_nombre():
    m = im(min_obs=1, contradict_n=3)
    m.observe(1, 0, "ana", 0.7)
    assert m.observe(1, 10, "beto", 0.6) is None and m.observe(1, 11, None) is None
    assert m.name_of(1) == "ana"
    assert m.observe(1, 12, "beto", 0.6) == "ana"                              # 3.ª contradicción seguida
    assert m.name_of(1) is None and m.state_of(1) == ANON
    m.observe(1, 20, "ana", 0.7)                                               # una coincidencia entre medias reinicia la cuenta
    m.observe(1, 30, None); m.observe(1, 31, "ana", 0.7); m.observe(1, 32, None); m.observe(1, 33, None)
    assert m.name_of(1) == "ana"


def test_cruce_pasa_a_reconfirmar_y_exige_nuevas_pruebas():
    m = im(min_obs=2)
    m.observe(1, 0, "ana", 0.7); m.observe(1, 1, "ana", 0.7)
    assert m.mark_crossed(1, 2) == "ana" and m.state_of(1) == RECONFIRM and m.name_of(1) is None
    assert m.needs_check(1, 3)
    m.observe(1, 3, "ana", 0.7); assert m.name_of(1) is None
    m.observe(1, 4, "ana", 0.7); assert m.name_of(1) == "ana"
    assert m.forget(set()) == {1: "ana"} and m.ids == {}


# ================================================================ T-071: estancias
ZONAS = [{"id": 2, "name": "Caja", "kind": "count", "recog": True, "points": [(0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)]},
         {"id": 3, "name": "Bodega", "kind": "count", "recog": True, "points": [(0.5, 0.0), (1.0, 0.0), (1.0, 1.0), (0.5, 1.0)]}]


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "r.db", SecretBox())


def test_zona_por_los_pies_y_camara_completa():
    assert zones_of_box([0.1, 0.1, 0.2, 0.9], ZONAS) == [(2, "Caja")]
    assert zones_of_box([0.6, 0.1, 0.8, 0.9], ZONAS) == [(3, "Bodega")]
    assert zones_of_box([0.1, 0.1, 0.2, 0.9], []) == [(0, "Toda la cámara")]
    assert zones_of_box([0.1, 0.1, 0.2, 0.9], [{"id": 9, "kind": "ignore", "points": ZONAS[1]["points"]}]) == [(0, "Toda la cámara")]
    assert zones_of_box([0.6, 0.1, 0.8, 0.9], [{"id": 9, "kind": "ignore", "points": ZONAS[1]["points"]}]) == []       # zona «no contar»
    sin_rostro = [{**ZONAS[0], "recog": False}, ZONAS[1]]
    assert zones_of_box([0.1, 0.1, 0.2, 0.9], sin_rostro) == []                                                    # zona sin «Rostro»: no se registra
    assert zones_of_box([0.6, 0.1, 0.8, 0.9], sin_rostro) == [(3, "Bodega")]


def test_estancia_abre_actualiza_y_cierra_tras_max_gap(db):
    sm = StayManager(db, 1, max_gap=60)
    sm.update(1000, [("ana", [(2, "Caja")])])
    sm.update(1030, [("ana", [(2, "Caja")])])
    (st,) = db.stays_open(1)
    assert st["stay_id"] == "cam1-z2-ana-1000" and st["entered_at"] == 1000 and st["last_seen_at"] == 1030
    sm.update(1080, [])                                                         # 50 s sin verla: sigue abierta
    assert len(db.stays_open(1)) == 1
    sm.update(1090, [])                                                         # 60 s: se cierra donde se vio por última vez
    assert db.stays_open(1) == []
    (row,) = db.stays_pending()
    assert row["left_at"] == 1030 and row["last_seen_at"] == 1030


def test_cambio_de_zona_cierra_la_anterior_y_reinicio_no_duplica(db):
    sm = StayManager(db, 1, max_gap=300)
    sm.update(100, [("ana", [(2, "Caja")])])
    sm.update(110, [("ana", [(3, "Bodega")])])
    assert [s["zone_id"] for s in db.stays_open(1)] == [3]
    sm2 = StayManager(db, 1, max_gap=300, now=120)                              # reinicio: retoma la abierta
    sm2.update(125, [("ana", [(3, "Bodega")])])
    assert len(db.stays_open(1)) == 1 and db.stays_open(1)[0]["stay_id"] == "cam1-z3-ana-110"
    with db._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM stays").fetchone()[0] == 2
    StayManager(db, 1, max_gap=300, now=125 + 4000)                             # apagado largo: se cierra, no se reabre sola
    assert db.stays_open(1) == []


def test_zona_excluida_no_registra_y_perdida_de_identidad_cierra(db):
    sm = StayManager(db, 1, max_gap=300, excluded={(1, 3)})
    sm.update(100, [("ana", [(3, "Bodega")])])
    assert db.stays_open(1) == [] and db.stays_pending() == []
    sm.update(110, [("ana", [(2, "Caja")])])
    sm.lost("ana")
    assert db.stays_open(1) == [] and db.stays_pending()[0]["left_at"] == 110
    sm.update(120, [("ana", [(2, "Caja")])])                                    # al reconfirmar se abre una nueva
    assert db.stays_open(1)[0]["stay_id"] == "cam1-z2-ana-120"


def test_dos_zonas_solapadas_y_actualizacion_no_marca_cada_cuadro(db):
    sm = StayManager(db, 1, max_gap=300)
    sm.update(100, [("ana", [(2, "Caja"), (3, "Bodega")])])
    assert len(db.stays_open(1)) == 2
    db.stays_confirm("cam1-z2-ana-100", 100, None)
    sm.update(101, [("ana", [(2, "Caja"), (3, "Bodega")])])                     # 1 s después: no vuelve a quedar pendiente
    assert "cam1-z2-ana-100" not in {s["stay_id"] for s in db.stays_pending()}
    sm.update(135, [("ana", [(2, "Caja"), (3, "Bodega")])])                     # pasaron >30 s: sí
    assert "cam1-z2-ana-100" in {s["stay_id"] for s in db.stays_pending()}


def test_baja_del_empleado_borra_sus_estancias(db):
    eid = db.employee_create("ana", "Ana", "", "", "inscrito", 1, "v", time.time(), "admin", [[0.1] * 128], "sface", "2021dec")
    StayManager(db, 1).update(100, [("ana", [(2, "Caja")])])
    assert db.stays_open(1)
    db.employee_delete(eid)
    assert db.stays_open(1) == []


# ================================================================ T-072: envío de estancias
class FakeStaysServer:
    def __init__(self):
        self.state, self.down, self.calls, self.status = fake.new_employee_state(), False, 0, None

    def __call__(self, method, url, key, body=None, timeout=30):
        if self.down:
            raise IngestNetworkError("sin red")
        if key != KEY:
            return 401, {"error": "token"}
        self.calls += 1
        if self.status:
            return self.status, {"error": "x"}
        assert url.endswith("/v1/stays")
        return fake.stays_endpoint(self.state, json.loads(body))


CFG = {"server_host": "127.0.0.1:9", "https": False, "api_key": KEY, "server_https": False}


def alta_servidor(srv, ext="ana"):
    srv.state["people"][ext] = {"person_id": 1, "faces": [], "withdrawn": False, "email": ""}


def test_envio_acepta_y_purga_lo_cerrado(db):
    srv = FakeStaysServer()
    alta_servidor(srv)
    sm = StayManager(db, 1, max_gap=60)
    sm.update(1000, [("ana", [(2, "Caja")])])
    sm.update(1100, [])                                                         # se cierra
    r = stays_sync.flush_stays(db, srv, CFG, now=1200)
    assert r["sent"] == 1 and r["pending"] == 0 and r["error"] == ""
    sent = srv.state["stays"]["cam1-z2-ana-1000"]
    assert sent["left_at"] == 1000 and set(sent) <= fake.STAY_KEYS
    with db._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM stays").fetchone()[0] == 0       # confirmado y cerrado: purgado


def test_envio_abierta_se_actualiza_sin_duplicar(db):
    srv = FakeStaysServer()
    alta_servidor(srv)
    sm = StayManager(db, 1, max_gap=600)
    sm.update(1000, [("ana", [(2, "Caja")])])
    stays_sync.flush_stays(db, srv, CFG, now=1001)
    assert "left_at" not in srv.state["stays"]["cam1-z2-ana-1000"]
    sm.update(1100, [("ana", [(2, "Caja")])])
    stays_sync.flush_stays(db, srv, CFG, now=1101)
    assert len(srv.state["stays"]) == 1 and srv.state["stays"]["cam1-z2-ana-1000"]["last_seen_at"] == 1100
    assert db.stays_pending() == [] and len(db.stays_open(1)) == 1             # abierta: se conserva


def test_envio_rechazadas_por_motivo(db):
    srv = FakeStaysServer()
    alta_servidor(srv, "ana")
    srv.state["excluded_zones"] = [{"camera_id": 1, "zone_id": 3}]
    sm = StayManager(db, 1, max_gap=60)
    sm.update(100, [("ana", [(2, "Caja")]), ("fantasma", [(2, "Caja")]), ("ana", [(3, "Bodega")])])
    r = stays_sync.flush_stays(db, srv, CFG, now=110)
    assert r["sent"] == 1 and r["rejected"] == 2 and r["error"] == ""
    assert db.stays_count_pending() == 0
    st = db.ingest_state_get("stays_status")
    assert {x["reason"] for x in st["last_rejected"]} == {"persona_no_autorizada", "zona_excluida"}


def test_envio_red_caida_conserva_y_recupera_y_7_dias(db):
    srv = FakeStaysServer()
    alta_servidor(srv)
    sm = StayManager(db, 1, max_gap=60)
    sm.update(1000, [("ana", [(2, "Caja")])])
    srv.down = True
    r = stays_sync.flush_stays(db, srv, CFG, now=1010)
    assert "Sin conexión" in r["error"] and r["pending"] == 1 and srv.state["stays"] == {}
    srv.down, srv.status = False, 503
    assert "inesperada" in stays_sync.flush_stays(db, srv, CFG, now=1020)["error"] and db.stays_count_pending() == 1
    srv.status = None
    assert stays_sync.flush_stays(db, srv, CFG, now=1030)["sent"] == 1          # recupera
    # una estancia que lleva más de 7 días sin enviarse se descarta
    StayManager(db, 1, max_gap=60).update(5000, [("ana", [(2, "Caja")])])
    stays_sync.flush_stays(db, FakeStaysServer(), {**CFG, "api_key": "mala"}, now=5000 + 8 * 86400)
    assert db.stays_count_pending() == 0 and db.stays_open(1) == []


def test_envio_sin_servidor_ni_key_incorrecta(db):
    StayManager(db, 1).update(100, [("ana", [(2, "Caja")])])
    assert stays_sync.flush_stays(db, FakeStaysServer(), {"server_host": "", "api_key": ""}, now=200)["error"] == "sin_servidor"
    assert "API Key" in stays_sync.flush_stays(db, FakeStaysServer(), {**CFG, "api_key": "otra"}, now=200)["error"]
    assert db.stays_count_pending() == 1


def test_envio_en_lotes_de_500(db):
    srv = FakeStaysServer()
    for i in range(3):
        alta_servidor(srv, f"p{i}")
    for i in range(1100):
        db.stay_save({"stay_id": f"s{i:05d}", "external_id": f"p{i % 3}", "camera_id": 1, "zone_id": 0, "zone_name": "x",
                      "entered_at": 1000 + i, "last_seen_at": 1000 + i, "left_at": 1000 + i})
    r = stays_sync.flush_stays(db, srv, CFG, now=3000)
    assert r["sent"] == 1100 and srv.calls == 3 and len(srv.state["stays"]) == 1100


# ================================================================ T-066: política del servidor y galería
def test_politica_con_valores_invalidos_cae_a_los_por_defecto(db):
    assert load_policy(db) == {"max_gap": 300.0, "excluded": set()}
    db.ingest_state_set("emp_policy", {"max_gap_seconds": 120, "excluded_zones": [{"camera_id": 1, "zone_id": 2}, {"camera_id": "x"}, 5]})
    assert load_policy(db) == {"max_gap": 120.0, "excluded": {(1, 2)}}
    db.ingest_state_set("emp_policy", {"max_gap_seconds": -5, "excluded_zones": "mal"})
    assert load_policy(db)["max_gap"] == 300.0


def test_galeria_solo_inscritos_del_modelo_vigente(db):
    v = [0.1] * 128
    db.employee_create("ana", "Ana", "", "", "inscrito", 1, "v", time.time(), "admin", [v], "sface", "2021dec")
    db.employee_create("beto", "Beto", "", "", "revocado", 2, "v", time.time(), "admin", [v], "sface", "2021dec")
    db.employee_create("caro", "Caro", "", "", "inscrito", 3, "v", time.time(), "admin", [v], "arcface", "1")
    assert list(db.recog_gallery("sface", "2021dec")) == ["ana"]


# ================================================================ T-070: canalización con rostros reales
@pytest.fixture(scope="module")
def emb():
    return faceid.FaceEmbedder()


@pytest.fixture(scope="module")
def retratos():
    img = cv2.imread(str(ASSETS / "zidane.jpg"))
    crop = lambda x1, y1, x2, y2: cv2.resize(img[y1:y2, x1:x2], None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    return {"ana": crop(820, 20, 1090, 330), "beto": crop(450, 150, 700, 480)}


def vector_de(emb, retrato):
    return emb.embed(retrato, emb.detect(retrato)[0])


def inscribir(db, emb, retratos, quien):
    for ext in quien:
        vs = [vector_de(emb, retratos[ext]), vector_de(emb, cv2.flip(retratos[ext], 1))]
        db.employee_create(ext, ext.title(), "", "", "inscrito", 1, "v", time.time(), "admin", [v.tolist() for v in vs],
                           faceid.MODEL, faceid.MODEL_VERSION, sent=True)


def correr(rec, cards, kind, fps=5, seconds=12, zones=()):
    seen = {}
    for t, frame, people in fake_scene.scene(cards, kind, fps=fps, seconds=seconds):
        res = rec.process(frame, [p["box_norm"] for p in people], list(zones), 1000.0 + t)
        for p, r in zip(people, res):
            seen.setdefault(p["name"], []).append(r["external_id"])
    return seen


@needs_models
def test_reconoce_al_inscrito_y_no_al_desconocido(db, emb, retratos):
    inscribir(db, emb, retratos, ["ana"])                                       # beto NO está inscrito
    cards = {k: fake_scene.card(v) for k, v in retratos.items()}
    rec = CameraRecognizer(db, 1, emb, clock=lambda: 1000.0)
    seen = correr(rec, cards, "still", seconds=8)
    assert "ana" in seen["ana"] and set(seen["ana"]) <= {None, "ana"}
    assert set(seen["beto"]) == {None}                                         # quien no está inscrito nunca recibe nombre
    (st,) = db.stays_open(1)
    assert st["external_id"] == "ana" and st["zone_id"] == 0
    with db._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM stays WHERE external_id!='ana'").fetchone()[0] == 0
    assert rec.stats["embeds"] > 0 and rec.stats["embeds"] < rec.stats["frames"] * 2   # no reconoce cada cuadro de cada persona


@needs_models
def test_solo_se_reconoce_cuando_hace_falta(db, emb, retratos):
    inscribir(db, emb, retratos, ["ana", "beto"])
    cards = {k: fake_scene.card(v) for k, v in retratos.items()}
    rec = CameraRecognizer(db, 1, emb, clock=lambda: 1000.0)
    correr(rec, {"ana": cards["ana"]}, "still", seconds=20)
    # tras confirmar, solo reverifica cada 10 s: en 20 s (100 cuadros) los vectores son pocos
    assert rec.stats["frames"] == 100 and rec.stats["embeds"] <= 12


@needs_models
def test_cruce_exige_reconfirmar_y_no_intercambia_identidades(db, emb, retratos):
    inscribir(db, emb, retratos, ["ana", "beto"])
    cards = {k: fake_scene.card(v) for k, v in retratos.items()}
    rec = CameraRecognizer(db, 1, emb, clock=lambda: 1000.0)
    seen = correr(rec, cards, "cross", seconds=16)
    for quien, lista in seen.items():
        assert set(lista) <= {None, quien}, f"{quien} fue confundido: {set(lista)}"      # nunca se atribuye el nombre ajeno
    assert "ana" in seen["ana"] and "beto" in seen["beto"]
    with db._conn() as c:
        rows = c.execute("SELECT external_id, camera_id FROM stays").fetchall()
    assert {r["external_id"] for r in rows} == {"ana", "beto"}


@needs_models
def test_revocacion_quita_el_vector_en_el_siguiente_ciclo(db, emb, retratos):
    inscribir(db, emb, retratos, ["ana"])
    cards = {"ana": fake_scene.card(retratos["ana"])}
    now = [1000.0]
    rec = CameraRecognizer(db, 1, emb, clock=lambda: now[0])
    correr(rec, cards, "still", seconds=4)
    assert db.stays_open(1)
    eid = db.employee_by_external("ana")["id"]
    db.employee_faces_delete(eid)
    db.employee_set_state(eid, "revocado", "baja")
    for t, frame, people in fake_scene.scene(cards, "still", fps=1, seconds=1):
        res = rec.process(frame, [p["box_norm"] for p in people], [], 1100.0)    # pasaron >30 s: se relee la galería
    assert res[0]["external_id"] is None and rec.gallery.ids == [] and db.stays_open(1) == []


# ================================================================ API
class FakeAll(FakeStaysServer):
    def __call__(self, method, url, key, body=None, timeout=30):
        if method == "GET" and "/v1/employees" in url:
            from urllib.parse import urlparse, parse_qs
            return fake.employees_list(self.state, parse_qs(urlparse(url).query))
        return super().__call__(method, url, key, body, timeout)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    db = Database(tmp_path / "s.db", SecretBox())
    srv = FakeAll()
    monkeypatch.setattr(webcams, "list_webcams", lambda *a, **k: [{"index": 0, "name": "Cámara FaceTime HD", "device": "Cámara FaceTime HD"}])
    monkeypatch.setattr(webcams, "system", lambda: "macos")
    class GwFalso:                       # nunca hablar con el go2rtc real (127.0.0.1:1984) desde las pruebas
        def __init__(self): self.streams = {}
        def set_stream(self, n, src): self.streams[n] = src
        def delete_stream(self, n): self.streams.pop(n, None)
        def stream_info(self, n): return {}
        def frame_jpeg(self, n): return b"\xff\xd8\xff\xe0fake"
        def start(self): pass
        def stop(self): pass
    app = server.create_app(db, GwFalso(), start_gateway=False, ingest_poster=srv)
    c = TestClient(app, headers={"X-CameraAI": "1"})
    assert c.post("/api/setup", json={"username": "admin", "password": PASSWORD}).status_code == 200
    assert c.put("/api/settings", json={"server_host": "127.0.0.1:9", "server_https": False, "api_key": KEY}).status_code == 200
    return c, db, srv


def test_api_webcams_alta_y_restricciones(ctx):
    c, db, _ = ctx
    r = c.get("/api/webcams").json()
    assert r["webcams"] == [{"name": "Cámara FaceTime HD", "device": "Cámara FaceTime HD", "registered": False}] and r["platform"] == "macos"
    r = c.post("/api/cameras", json={"name": "Mi Mac", "ip": "", "kind": "webcam", "device": "Cámara FaceTime HD"})
    assert r.status_code == 200, r.text
    cam = r.json()
    assert cam["kind"] == "webcam" and cam["device"] == "Cámara FaceTime HD" and cam["ip"] == "webcam" and cam["ai_recog"] == 0
    assert c.get("/api/webcams").json()["webcams"][0]["registered"] is True
    assert c.post("/api/cameras", json={"name": "otra", "ip": "", "kind": "webcam", "device": "Cámara FaceTime HD"}).status_code == 409
    assert c.post("/api/cameras", json={"name": "x", "ip": "", "kind": "webcam", "device": "No existe"}).status_code == 422
    assert c.post("/api/cameras", json={"name": "x", "ip": "", "kind": "webcam"}).status_code == 422
    assert c.put(f"/api/cameras/{cam['id']}", json={"ip": "10.0.0.5"}).status_code == 422
    assert c.put(f"/api/cameras/{cam['id']}", json={"name": "Recepción"}).json()["name"] == "Recepción"
    assert c.get(f"/api/cameras/{cam['id']}/ptz").json() == {"supported": False}
    assert "credenciales" not in json.dumps(cam) and "pass" not in json.dumps(cam)


def test_api_webcam_streams_un_solo_lector(tmp_path, monkeypatch):
    class GW:
        def __init__(self):
            self.streams = {}

        def set_stream(self, n, s):
            self.streams[n] = s

        def delete_stream(self, n):
            self.streams.pop(n, None)

        def stream_info(self, n):
            return {}
    gw = GW()
    db = Database(tmp_path / "g.db", SecretBox())
    monkeypatch.setattr(webcams, "list_webcams", lambda *a, **k: [{"index": 0, "name": "Cam", "device": "Cam"}])
    monkeypatch.setattr(webcams, "system", lambda: "macos")
    c = TestClient(server.create_app(db, gw, start_gateway=False), headers={"X-CameraAI": "1"})
    c.post("/api/setup", json={"username": "admin", "password": PASSWORD})
    cam = c.post("/api/cameras", json={"name": "W", "ip": "", "kind": "webcam", "device": "Cam"}).json()
    main, sub = gw.streams[f"cam{cam['id']}_main"], gw.streams[f"cam{cam['id']}_sub"]
    assert main.startswith("ffmpeg:device?video=0") and "#video=h264" in main and "@" not in main
    assert sub.startswith("rtsp://127.0.0.1:") and sub.endswith(f"cam{cam['id']}_main")      # el secundario reutiliza el principal
    c.delete(f"/api/cameras/{cam['id']}")
    assert gw.streams == {}


def test_api_reconocimiento_opt_in_con_confirmacion(ctx, monkeypatch):
    c, db, srv = ctx
    cam = c.post("/api/cameras", json={"name": "Mi Mac", "ip": "", "kind": "webcam", "device": "Cámara FaceTime HD"}).json()
    base = f"/api/cameras/{cam['id']}/recognition"
    st = c.get(base).json()
    assert st["enabled"] is False and "BORRADOR" in st["notice"]                  # apagado por defecto
    assert c.post(base, json={"enabled": True}).status_code == 422                 # sin confirmar el aviso
    monkeypatch.setattr(faceid, "available", lambda: True)
    assert c.post(base, json={"enabled": True, "acknowledged": True}).status_code == 409        # falta la IA de conteo
    c.post(f"/api/cameras/{cam['id']}/ai", json={"enabled": True})
    assert c.post(base, json={"enabled": True, "acknowledged": True}).status_code == 409        # no hay empleados
    db.employee_create("ana", "Ana", "", "", "inscrito", 1, "v", time.time(), "admin", [[0.1] * 128], faceid.MODEL, faceid.MODEL_VERSION, sent=True)
    r = c.post(base, json={"enabled": True, "acknowledged": True})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["employees"] == 1
    assert c.get("/api/cameras").json()[0]["ai_recog"] == 1
    assert c.post(base, json={"enabled": False}).json()["enabled"] is False
    with db._conn() as cn:
        actions = [x["action"] for x in cn.execute("SELECT action FROM audit")]
    assert "reconocimiento_on" in actions and "reconocimiento_off" in actions


def test_api_presentes_y_umbrales(ctx):
    c, db, srv = ctx
    cam = c.post("/api/cameras", json={"name": "Mi Mac", "ip": "", "kind": "webcam", "device": "Cámara FaceTime HD"}).json()
    db.employee_create("ana", "Ana López", "", "", "inscrito", 1, "v", time.time(), "admin", [[0.1] * 128], "sface", "2021dec", sent=True)
    db.recog_present_set(cam["id"], [{"external_id": "ana", "zone_name": "Caja"}])
    p = c.get("/api/recognition/present").json()
    assert p["present"] == [{"camera_id": cam["id"], "camera_name": "Mi Mac", "external_id": "ana", "name": "Ana López", "zone": "Caja"}]
    with db._conn() as cn:
        cn.execute("UPDATE recog_present SET ts=?", (time.time() - 60,))
    assert c.get("/api/recognition/present").json()["present"] == []                 # datos viejos no se muestran
    assert c.get("/api/recognition/config").json()["config"]["min_obs"] == 3
    assert c.put("/api/recognition/config", json={"min_obs": 5, "similarity": 0.4}).json()["config"]["min_obs"] == 5
    assert c.put("/api/recognition/config", json={"similarity": 5}).status_code == 422
    assert load_policy(db)["max_gap"] == 300.0


def test_sincronizacion_guarda_la_politica_del_servidor(ctx):
    c, db, srv = ctx
    srv.state["max_gap"], srv.state["excluded_zones"] = 120, [{"camera_id": 1, "zone_id": 2}]
    r = c.post("/api/employees/sync")
    assert r.status_code == 200, r.text
    assert load_policy(db) == {"max_gap": 120.0, "excluded": {(1, 2)}}
    cfg = c.get("/api/recognition/config").json()
    assert cfg["max_gap_seconds"] == 120 and cfg["excluded_zones"] == 1


def test_flush_por_api_envia_estancias(ctx):
    c, db, srv = ctx
    alta_servidor(srv)
    t0 = int(time.time()) - 60
    StayManager(db, 1).update(t0, [("ana", [(2, "Caja")])])
    r = c.post("/api/recognition/flush").json()
    assert r["sent"] == 1 and f"cam1-z2-ana-{t0}" in srv.state["stays"]


# ================================================================ T-074: calibración
def test_calibracion_con_vectores_sinteticos():
    sys.path.insert(0, str(PROJECT_ROOT / "tools"))
    import calibrate_faces as cal
    centers = {n: vec(i) for i, n in enumerate(["ana", "beto", "caro"], start=10)}
    people = {n: [noisy(c, 0.06, 100 * i + k) for k in range(8)] for i, (n, c) in enumerate(centers.items())}
    unknown = [vec(500 + i) for i in range(20)]
    rows = cal.sweep(people, unknown, enroll=3)
    best = cal.propose(rows, 0.0)
    assert best and best["hit_rate"] == 1.0 and best["false_rate"] == 0.0 and 0.2 <= best["similarity"] <= 0.7
    r = cal.evaluate(people, unknown, 3, similarity=-1.0, margin=0.0)             # umbral nulo: a todos los desconocidos les pone nombre
    assert r["unknown_named"] == 20 and r["tests"] == 15
    assert cal.propose([{"false_rate": 0.5, "tests": 3, "hit_rate": 1, "similarity": .3, "margin": 0}], 0.0) is None


def test_api_zona_con_rostro_se_guarda_y_enciende_el_reconocimiento(ctx, monkeypatch):
    c, db, srv = ctx
    cam = c.post("/api/cameras", json={"name": "Mi Mac", "ip": "", "kind": "webcam", "device": "Cámara FaceTime HD"}).json()
    url = f"/api/cameras/{cam['id']}/zones"
    z = {"name": "Caja", "kind": "count", "points": [[0.1, 0.1], [0.6, 0.1], [0.6, 0.6]], "recog": True}
    monkeypatch.setattr(faceid, "available", lambda: False)
    assert c.put(url, json={"zones": [z], "recog_ack": True}).status_code == 409           # faltan modelos
    monkeypatch.setattr(faceid, "available", lambda: True)
    assert c.put(url, json={"zones": [z]}).status_code == 422                               # sin confirmar el aviso
    assert c.put(url, json={"zones": [z], "recog_ack": True}).status_code == 409           # falta la IA de conteo
    c.post(f"/api/cameras/{cam['id']}/ai", json={"enabled": True})
    assert c.put(url, json={"zones": [z], "recog_ack": True}).status_code == 409           # no hay empleados
    db.employee_create("ana", "Ana", "", "", "inscrito", 1, "v", time.time(), "admin", [[0.1] * 128], faceid.MODEL, faceid.MODEL_VERSION, sent=True)
    assert c.get("/api/cameras").json()[0]["ai_recog"] == 0
    r = c.put(url, json={"zones": [z], "recog_ack": True})
    assert r.status_code == 200 and r.json()[0]["recog"] is True
    assert c.get(url).json()[0]["recog"] is True
    assert c.get("/api/cameras").json()[0]["ai_recog"] == 1                                 # la zona activó el reconocimiento
    ign = {**z, "kind": "ignore"}                                                           # «no contar» nunca reconoce
    assert c.put(url, json={"zones": [ign]}).json()[0]["recog"] is False

def test_api_modelo_de_deteccion_por_camara(ctx):
    c, db, _ = ctx
    cam = c.post("/api/cameras", json={"name": "Mi Mac", "ip": "", "kind": "webcam", "device": "Cámara FaceTime HD"}).json()
    url = f"/api/cameras/{cam['id']}/ai"
    st = c.get(url).json()
    assert st["model"] == "nano" and "nano" in st["models_available"]                  # por defecto el ligero
    assert c.post(url, json={"model": "grande"}).status_code == 422                      # solo nano o s
    r = c.post(url, json={"model": "s"})
    assert r.status_code == 200 and r.json()["model"] == "s"
    assert c.get(url).json()["model"] == "s" and c.get("/api/cameras").json()[0]["ai_model"] == "s"


def test_identificacion_acepta_cuadro_bajo_demanda(tmp_path):
    """El cuadro de alta resolución se pide solo cuando hay que identificar; si no hay cuadro, no se rompe ni se cuenta."""
    from cameraai.ai.recognition import CameraRecognizer

    class Emb:
        def detect(self, f):
            raise AssertionError("no debe detectar sin cuadro")
    db = Database(tmp_path / "x.db", SecretBox())
    db.employee_create("ana", "Ana", "", "", "inscrito", 1, "v", time.time(), "admin", [[0.1] * 128], faceid.MODEL, faceid.MODEL_VERSION, sent=True)
    rec = CameraRecognizer(db, 1, Emb())
    pedidos = []
    res = rec.process(lambda: pedidos.append(1), [[0.1, 0.1, 0.4, 0.9]], [], 1000.0)
    assert len(pedidos) == 1 and res[0]["external_id"] is None


def test_persona_cortada_por_el_borde_inferior_cuenta_en_su_zona():
    from cameraai.ai import zones as zl
    zona = {"id": 1, "kind": "count", "points": [[0.6, 0.4], [0.6, 0.99], [0.9, 0.99], [0.9, 0.4]]}
    sentado = [0.67, 0.57, 0.82, 1.0]                      # la caja llega al borde: los pies no se ven
    assert zl.apply_zones([sentado], [zona])[0] == [0]
    de_pie = [0.67, 0.30, 0.82, 0.995]                     # una persona entera con los pies en 0,995 sigue el mismo criterio
    assert zl.anchor([0.1, 0.1, 0.3, 0.8]) == (0.2, 0.8)   # si no toca el borde, el punto sigue siendo los pies
