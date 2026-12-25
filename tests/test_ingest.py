"""Emisor de eventos al servidor (contrato schema_version 1): construcción, cursores, reintentos y API."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from cameraai import ingest, server
from cameraai.db import Database
from cameraai.ingest import IngestNetworkError, Sender
from cameraai.secrets_store import SecretBox

KEY = "ak_prueba_local_1234567890"
NOW = int(time.time())
BASE = NOW - 3 * 3600            # inicio de los datos de prueba (entero: los saltos de 60 s son exactos)


# ---------------------------------------------------------------- servidor simulado con las reglas del contrato
COMMON = {"event_id", "type", "camera_id", "ts"}
ALLOWED = {"count": COMMON | {"camera_name", "count"},
           "zone_history": COMMON | {"camera_name", "zone_id", "zone_name", "interval", "age_scheme", "data"},
           "heat_bucket": COMMON | {"cells"}, "keyword": COMMON | {"word", "cat", "conf"}}
DATA_KEYS = {"samples", "window", "avg", "min", "max", "gender", "age", "cross"}
AGES = {"0-20", "21-40", "41-60", "61-80", "81-100", "sin_rostro"}


def contract_error(ev):
    t = ev.get("type")
    if t not in ALLOWED:
        return "type: opción inválida"
    extra = set(ev) - ALLOWED[t]
    if extra:
        return f"campos no permitidos: {sorted(extra)}"
    if not isinstance(ev.get("event_id"), str) or not 1 <= len(ev["event_id"]) <= 200:
        return "event_id"
    if not isinstance(ev.get("camera_id"), int) or ev["camera_id"] < 0 or not ev.get("ts", 0) > 0:
        return "camera_id/ts"
    if t == "count" and not (isinstance(ev.get("count"), int) and ev["count"] >= 0):
        return "count"
    if t == "zone_history":
        d = ev.get("data", {})
        if set(d) - DATA_KEYS or not {"samples", "avg", "min", "max"} <= set(d):
            return "data"
        if not 1 <= ev["interval"] <= 86400 or not ev["zone_name"] or len(ev["zone_name"]) > 120:
            return "interval/zone_name"
        if ("age" in d or "cross" in d) and ev.get("age_scheme") != "20y-v1":
            return "age_scheme"
        if any(k not in AGES for k in d.get("age", {})):
            return "age: etiqueta inválida"
    if t == "heat_bucket":
        if not ev["cells"] or any(not k.isdigit() or int(k) > 575 or v <= 0 for k, v in ev["cells"].items()):
            return "cells"
    if t == "keyword" and (ev["cat"] not in ("mal_sonante", "personalizada") or not 0 <= ev["conf"] <= 1):
        return "keyword"
    return None


class FakeServer:
    def __init__(self, key=KEY):
        self.key, self.stored, self.requests = key, {}, []
        self.fail_next = []             # lista de (código, cuerpo) o excepciones a devolver antes de responder normal
        self.internal_error_ids = set()  # event_id que responden «error interno al guardar» una vez

    def __call__(self, method, url, key="", body=None, timeout=30):
        self.requests.append((method, url, key, body))
        if method == "GET":
            return 200, {"status": "ok"}
        if self.fail_next:
            f = self.fail_next.pop(0)
            if isinstance(f, Exception):
                raise f
            return f
        if key != self.key:
            return 401, {"error": "token inválido"}
        env = json.loads(body)
        if set(env) - {"schema_version", "agent_version", "sent_at", "events", "site_id", "agent_id"} or env.get("schema_version") != 1:
            return 400, {"error": "sobre inválido"}
        if not 1 <= len(env["events"]) <= 500:
            return 400, {"error": "events"}
        res = []
        for ev in env["events"]:
            err = contract_error(ev)
            if err:
                res.append({"event_id": ev.get("event_id"), "status": "rejected", "reason": err})
            elif ev["event_id"] in self.internal_error_ids:
                self.internal_error_ids.discard(ev["event_id"])
                res.append({"event_id": ev["event_id"], "status": "rejected", "reason": "error interno al guardar"})
            elif ev["event_id"] in self.stored:
                res.append({"event_id": ev["event_id"], "status": "duplicate"})
            else:
                self.stored[ev["event_id"]] = ev
                res.append({"event_id": ev["event_id"], "status": "accepted"})
        return 200, {"results": res}

    def of_type(self, t):
        return [e for e in self.stored.values() if e["type"] == t]


# ---------------------------------------------------------------- datos de prueba
@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "i.db", SecretBox())
    cid = db.add_camera(name="Salón", ip="192.168.1.5", brand="generica", created_at=time.time())
    db.settings_set({"server_host": "eventos.ejemplo.com", "backup_minutes": 60})
    db.api_key_set(KEY)
    srv = FakeServer()
    sender = Sender(db, poster=srv, sleep=lambda _: None)
    return db, cid, srv, sender


def seed(db, cid, zones=True, heat=True, counts=True, kw=False):
    with db._conn() as c:
        if counts:                                              # 20 min cada 10 s
            for i in range(120):
                c.execute("INSERT INTO ai_history VALUES(?,?,?)", (cid, BASE + i * 10, i % 4))
        if heat:                                                # 2 cubetas cerradas + 1 abierta + 1 vacía
            c.execute("INSERT INTO ai_heat VALUES(?,?,?)", (cid, BASE, json.dumps({"0": 10, "33": 5.5, "575": 1.5, "576": 9, "7": 0})))
            c.execute("INSERT INTO ai_heat VALUES(?,?,?)", (cid, BASE + 600, json.dumps({"1": 2})))
            c.execute("INSERT INTO ai_heat VALUES(?,?,?)", (cid, BASE + 1200, json.dumps({"7": 0})))   # vacía: no se envía
            c.execute("INSERT INTO ai_heat VALUES(?,?,?)", (cid, NOW // 600 * 600, json.dumps({"3": 4})))   # abierta
    if zones:
        db.zone_history_add(cid, 7, "Barra", 60, {"samples": 6, "window": 60.2, "avg": 2.33, "min": 1, "max": 4,
                                                  "gender": {"F": 1.0, "M": 0.8, "?": 0.0, "sin_rostro": 0.5},
                                                  "age": {"21-40": 1.0, "41-60": 0.5, "sin_rostro": 0.33},
                                                  "cross": {"F|21-40": 0.67}}, ts=BASE + 100)
        db.zone_history_add(cid, 8, "Caja", 60, {"samples": 6, "window": 60.0, "avg": 1.0, "min": 0, "max": 2}, ts=BASE + 160)
    if kw:
        db.kw_event_add(cid, "ayuda", "personalizada", 0.9, ts=NOW - 100)
        db.kw_event_add(cid, "mierda", "mal_sonante", 0.8, ts=NOW - 50)


# ---------------------------------------------------------------- construcción de eventos
def test_conteos_se_muestrean_cada_60_s_con_ids_estables_y_nombre(env):
    db, cid, srv, sender = env
    seed(db, cid, zones=False, heat=False)
    items = ingest.build_batch(db, {}, False, now=NOW)
    ev = [i["event"] for i in items]
    assert len(ev) == 20 and all(e["type"] == "count" for e in ev)
    assert ev[0] == {"event_id": f"c-{cid}-{BASE}", "type": "count", "camera_id": cid, "camera_name": "Salón", "ts": BASE, "count": 0}
    assert all(b["ts"] - a["ts"] == 60 for a, b in zip(ev, ev[1:]))
    assert all(contract_error(e) is None for e in ev)
    # mismo id al reconstruir (idempotencia ante reintentos)
    assert [i["event"]["event_id"] for i in ingest.build_batch(db, {}, False, now=NOW)] == [e["event_id"] for e in ev]


def test_historial_por_zona_omite_lo_no_medido_y_marca_el_esquema_de_edad(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    barra, caja = [i["event"] for i in ingest.build_batch(db, {}, False, now=NOW)]
    assert barra["age_scheme"] == "20y-v1" and set(barra["data"]) == {"samples", "window", "avg", "min", "max", "gender", "age", "cross"}
    assert barra["event_id"] == f"zh-{cid}-7-{BASE + 100}" and barra["zone_name"] == "Barra" and barra["interval"] == 60
    assert "age_scheme" not in caja and not ({"gender", "age", "cross"} & set(caja["data"]))     # ausente no es cero
    assert contract_error(barra) is None and contract_error(caja) is None


def test_mapa_de_calor_solo_cubetas_cerradas_y_celdas_validas(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, zones=False)
    ev = [i["event"] for i in ingest.build_batch(db, {}, False, now=NOW)]
    assert [(e["ts"], e["cells"]) for e in ev] == [(BASE, {"0": 10.0, "33": 5.5, "575": 1.5}), (BASE + 600, {"1": 2.0})]
    assert all(contract_error(e) is None for e in ev)       # sin cubeta abierta, sin celda 576 ni valores 0 ni cubeta vacía


def test_palabras_solo_con_autorizacion_y_solo_desde_que_se_autorizo(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, zones=False, heat=False, kw=True)
    assert ingest.build_batch(db, {}, False, now=NOW) == []                                   # apagado: nada
    todos = ingest.build_batch(db, {"kw": [0, 0]}, True, now=NOW)
    assert [i["event"]["word"] for i in todos] == ["ayuda", "mierda"]
    assert all(contract_error(i["event"]) is None and "camera_name" not in i["event"] for i in todos)
    desde = ingest.build_batch(db, {"kw": [NOW - 75, 0]}, True, now=NOW)
    assert [i["event"]["word"] for i in desde] == ["mierda"]


def test_activar_palabras_fija_el_cursor_y_apagarlas_lo_descarta(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, zones=False, heat=False, kw=True)
    db.settings_set({"send_keywords": True})
    sender.keywords_changed(True)
    sender.run_once()
    assert srv.of_type("keyword") == []                       # lo anterior a la autorización no se envía
    db.kw_event_add(cid, "robo", "mal_sonante", 0.7, ts=time.time() + 5)
    sender.run_once()
    assert [e["word"] for e in srv.of_type("keyword")] == ["robo"]
    sender.keywords_changed(False)
    assert "kw" not in db.ingest_state_get("cursors")


# ---------------------------------------------------------------- ciclo de envío
def test_envia_todo_una_vez_y_luego_solo_lo_nuevo(env):
    db, cid, srv, sender = env
    seed(db, cid)
    st = sender.run_once()
    assert st["state"] == "ok" and st["last_error"] == "" and st["sent"] == 20 + 2 + 2 and st["pending"] == 0
    assert len(srv.of_type("count")) == 20 and len(srv.of_type("zone_history")) == 2 and len(srv.of_type("heat_bucket")) == 2
    assert all(m == "POST" and k == KEY for m, _, k, _ in srv.requests)
    n = len(srv.requests)
    sender.run_once()
    assert len(srv.requests) == n                              # nada pendiente: no hay solicitudes
    db.zone_history_add(cid, 7, "Barra", 60, {"samples": 1, "avg": 1.0, "min": 1, "max": 1}, ts=BASE + 400)
    sender.run_once()
    assert len(srv.of_type("zone_history")) == 3 and len(srv.requests) == n + 1


def test_el_sobre_cumple_el_contrato_y_no_lleva_campos_extra(env):
    db, cid, srv, sender = env
    seed(db, cid)
    sender.run_once()
    method, url, key, body = srv.requests[0]
    env_ = json.loads(body)
    assert url == "https://eventos.ejemplo.com/v1/ingest" and set(env_) == {"schema_version", "agent_version", "sent_at", "events"}
    assert env_["schema_version"] == 1 and len(env_["events"]) <= 500
    db.settings_set({"server_https": False, "server_host": "192.168.1.50:8443"})
    db.zone_history_add(cid, 7, "Barra", 60, {"samples": 1, "avg": 1.0, "min": 1, "max": 1}, ts=BASE + 500)
    sender.run_once()
    assert srv.requests[-1][1] == "http://192.168.1.50:8443/v1/ingest"


def test_duplicados_se_cuentan_y_no_bloquean(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    sender.run_once()
    db.ingest_state_set("cursors", {})                         # como si se perdiera el cursor: se reenvía todo
    st = sender.run_once()
    assert st["duplicates"] == 2 and st["state"] == "ok" and st["pending"] == 0


def test_rechazo_de_validacion_se_registra_y_no_bloquea(env, monkeypatch):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    real = ingest.zone_event
    monkeypatch.setattr(ingest, "zone_event", lambda row, n: {**real(row, n), "extra": 1} if row["zone_id"] == 8 else real(row, n))
    st = sender.run_once()
    assert st["state"] == "ok" and st["rejected"] == 1 and st["sent"] == 1
    assert st["last_rejected"][0]["type"] == "zone_history" and "extra" in st["last_rejected"][0]["reason"]
    assert st["pending"] == 0                                  # se saltó: reintentar no lo arregla


def test_error_interno_del_servidor_se_reintenta_sin_perder_datos(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    srv.internal_error_ids.add(f"zh-{cid}-7-{BASE + 100}")
    st = sender.run_once()
    assert st["state"] == "error" and "reintentar" in st["last_error"]
    assert st["pending"] >= 1 and len(srv.of_type("zone_history")) == 1      # el otro sí entró
    sender.next_at = 0
    st = sender.run_once()
    assert st["state"] == "ok" and st["pending"] == 0 and len(srv.of_type("zone_history")) == 2


@pytest.mark.parametrize("resp,texto", [((401, {"error": "x"}), "API Key"), ((429, {"error": "x"}), "429"),
                                        ((500, {"error": "x"}), "inesperada"), ((400, {"error": "sobre"}), "inesperada"),
                                        (IngestNetworkError("sin ruta"), "Sin conexión")])
def test_si_falla_el_envio_espera_a_la_siguiente_actualizacion_sin_perder_datos(env, resp, texto):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    clock = [1000.0]
    sender.clock = lambda: clock[0]
    srv.fail_next = [resp, resp]
    for _ in range(2):
        n = len(srv.requests)
        st = sender.run_once()
        assert st["state"] == "error" and texto in st["last_error"] and st["pending"] == 2
        assert sender.next_at - clock[0] == 3600                  # no insiste: espera el intervalo configurado (60 min)
        clock[0] = sender.next_at
    assert db.ingest_state_get("cursors", {}) == {}               # nada se marcó como enviado
    st = sender.run_once()                                        # vuelve la conexión: se envía todo lo acumulado
    assert st["state"] == "ok" and st["pending"] == 0 and len(srv.of_type("zone_history")) == 2


def test_sin_internet_el_hilo_no_reintenta_antes_de_la_siguiente_actualizacion(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    clock = [5000.0]
    sender.clock = lambda: clock[0]
    sender.next_at = clock[0]
    srv.fail_next = [IngestNetworkError("sin ruta")]
    sender.run_once()
    n = len(srv.requests)
    for t in (60, 600, 3000):                                     # aunque pase el tiempo, sin llegar al intervalo
        clock[0] = 5000 + t
        assert clock[0] < sender.next_at
    assert len(srv.requests) == n
    db.settings_set({"backup_minutes": 5})
    sender.reschedule(5)
    assert sender.next_at - clock[0] > 0


def test_la_acumulacion_se_envia_completa_aunque_pasen_varios_ciclos_sin_internet(env):
    db, cid, srv, sender = env
    clock = [NOW * 1.0]
    sender.clock = lambda: clock[0]
    srv.fail_next = [IngestNetworkError("sin ruta")] * 3
    for i in range(3):                                            # tres ciclos sin internet; entran datos nuevos
        db.zone_history_add(cid, 7, "Barra", 60, {"samples": 1, "avg": 1.0, "min": 1, "max": 1}, ts=BASE + i * 100)
        assert sender.run_once()["state"] == "error"
        clock[0] += 3600
    assert srv.of_type("zone_history") == []
    st = sender.run_once()
    assert st["state"] == "ok" and len(srv.of_type("zone_history")) == 3 and st["pending"] == 0


def test_borrado_tras_enviar_solo_si_esta_activado_y_solo_lo_confirmado(env):
    db, cid, srv, sender = env
    seed(db, cid)
    def filas():
        with db._conn() as c:
            return tuple(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("ai_history", "zone_history", "ai_heat"))
    assert filas() == (120, 2, 4)
    sender.run_once()                                            # apagado por defecto: se conserva todo
    assert filas() == (120, 2, 4)
    db.ingest_state_set("cursors", {})
    db.settings_set({"delete_after_send": True})
    sender.run_once()                                            # confirmado (duplicados cuentan): se borra lo enviado
    cuentas, zonas, calor = filas()
    assert zonas == 0 and cuentas <= 6 and calor == 2            # quedan la cubeta abierta (aún no enviada) y la vacía (sin nada que enviar)
    with db._conn() as c:
        assert {r[0] for r in c.execute("SELECT bucket FROM ai_heat")} == {NOW // 600 * 600, BASE + 1200}
    db.zone_history_add(cid, 7, "Barra", 60, {"samples": 1, "avg": 1.0, "min": 1, "max": 1}, ts=BASE + 9000)
    assert filas()[1] == 1                                       # lo nuevo (pendiente) no se toca
    sender.run_once()
    assert filas()[1] == 0 and len(srv.of_type("zone_history")) == 3


def test_con_fallo_no_se_borra_nada_aunque_este_activado(env):
    db, cid, srv, sender = env
    seed(db, cid)
    db.settings_set({"delete_after_send": True})
    srv.fail_next = [IngestNetworkError("sin ruta")]
    assert sender.run_once()["state"] == "error"
    with db._conn() as c:
        assert c.execute("SELECT COUNT(*) FROM ai_history").fetchone()[0] == 120 and c.execute("SELECT COUNT(*) FROM zone_history").fetchone()[0] == 2


def _sembrar_viejos(db, cid, ahora):
    from cameraai.settings import RETENTION_SECONDS, UNSENT_SECONDS
    a17h, a3d, a8d = ahora - RETENTION_SECONDS - 3600, ahora - 3 * 86400, ahora - UNSENT_SECONDS - 3600
    datos = {"samples": 1, "avg": 1.0, "min": 1, "max": 1}
    with db._conn() as c:
        for ts in (a17h, a3d, a8d):
            c.execute("INSERT INTO ai_history VALUES(?,?,?)", (cid, ts, 2))
            c.execute("INSERT INTO ai_heat VALUES(?,?,?)", (cid, int(ts // 600 * 600), json.dumps({"1": 1})))
    for ts in (a17h, a3d, a8d):
        db.zone_history_add(cid, 7, "Barra", 60, datos, ts=ts)
        db.kw_event_add(cid, "x", "personalizada", 0.9, ts=ts)
    return a17h, a3d, a8d


def _disparar_purga(db, cid, ahora):
    db.ai_write(cid, 1, [], 5.0, "m", history=True)
    db.zone_history_add(cid, 7, "Barra", 60, {"samples": 1, "avg": 1.0, "min": 1, "max": 1}, ts=ahora)
    db.kw_event_add(cid, "y", "personalizada", 0.9, ts=ahora)
    db.heat_add(cid, {"1": 1.0}) if hasattr(db, "heat_add") else None


def _restantes(db, cid, edades):
    with db._conn() as c:
        return {nombre: sorted(
            1 if any(abs(r[0] - e) < 700 for e in [edades[0]]) else 2 if any(abs(r[0] - e) < 700 for e in [edades[1]]) else 3
            for r in c.execute(sql).fetchall() if r[0] < time.time() - 3600)
            for nombre, sql in (("count", "SELECT ts FROM ai_history"), ("zona", "SELECT ts FROM zone_history"),
                                ("calor", "SELECT bucket FROM ai_heat"), ("palabras", "SELECT ts FROM kw_events"))}


def test_sin_conexion_lo_no_enviado_se_acumula_hasta_7_dias_y_lo_enviado_se_purga_a_las_16_h(env):
    """17 h (1), 3 d (2) y 8 d (3) de antigüedad. Con envío configurado y nada enviado: se conserva hasta 7 d."""
    db, cid, srv, sender = env
    db.settings_set({"send_keywords": True})
    sender.keywords_changed(True)
    ahora = time.time()
    edades = _sembrar_viejos(db, cid, ahora)
    db.ingest_state_set("cursors", {"kw": [ahora - 30 * 86400, 0]})               # palabras: autorizadas desde hace mucho
    _disparar_purga(db, cid, ahora)
    r = _restantes(db, cid, edades)
    assert r["count"] == r["zona"] == r["palabras"] == [1, 2]                      # 17 h y 3 d siguen; 8 d se purgó
    assert r["calor"] == [1, 2]
    # ya enviado (cursor al presente): vuelve a la retención normal de 16 h
    db.ingest_state_set("cursors", {"count": {str(cid): ahora}, "zh": [ahora, 10**9], "heat": {str(cid): ahora}, "kw": [ahora, 10**9]})
    _disparar_purga(db, cid, ahora)
    assert _restantes(db, cid, edades) == {"count": [], "zona": [], "calor": [], "palabras": []}


def test_sin_envio_configurado_o_sin_autorizar_palabras_se_purga_a_las_16_h(env):
    db, cid, srv, sender = env
    ahora = time.time()
    edades = _sembrar_viejos(db, cid, ahora)
    db.api_key_clear()                                                             # sin envío configurado
    _disparar_purga(db, cid, ahora)
    assert _restantes(db, cid, edades) == {"count": [], "zona": [], "calor": [], "palabras": []}
    db.api_key_set(KEY)                                                            # con envío pero palabras sin autorizar
    edades = _sembrar_viejos(db, cid, ahora)
    _disparar_purga(db, cid, ahora)
    r = _restantes(db, cid, edades)
    assert r["palabras"] == [] and r["count"] == [1, 2]


def test_las_consultas_y_la_frecuencia_nunca_pasan_de_16_horas(api):
    c, db, srv, sender = api
    assert c.put("/api/settings", json={"backup_minutes": 960}).status_code == 200
    assert c.put("/api/settings", json={"backup_minutes": 961}).status_code == 422
    db.settings_set({"backup_minutes": 1440})                      # valor guardado por una versión anterior
    assert c.get("/api/settings").json()["backup_minutes"] == 960
    cid = db.add_camera(name="Salón", ip="192.168.1.5", brand="generica", created_at=time.time())
    assert c.get(f"/api/cameras/{cid}/heatmap?minutes=20000").json()["minutes"] == 960
    assert c.get(f"/api/cameras/{cid}/keywords?minutes=20000").json()["minutes"] == 960


def test_la_api_key_nunca_aparece_en_el_estado_ni_en_errores(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    srv.fail_next = [IngestNetworkError("falló"), (401, {"error": "token inválido"})]
    sender.run_once()
    sender.run_once()
    assert KEY not in json.dumps(sender.status()) and KEY not in json.dumps(db.ingest_state_get("status"))
    with db._conn() as c:
        raw = json.dumps([tuple(r) for r in c.execute("SELECT key,value FROM settings")])
    assert KEY not in raw                                      # cifrada en la base


def test_mas_de_500_eventos_van_en_varias_solicitudes_de_hasta_500(env):
    db, cid, srv, sender = env
    with db._conn() as c:
        for i in range(3000):                                  # 3000 ventanas de zona
            c.execute("INSERT INTO zone_history(camera_id,zone_id,zone_name,ts,interval,data) VALUES(?,?,?,?,?,?)",
                      (cid, 1, "Z", BASE + i, 10, json.dumps({"samples": 1, "avg": 1.0, "min": 1, "max": 1})))
    st = sender.run_once()
    sizes = [len(json.loads(b)["events"]) for _, _, _, b in srv.requests]
    assert st["state"] == "ok" and len(srv.of_type("zone_history")) == 3000 and max(sizes) <= 500 and len(sizes) >= 6


def test_413_reduce_el_tamano_del_lote(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    srv.fail_next = [(413, {"error": "grande"})]
    st = sender.run_once()
    assert st["state"] == "ok" and len(srv.of_type("zone_history")) == 2


def test_sin_configuracion_no_envia_nada(env):
    db, cid, srv, sender = env
    seed(db, cid)
    db.api_key_clear()
    st = sender.run_once()
    assert st["state"] == "inactivo" and st["configured"] is False and srv.requests == []
    db.api_key_set(KEY)
    db.settings_set({"server_host": ""})
    assert sender.run_once()["state"] == "inactivo" and srv.requests == []


def test_cambiar_servidor_o_clave_reenvia_lo_retenido(env):
    db, cid, srv, sender = env
    seed(db, cid, counts=False, heat=False)
    sender.run_once()
    sender.reset_cursors()
    otro = FakeServer()
    sender.post = otro
    sender.run_once()
    assert len(otro.of_type("zone_history")) == 2


def test_prueba_de_conexion(env):
    db, cid, srv, sender = env
    r = sender.test()
    assert r["ok"] and [s["name"] for s in r["steps"]] == ["Servidor alcanzable", "API Key"]
    assert json.loads(srv.requests[-1][3])["events"] == []            # no envía datos del local
    db.api_key_set("otra_clave_incorrecta_123")
    r = sender.test()
    assert not r["ok"] and "rechazó la API Key" in r["message"]
    srv.fail_next = []
    sender.post = lambda *a, **k: (_ for _ in ()).throw(IngestNetworkError("sin ruta"))
    r = sender.test()
    assert not r["ok"] and "No se pudo conectar" in r["message"]
    assert sender.test({"server_host": ""})["ok"] is False


# ---------------------------------------------------------------- cliente HTTP real
class _H(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a): pass

    def _send(self, code, obj, headers=None):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(200, {"status": "ok"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        _H.seen.append((self.path, self.headers.get("Authorization"), self.headers.get("Content-Type"), body))
        if self.path == "/redir":
            return self._send(302, {}, {"Location": "http://127.0.0.1:1/robado"})
        if self.path == "/texto":
            raw = b"no es json"
            self.send_response(502)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            return self.wfile.write(raw)
        self._send(200, {"results": []})


@pytest.fixture
def http_server():
    srv = HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _H.seen.clear()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_cliente_http_envia_bearer_json_y_no_sigue_redirecciones(http_server):
    code, data = ingest.http_request("POST", http_server + "/v1/ingest", KEY, b'{"a":1}')
    assert code == 200 and data == {"results": []}
    path, auth, ctype, body = _H.seen[-1]
    assert auth == f"Bearer {KEY}" and ctype == "application/json" and body == b'{"a":1}'
    code, _ = ingest.http_request("POST", http_server + "/redir", KEY, b"{}")
    assert code == 302 and len(_H.seen) == 2                         # no fue a 127.0.0.1:1 con el token
    code, txt = ingest.http_request("POST", http_server + "/texto", KEY, b"{}")
    assert code == 502 and txt == "no es json"
    assert ingest.http_request("GET", http_server + "/healthz")[0] == 200
    with pytest.raises(IngestNetworkError):
        ingest.http_request("GET", "http://127.0.0.1:1/healthz", timeout=2)


# ---------------------------------------------------------------- API
@pytest.fixture
def api(tmp_path):
    from test_server_ai import StubGateway, PASSWORD
    db = Database(tmp_path / "a.db", SecretBox())
    srv = FakeServer()
    app = server.create_app(db, StubGateway(), start_gateway=False, ingest_poster=srv)
    c = TestClient(app, headers={"X-CameraAI": "1"})
    assert c.post("/api/setup", json={"username": "admin", "password": PASSWORD}).status_code == 200
    return c, db, srv, app.state.sender


def test_api_guarda_la_api_key_cifrada_sin_devolverla_ni_auditarla(api):
    c, db, srv, sender = api
    r = c.put("/api/settings", json={"server_host": "192.168.1.50:8443", "server_https": False, "api_key": KEY, "backup_minutes": 30})
    assert r.status_code == 200
    j = r.json()
    assert j["api_key_set"] is True and j["server_https"] is False and KEY not in json.dumps(j) and "api_key" not in j
    assert KEY not in json.dumps(c.get("/api/settings").json()) and KEY not in json.dumps(c.get("/api/ingest/status").json())
    assert db.api_key_get() == KEY
    with db._conn() as con:
        raw = con.execute("SELECT value FROM settings WHERE key='api_key_enc'").fetchone()["value"]
        audit = " ".join(str(r["detail"]) for r in con.execute("SELECT detail FROM audit"))
    assert KEY not in raw and KEY not in audit and "api_key=configurada" in audit
    # actualizar otra cosa sin enviar la clave la conserva
    c.put("/api/settings", json={"site_name": "Local"})
    assert db.api_key_get() == KEY
    r = c.put("/api/settings", json={"clear_api_key": True})
    assert r.json()["api_key_set"] is False and db.api_key_get() == ""


@pytest.mark.parametrize("key", ["corta", "con espacios dentro 123", "clave\nsaltos-de-linea", "ñandú-con-acentos-12345", "x" * 301])
def test_api_rechaza_api_key_invalida(api, key):
    c, db, srv, sender = api
    assert c.put("/api/settings", json={"api_key": key}).status_code == 422
    assert db.api_key_get() == ""


def test_api_no_permite_clave_nueva_y_quitar_a_la_vez(api):
    c, db, srv, sender = api
    assert c.put("/api/settings", json={"api_key": KEY, "clear_api_key": True}).status_code == 422


def test_api_probar_y_enviar_ahora_requieren_configuracion_y_sesion(api):
    c, db, srv, sender = api
    assert c.post("/api/ingest/send-now").status_code == 409
    assert c.post("/api/ingest/test").json()["ok"] is False
    c.put("/api/settings", json={"server_host": "eventos.ejemplo.com", "api_key": KEY})
    assert c.post("/api/ingest/test").json()["ok"] is True
    assert c.post("/api/ingest/send-now").json() == {"queued": True}
    st = c.get("/api/ingest/status").json()
    assert st["configured"] is True and st["state"] in ("inactivo", "ok", "error", "enviando") and st["pending"] == 0
    anon = TestClient(server.create_app(db, api[0].app.state.gateway, start_gateway=False), headers={"X-CameraAI": "1"})
    assert anon.get("/api/ingest/status").status_code == 401
    assert anon.post("/api/ingest/test").status_code == 401 and anon.post("/api/ingest/send-now").status_code == 401


def test_api_cambiar_clave_o_servidor_reinicia_cursores_y_agenda_envio(api):
    c, db, srv, sender = api
    cid = db.add_camera(name="Salón", ip="192.168.1.5", brand="generica", created_at=time.time())
    seed(db, cid, counts=False, heat=False)
    c.put("/api/settings", json={"server_host": "eventos.ejemplo.com", "api_key": KEY})
    assert sender.run_once()["state"] == "ok" and len(srv.of_type("zone_history")) == 2
    assert db.ingest_state_get("cursors")["zh"]
    c.put("/api/settings", json={"api_key": "otra_clave_distinta_98765"})
    assert "zh" not in db.ingest_state_get("cursors")                       # se reenviará al nuevo negocio
    assert sender.next_at <= time.time() + 10


def test_api_interruptor_de_palabras_requiere_sesion_admin_y_actualiza_cursor(api):
    c, db, srv, sender = api
    r = c.put("/api/settings", json={"send_keywords": True})
    assert r.json()["send_keywords"] is True and db.ingest_state_get("cursors")["kw"][0] <= time.time()
    c.put("/api/settings", json={"send_keywords": False})
    assert "kw" not in db.ingest_state_get("cursors")


def test_la_aplicacion_arranca_el_hilo_solo_si_se_pide(tmp_path):
    from test_server_ai import StubGateway
    db = Database(tmp_path / "t.db", SecretBox())
    app = server.create_app(db, StubGateway(), start_gateway=False)
    assert app.state.sender.thread is None


def test_api_acepta_url_pegada_y_toma_https_del_esquema(api):
    c, db, srv, sender = api
    r = c.put("/api/settings", json={"server_host": "http://localhost:3000/v1/ingest", "server_https": True})
    assert r.status_code == 200 and r.json()["server_host"] == "localhost:3000" and r.json()["server_https"] is False
    r = c.put("/api/settings", json={"server_host": "https://eventos.ejemplo.com/"})
    assert r.json()["server_host"] == "eventos.ejemplo.com" and r.json()["server_https"] is True
    assert c.put("/api/settings", json={"server_host": "https://usuario:clave@host/"}).status_code == 422
    assert c.put("/api/settings", json={"server_host": "ftp://host"}).status_code == 422


# ---------------------------------------------------------------- franja horaria
def test_api_franja_horaria_valida_guarda_y_aparece_en_el_estado(api):
    c, db, srv, sender = api
    assert c.get("/api/settings").json()["timezone"] == ""
    r = c.put("/api/settings", json={"timezone": "America/Mexico_City"})
    assert r.status_code == 200 and r.json()["timezone"] == "America/Mexico_City"
    assert c.get("/api/state").json()["timezone"] == "America/Mexico_City"
    for malo in ["Marte/Olimpo", "../etc/passwd", "America/Mexico City", "x" * 70, "UTC;rm"]:
        assert c.put("/api/settings", json={"timezone": malo}).status_code == 422
    assert c.get("/api/settings").json()["timezone"] == "America/Mexico_City"      # lo inválido no cambió nada
    assert c.put("/api/settings", json={"timezone": ""}).json()["timezone"] == ""    # vuelve a la del equipo


def test_lista_de_franjas_incluye_offsets_y_la_del_equipo(api):
    c, db, srv, sender = api
    j = c.get("/api/timezones").json()
    z = {x["name"]: x["offset_min"] for x in j["zones"]}
    assert z["America/Mexico_City"] in (-360, -300) and z["Asia/Kolkata"] == 330 and "UTC" in z
    assert not any(n.startswith("Etc/") for n in z) and "name" in j["system"] and "offset_min" in j["system"]
    anon = TestClient(server.create_app(db, api[0].app.state.gateway, start_gateway=False), headers={"X-CameraAI": "1"})
    assert anon.get("/api/timezones").status_code == 401


def test_formato_de_horas_segun_la_franja():
    from cameraai import settings as st
    ts = 1798179036                                              # 2026-12-25 06:10:36 UTC
    assert st.fmt_ts(ts, "UTC") == "2026-12-25 06:10:36"
    assert st.fmt_ts(ts, "Asia/Kolkata") == "2026-12-25 11:40:36"
    assert st.fmt_ts(ts, "America/Mexico_City", "%H:%M") == "00:10"
    assert st.utc_offset_min("Asia/Kolkata") == 330 and st.offset_label(330) == "UTC+05:30" and st.offset_label(-360) == "UTC−06:00"
    assert st.clean_timezone("  ") == "" and st.tz_for("Zona/Rota") is not None       # una zona ilegible no rompe


def test_csv_de_palabras_incluye_hora_local_en_la_franja_configurada(api):
    c, db, srv, sender = api
    cid = db.add_camera(name="Salón", ip="192.168.1.5", brand="generica", created_at=time.time())
    db.kw_event_add(cid, "ayuda", "personalizada", 0.9, ts=1798179036)
    c.put("/api/settings", json={"timezone": "Asia/Kolkata"})
    t = c.get(f"/api/cameras/{cid}/keywords/events.csv").text.splitlines()
    assert t[0].startswith("fecha_hora_utc,fecha_hora_local,palabra") and t[1].startswith("2026-12-25 06:10:36,2026-12-25 11:40:36,ayuda")
