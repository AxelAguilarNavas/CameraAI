"""Utilidades de red y seguridad: enmascarado de URL y validación de IP (anti-SSRF)."""
import ipaddress
import os
import re
from urllib.parse import quote, urlsplit


def mask_url(text: str) -> str:
    """Oculta usuario/clave de cualquier URL con credenciales: rtsp://***@host."""
    return re.sub(r"//[^@/\s]*@", "//***@", text or "")


def allow_loopback() -> bool:
    return os.environ.get("CAMERAAI_ALLOW_LOOPBACK") == "1"


def validate_camera_ip(value: str) -> str:
    """Acepta solo IP literal privada (o loopback si se habilita para pruebas).

    Rechaza nombres de host, IP públicas, link-local y multicast para evitar
    que la app se use como puente (SSRF) hacia Internet u otros servicios.
    """
    try:
        ip = ipaddress.ip_address((value or "").strip())
    except ValueError:
        raise ValueError("La dirección debe ser una IP válida (no un nombre de host)")
    if ip.version != 4:
        raise ValueError("Solo se admiten direcciones IPv4")
    if ip.is_loopback:
        if allow_loopback():
            return str(ip)
        raise ValueError("Dirección de loopback no permitida")
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise ValueError("Dirección no permitida")
    if not ip.is_private:
        raise ValueError("Solo se admiten direcciones de red local (privadas)")
    return str(ip)


def validate_port(value, default: int) -> int:
    if value in (None, ""):
        return default
    port = int(value)
    if not 1 <= port <= 65535:
        raise ValueError("Puerto fuera de rango")
    return port


def build_rtsp(user: str, pwd: str, ip: str, port: int, path: str) -> str:
    path = path if path.startswith("/") else "/" + path
    auth = f"{quote(user, safe='')}:{quote(pwd, safe='')}@" if user else ""
    return f"rtsp://{auth}{ip}:{port}{path}"


def url_path(url: str) -> str:
    """Ruta + query de una URL (sin host ni credenciales)."""
    parts = urlsplit(url)
    return parts.path + (f"?{parts.query}" if parts.query else "")
