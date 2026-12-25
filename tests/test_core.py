import ipaddress
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from cameraai import discovery, gateway, netutil, probe, ptz
from cameraai.audit import audit
from cameraai.db import Database, hash_password, verify_password
from cameraai.secrets_store import SecretBox

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ netutil
def test_mask_url_oculta_credenciales():
    assert netutil.mask_url("rtsp://admin:S3cr3t@10.0.0.5:554/x") == "rtsp://***@10.0.0.5:554/x"
    assert "S3cr3t" not in netutil.mask_url("error en rtsp://u:S3cr3t@h/p y rtsp://a:b@c/d")


@pytest.mark.parametrize("ip", ["8.8.8.8", "169.254.169.254", "224.0.0.1", "0.0.0.0", "localhost", "10.0.0.1;ls", "::1", ""])
def test_ip_rechazadas(ip):
    with pytest.raises(ValueError):
        netutil.validate_camera_ip(ip)


@pytest.mark.parametrize("ip", ["192.168.3.71", "10.1.2.3", "172.16.0.9", "127.0.0.1"])
def test_ip_aceptadas(ip):
    assert netutil.validate_camera_ip(ip) == ip


def test_build_rtsp_codifica_clave():
    assert netutil.build_rtsp("u", "p@ss/1", "1.2.3.4", 554, "x") == "rtsp://u:p%40ss%2F1@1.2.3.4:554/x"


# ------------------------------------------------------------------ cifrado y base de datos
def test_hash_password_y_verificacion():
    h = hash_password("ContraseñaLarga123")
    assert verify_password("ContraseñaLarga123", h) and not verify_password("otra", h)
    assert "ContraseñaLarga123" not in h


def test_credenciales_cifradas_en_reposo(tmp_path):
    db = Database(tmp_path / "t.db", SecretBox())
    cid = db.add_camera(name="c", ip="10.0.0.2", brand="generica", username="usuario_secreto",
                        password="clave_secreta_9", rtsp_port=554)
    raw = Path(tmp_path / "t.db").read_bytes() + b"".join(p.read_bytes() for p in tmp_path.glob("t.db-*"))
    assert b"usuario_secreto" not in raw and b"clave_secreta_9" not in raw
    assert db.camera_credentials(cid) == ("usuario_secreto", "clave_secreta_9")
    assert "pass_enc" not in db.get_camera(cid) and "password" not in db.get_camera(cid)


def test_usuarios_y_sesiones(tmp_path):
    db = Database(tmp_path / "u.db", SecretBox())
    with pytest.raises(ValueError):
        db.create_user("a", "corta")
    uid = db.create_user("ana", "UnaClaveSegura123", "admin")
    assert db.authenticate("ana", "UnaClaveSegura123")["id"] == uid
    assert db.authenticate("ana", "mala") is None and db.authenticate("nadie", "x") is None
    tok = db.create_session(uid)
    assert db.session_user(tok)["username"] == "ana"
    db.delete_session(tok)
    assert db.session_user(tok) is None
    with sqlite3.connect(db.path) as c:           # el token no se guarda en claro
        assert tok not in str(c.execute("SELECT * FROM sessions").fetchall())


# ------------------------------------------------------------------ gateway
def test_fuente_go2rtc_transcodifica_solo_si_hace_falta():
    u = "rtsp://x/y"
    assert gateway.go2rtc_source(u, "pcm_alaw", "h264") == u
    assert gateway.go2rtc_source(u, "", "h264") == u
    assert gateway.go2rtc_source(u, "aac", "h264") == "ffmpeg:rtsp://x/y#video=copy#audio=opus"
    assert "#video=h264" in gateway.go2rtc_source(u, "pcm_alaw", "hevc")


# ------------------------------------------------------------------ ONVIF / PTZ
def test_strip_ns_tolera_atributos_con_prefijo():
    assert probe.find('<a:E xmlns:a="u"><a:M b:x="1" xmlns:b="v">hola</a:M></a:E>', "M") == "hola"


def test_onvif_probe_completo(onvif_server):
    p = probe.onvif_probe("127.0.0.1", onvif_server, "ro", "x")
    assert p["reachable"] and not p["error"]
    assert (p["model"], p["firmware"]) == ("Bullet 7Q", "5.6.6")
    assert [(q["token"], q["width"], q["has_ptz"]) for q in p["profiles"]] == [("p1", 2560, True), ("p2", 640, False)]
    assert p["profiles"][0]["uri"].endswith("/Streaming/Channels/101")
    assert p["ptz_path"] == "/onvif/ptz_service"


def test_onvif_credenciales_incorrectas(onvif_server):
    p = probe.onvif_probe("127.0.0.1", onvif_server, "otro", "x")
    assert p["reachable"] and p["error"] == "auth" and not p["profiles"]


def test_onvif_no_responde():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    assert not probe.onvif_probe("127.0.0.1", port, "ro", "x", timeout=1)["reachable"]
    assert not probe.onvif_reachable("127.0.0.1", port, timeout=1)


def test_ptz_envia_comandos_limitados(onvif_server):
    from conftest import FakeOnvif
    FakeOnvif.calls.clear()
    assert ptz.ptz_move("127.0.0.1", onvif_server, "/onvif/ptz_service", "p1", "ro", "x", pan=9, tilt=-9, zoom=0.5)
    assert ptz.ptz_stop("127.0.0.1", onvif_server, "/onvif/ptz_service", "p1", "ro", "x")
    move = next(c for c in FakeOnvif.calls if "ContinuousMove" in c)
    assert 'x="1.0"' in move and 'y="-1.0"' in move          # velocidades acotadas a [-1, 1]
    assert any("<Stop" in c for c in FakeOnvif.calls)


def test_audit_onvif_sin_rtsp_es_amarillo(onvif_server):
    r = audit({"ip": "127.0.0.1", "marca": "generica", "puerto_http": str(onvif_server),
               "puerto_rtsp": "1", "puerto_onvif": str(onvif_server), "usuario": "ro", "clave": "x"})
    assert r["onvif"] == "SI" and r["modelo"] == "Bullet 7Q" and r["veredicto"] == "AMARILLO"


def test_audit_sin_respuesta_es_rojo():
    r = audit({"ip": "127.0.0.1", "marca": "hikvision", "puerto_http": "1", "puerto_rtsp": "1",
               "puerto_onvif": "1", "usuario": "u", "clave": "p"})
    assert r["veredicto"] == "ROJO"


def test_cli_audit_camaras_sigue_funcionando(tmp_path):
    csv_in = tmp_path / "in.csv"
    csv_in.write_text("sitio,nombre,ip,marca,tipo,puerto_http,puerto_rtsp,puerto_onvif,usuario,clave,rtsp_url\n"
                      "S,N,127.0.0.1,generica,camara,1,1,1,u,CLAVE_QUE_NO_DEBE_SALIR,\n")
    out = tmp_path / "out.csv"
    r = subprocess.run([sys.executable, str(ROOT / "audit_camaras.py"), str(csv_in), str(out)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "ROJO" in out.read_text() and "CLAVE_QUE_NO_DEBE_SALIR" not in out.read_text()


# ------------------------------------------------------------------ descubrimiento
SAMPLE_PROBE_MATCH = ('<s:Envelope xmlns:s="x"><s:Body><d:ProbeMatches xmlns:d="y"><d:ProbeMatch>'
                      "<d:Scopes>onvif://www.onvif.org/name/Arenti-O3 onvif://www.onvif.org/hardware/Bullet%207Q</d:Scopes>"
                      "<d:XAddrs>http://192.168.3.71:8000/onvif/device_service</d:XAddrs>"
                      "</d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>")


def test_parse_ws_discovery():
    m = discovery.parse_probe_matches(SAMPLE_PROBE_MATCH, "192.168.3.71")
    assert m["name"] == "Arenti-O3" and m["hardware"] == "Bullet 7Q" and m["hosts"] == [("192.168.3.71", 8000)]


def test_port_scan_encuentra_puertos_abiertos():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); port = s.getsockname()[1]
    try:
        assert discovery.port_scan(["127.0.0.1"], ports=(port, 1), timeout=1) == {"127.0.0.1": [port]}
    finally:
        s.close()


def test_fingerprint_onvif(onvif_server, monkeypatch):
    assert discovery.fingerprint("127.0.0.1", [onvif_server])["onvif_port"] == 0   # fuera de ONVIF_PORTS: no se sondea
    monkeypatch.setattr(discovery, "ONVIF_PORTS", (onvif_server,))
    assert discovery.fingerprint("127.0.0.1", [onvif_server])["onvif_port"] == onvif_server


def test_discover_clasifica_y_excluye_equipos_sin_video(onvif_server, monkeypatch):
    monkeypatch.setattr(discovery, "SCAN_PORTS", (onvif_server,))
    monkeypatch.setattr(discovery, "ONVIF_PORTS", (onvif_server,))
    monkeypatch.setattr(discovery, "RTSP_PORTS", (onvif_server + 1,))
    nets = [("127.0.0.9", ipaddress.ip_network("127.0.0.0/30"))]
    r = discovery.discover(networks=nets, ws=False)
    assert [d["ip"] for d in r["devices"]] == ["127.0.0.1"] and r["devices"][0]["state"] == "onvif"
    monkeypatch.setattr(discovery, "ONVIF_PORTS", ())
    assert discovery.discover(networks=nets, ws=False)["devices"] == []     # abierto pero sin evidencia de cámara


def test_abre_el_navegador_cuando_el_servidor_responde():
    import socket
    from cameraai.__main__ import open_browser_when_ready
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)                                         # nadie hace accept(): hace falta margen para varias conexiones
    port = srv.getsockname()[1]
    abiertas = []
    try:
        assert open_browser_when_ready("127.0.0.1", port, timeout=3, opener=lambda u: abiertas.append(u) or True)
        assert abiertas == [f"http://127.0.0.1:{port}/"]
        abiertas.clear()                                   # 0.0.0.0 se abre como 127.0.0.1
        assert open_browser_when_ready("0.0.0.0", port, timeout=3, opener=lambda u: abiertas.append(u) or True)
        assert abiertas == [f"http://127.0.0.1:{port}/"]
    finally:
        srv.close()


def test_no_abre_el_navegador_si_el_servidor_no_responde():
    import socket
    from cameraai.__main__ import open_browser_when_ready
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                              # puerto libre: nadie escucha
    abiertas = []
    assert not open_browser_when_ready("127.0.0.1", port, timeout=0.6, opener=abiertas.append, sleep=lambda _: None)
    assert abiertas == []


def test_start_browser_thread_respeta_no_browser(monkeypatch):
    import types
    from cameraai import __main__ as m
    lanzados = []
    monkeypatch.setattr("threading.Thread", lambda **k: types.SimpleNamespace(start=lambda: lanzados.append(k)))
    monkeypatch.delenv("CAMERAAI_NO_BROWSER", raising=False)
    m.start_browser_thread(types.SimpleNamespace(host="127.0.0.1", port=8080, no_browser=True))
    m.start_browser_thread(types.SimpleNamespace(host="127.0.0.1", port=8080, no_browser=False))
    monkeypatch.setenv("CAMERAAI_NO_BROWSER", "1")
    m.start_browser_thread(types.SimpleNamespace(host="127.0.0.1", port=8080, no_browser=False))
    assert len(lanzados) == 1 and lanzados[0]["args"] == ("127.0.0.1", 8080)
