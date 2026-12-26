"""Instancia única por carpeta de datos (servidor, worker de IA y worker de voz).

Dos servidores sobre la misma base de datos duplicarían el historial, el envío al servidor y los procesos de IA.
Cada servicio toma un **bloqueo del sistema operativo** sobre `<datos>/locks/<nombre>.lock`:
  - lo libera el propio sistema si el proceso muere (kill -9, corte de luz): nunca queda un bloqueo «viejo»;
  - el archivo guarda el pid y el puerto de quien lo tiene, solo para informar al usuario.
Carpetas de datos distintas (CAMERAAI_DATA) son instalaciones distintas y pueden convivir.
"""
import json
import os
import sys
import time

from .paths import data_dir

LOCK_OFFSET = 1 << 30                        # posición del byte bloqueado en Windows (ver _try)
PARENT_ENV = "CAMERAAI_INSTANCE_PARENT"      # el supervisor --reload ya tiene el bloqueo y lo cede a su hijo


class InstanceLock:
    def __init__(self, name: str, directory=None):
        d = (directory or data_dir()) / "locks"
        d.mkdir(parents=True, exist_ok=True)
        self.name, self.path, self._fh = name, d / f"{name}.lock", None

    def _try(self) -> bool:
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                # En Windows un byte bloqueado no se puede leer desde otro proceso: se bloquea uno muy lejano (más allá
                # del final) para que `holder()` siga leyendo el pid y el puerto del archivo.
                fh.seek(LOCK_OFFSET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                fh.seek(0)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def acquire(self, wait: float = 0.0, **info) -> bool:
        """Toma el bloqueo; reintenta hasta `wait` segundos (un reinicio puede coincidir con el cierre del anterior)."""
        end = time.time() + wait
        while True:
            if self._try():
                self.update(**info)
                return True
            if time.time() >= end:
                return False
            time.sleep(0.2)

    def update(self, **info):
        if not self._fh:
            return
        data = json.dumps({"pid": os.getpid(), **info}).encode()
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(data)
        self._fh.flush()

    def holder(self) -> dict:
        """Quién lo tiene (pid, puerto…), si se puede leer."""
        try:
            return json.loads(self.path.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return {}

    def release(self):
        if self._fh:
            try:
                self._fh.close()               # cerrar libera el bloqueo
            finally:
                self._fh = None


def held_by_parent() -> bool:
    """True si este proceso es el hijo de un supervisor --reload que ya posee el bloqueo del servidor."""
    return os.environ.get(PARENT_ENV) == str(os.getppid())


def guard_worker(name: str, label: str, wait: float = 15.0) -> "InstanceLock":
    """Para los workers: toma el bloqueo o termina en silencio (ya hay uno trabajando). Espera un poco porque,
    al reiniciar el servidor, el worker anterior puede estar aún cerrándose."""
    lock = InstanceLock(name)
    if not lock.acquire(wait=wait):
        print(f"{label}: ya hay otra instancia en ejecución (pid {lock.holder().get('pid', '?')}); no se inicia otra.", flush=True)
        sys.exit(0)
    return lock
