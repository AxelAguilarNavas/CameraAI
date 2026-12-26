"""Compatibilidad con Windows y con el ejecutable congelado (W-04…W-06). Corren en cualquier sistema."""
import os
import sys
import types
from pathlib import Path

from cameraai import paths, webcams, winproc


def test_self_cmd_desde_el_codigo(monkeypatch):
    monkeypatch.setattr(paths, "IS_FROZEN", False)
    assert paths.self_cmd("worker", "--model", "s") == [sys.executable, "-m", "cameraai", "worker", "--model", "s"]


def test_self_cmd_congelado_usa_el_propio_ejecutable(monkeypatch):
    monkeypatch.setattr(paths, "IS_FROZEN", True)
    assert paths.self_cmd("audio-worker") == [sys.executable, "audio-worker"]


def test_popen_flags_solo_en_windows(monkeypatch):
    monkeypatch.setattr(paths, "IS_WINDOWS", False)
    assert paths.popen_flags(5) == 0
    monkeypatch.setattr(paths, "IS_WINDOWS", True)
    assert paths.popen_flags() == 0x08000000 and paths.popen_flags(0x200) == 0x08000200


def test_tools_bin_se_antepone_al_path(tmp_path, monkeypatch):
    (tmp_path / "tools" / "bin").mkdir(parents=True)
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("PATH", "/usr/bin")
    paths._prepend_tool_dirs()
    first = os.environ["PATH"].split(os.pathsep)[0]
    assert Path(first) == tmp_path / "tools" / "bin"
    paths._prepend_tool_dirs()                      # idempotente
    assert os.environ["PATH"].split(os.pathsep).count(first) == 1


def test_job_object_no_hace_nada_fuera_de_windows():
    if os.name != "nt":
        assert winproc.kill_children_on_exit() is False


def test_ensure_std_streams_redirige_al_registro(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMERAAI_DATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    log = paths.ensure_std_streams()
    print("hola desde un .exe sin consola")
    log.flush()
    assert "hola desde un .exe" in (tmp_path / "logs" / "cameraai.log").read_text(encoding="utf-8")
    log.close()


def test_subcomando_worker_pasa_sus_opciones(monkeypatch):
    import cameraai.__main__ as m
    vistos = {}
    fake = types.SimpleNamespace(main=lambda: vistos.setdefault("argv", list(sys.argv)))
    monkeypatch.setitem(sys.modules, "cameraai.ai.worker", fake)
    monkeypatch.setattr(sys, "argv", ["cameraai", "worker", "--model", "s", "--fps", "2"])
    m.main()
    assert vistos["argv"][1:] == ["--model", "s", "--fps", "2"]


def test_nota_de_webcam_en_windows_menciona_el_permiso():
    assert "Privacidad" in webcams.exclusive_note("windows")
    assert "Privacidad" not in webcams.exclusive_note("macos")
