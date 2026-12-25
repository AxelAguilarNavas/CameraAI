"""Instancia única por carpeta de datos."""
import argparse
import os
import subprocess
import sys
import time

import pytest

from cameraai import __main__ as cli
from cameraai import instance
from cameraai.instance import InstanceLock


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMERAAI_DATA", str(tmp_path))
    monkeypatch.delenv(instance.PARENT_ENV, raising=False)
    return tmp_path


def holder_process(datos, name="server", extra=""):
    """Proceso aparte que toma el bloqueo y lo mantiene hasta que se le mata."""
    code = (f"import time; from cameraai.instance import InstanceLock; l=InstanceLock('{name}'); "
            f"assert l.acquire(host='127.0.0.1', port=8765); print('listo', flush=True); time.sleep(60)")
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "CAMERAAI_DATA": str(datos)})
    assert p.stdout.readline().strip() == "listo"
    return p


def test_solo_un_proceso_puede_tener_el_bloqueo_y_se_libera_al_morir(datos):
    p = holder_process(datos)
    try:
        l2 = InstanceLock("server")
        assert l2.acquire() is False
        assert l2.holder()["pid"] == p.pid and l2.holder()["port"] == 8765
    finally:
        p.kill()
        p.wait()
    assert l2.acquire(wait=3) is True                  # el sistema lo liberó: no queda un bloqueo «viejo»
    l2.release()


def test_bloqueos_de_distinto_nombre_y_de_distinta_carpeta_no_se_estorban(datos, tmp_path_factory):
    a, b = InstanceLock("server"), InstanceLock("worker-ai")
    assert a.acquire() and b.acquire()
    otra = InstanceLock("server", tmp_path_factory.mktemp("otra"))
    assert otra.acquire()                              # otra instalación (otra carpeta de datos) convive
    for x in (a, b, otra):
        x.release()


def test_reintenta_hasta_que_el_anterior_termina_de_cerrarse(datos):
    a = InstanceLock("server")
    assert a.acquire()
    import threading
    threading.Timer(0.6, a.release).start()
    assert InstanceLock("server").acquire(wait=5) is True


def args(**kw):
    return argparse.Namespace(host="127.0.0.1", port=8765, no_browser=True, **kw)


def test_el_servidor_no_arranca_si_ya_hay_otro_y_dice_donde_esta(datos, capsys):
    p = holder_process(datos)
    try:
        t0 = time.time()
        assert cli.claim_server(args()) is None
        out = capsys.readouterr().out
        assert "ya está en ejecución" in out and str(p.pid) in out and "http://127.0.0.1:8765/" in out
        assert time.time() - t0 < 6
    finally:
        p.kill()
        p.wait()
    lock = cli.claim_server(args())
    assert lock is not None
    lock.release()


def test_abre_el_navegador_en_la_instancia_existente_salvo_con_no_browser(datos, monkeypatch):
    p = holder_process(datos)
    abiertas = []
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda u: abiertas.append(u) or True)
    try:
        a = args()
        a.no_browser = False
        monkeypatch.delenv("CAMERAAI_NO_BROWSER", raising=False)
        assert cli.claim_server(a) is None and abiertas == ["http://127.0.0.1:8765/"]
        a.no_browser = True
        assert cli.claim_server(a) is None and len(abiertas) == 1
    finally:
        p.kill()
        p.wait()


def test_puerto_ocupado_por_otro_programa_da_un_error_claro(datos, capsys):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    try:
        with pytest.raises(SystemExit) as e:
            cli.claim_server(argparse.Namespace(host="127.0.0.1", port=port, no_browser=True))
        assert e.value.code == 1 and "ocupado" in capsys.readouterr().out
    finally:
        s.close()
    lock = InstanceLock("server")
    assert lock.acquire()                              # el intento fallido no dejó el bloqueo tomado
    lock.release()


def test_el_hijo_del_supervisor_reload_no_toma_el_bloqueo_otra_vez(datos, monkeypatch):
    sup = InstanceLock("server")
    assert sup.acquire(port=8765)                      # el supervisor lo posee
    monkeypatch.setenv(instance.PARENT_ENV, str(os.getppid()))      # este proceso hace de hijo
    hijo = cli.claim_server(args())
    assert hijo is not None                            # no falla aunque el bloqueo esté tomado por su padre
    monkeypatch.setenv(instance.PARENT_ENV, "1")        # variable heredada pero de otro padre: no vale
    assert cli.claim_server(args()) is None
    sup.release()


def test_un_worker_duplicado_termina_sin_hacer_nada(datos, capsys):
    p = holder_process(datos, "worker-ai")
    try:
        with pytest.raises(SystemExit) as e:
            instance.guard_worker("worker-ai", "IA de conteo", wait=0.5)
        assert e.value.code == 0 and "ya hay otra instancia" in capsys.readouterr().out
    finally:
        p.kill()
        p.wait()
