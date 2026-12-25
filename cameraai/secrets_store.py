"""Cifrado de credenciales de cámaras en reposo (Fernet / AES).

Clave maestra, en orden de prioridad:
  1. Variable de entorno CAMERAAI_MASTER_KEY (clave Fernet urlsafe-base64).
  2. Archivo `master.key` en el directorio de datos (permisos 0600).
Integración con el llavero del sistema (Keychain / Credential Manager /
Secret Service): pendiente (T-031).
"""
import os

from cryptography.fernet import Fernet, InvalidToken

from .paths import data_dir


class SecretBox:
    def __init__(self, key: bytes = None):
        self._fernet = Fernet(key or self._load_key())

    @staticmethod
    def _load_key() -> bytes:
        env = os.environ.get("CAMERAAI_MASTER_KEY")
        if env:
            return env.encode()
        path = data_dir() / "master.key"
        if path.exists():
            return path.read_bytes().strip()
        key = Fernet.generate_key()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key)
        return key

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as e:
            raise ValueError("No se pudo descifrar: clave maestra incorrecta") from e
