"""Ajustes de la instalación: nombre del local, servidor receptor de eventos (IP/nombre, API Key, HTTPS)
e intervalo de envío. El envío en sí lo hace `cameraai/ingest.py`.

La API Key es un secreto: se guarda cifrada (Fernet) y NUNCA se devuelve al navegador ni se registra.
"""
import ipaddress
import re

SITE_NAME_MAX = 60
RETENTION_HOURS = 16                                    # máximo que el equipo conserva cualquier dato (conteos, zonas, calor, palabras)
RETENTION_SECONDS = RETENTION_HOURS * 3600
RETENTION_MINUTES = RETENTION_HOURS * 60
UNSENT_HOURS = 7 * 24                                   # sin conexión: lo que aún no se envió se sigue acumulando hasta 7 días
UNSENT_SECONDS = UNSENT_HOURS * 3600
BACKUP_MIN, BACKUP_MAX, BACKUP_DEFAULT = 5, RETENTION_MINUTES, 60    # minutos entre envíos (nunca más que la retención)
DEFAULTS = {"site_name": "", "server_host": "", "backup_minutes": BACKUP_DEFAULT,
            "server_https": True,            # HTTPS por defecto; HTTP solo para pruebas en red local
            "send_keywords": False,
            "delete_after_send": False,      # borrar del equipo lo que el servidor ya confirmó (apagado: se conserva para las gráficas)
            "timezone": ""}                  # "" = la del equipo; si no, nombre IANA (America/Mexico_City)          # eventos de palabras en audio: solo con autorización expresa del cliente

_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


def clean_site_name(v: str) -> str:
    v = " ".join(str(v).split())
    if any(ord(ch) < 32 for ch in v):
        raise ValueError("El nombre del local tiene caracteres no válidos.")
    if len(v) > SITE_NAME_MAX:
        raise ValueError(f"El nombre del local admite hasta {SITE_NAME_MAX} caracteres.")
    return v


def split_server_url(v: str):
    """Si pegaron una URL completa (http://host:3000/v1/ingest) devuelve (host:puerto, usa_https); si no, (v, None).
    Descarta ruta, consulta y barra final; rechaza usuario@ (credenciales en la URL)."""
    v = str(v).strip()
    m = re.fullmatch(r"(?i)(https?)://([^/?#]*)(?:[/?#].*)?", v)
    if not m:
        return v, None
    if "@" in m.group(2):
        raise ValueError("Servidor no válido: no incluya usuario ni clave en la dirección.")
    return m.group(2), m.group(1).lower() == "https"


def clean_server_host(v: str) -> str:
    """Acepta IP (v4/v6) o nombre de host, con puerto opcional (host:puerto, [v6]:puerto). Vacío = sin servidor.
    Rechaza esquemas (http://), rutas, usuarios y espacios: solo dirección y puerto."""
    v = str(v).strip()
    if not v:
        return ""
    bad = ValueError("Servidor no válido. Use una IP o nombre (p. ej. 192.168.1.50 o eventos.ejemplo.com), "
                     "con puerto opcional (192.168.1.50:8443).")
    if re.search(r"[\s/\\@?#]", v) or "://" in v:
        raise bad
    host, port = v, None
    if v.startswith("["):                              # IPv6 con puerto: [::1]:8443
        m = re.fullmatch(r"\[([0-9A-Fa-f:.]+)\](?::(\d{1,5}))?", v)
        if not m:
            raise bad
        host, port = m.group(1), m.group(2)
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise bad
        if port is not None and not 1 <= int(port) <= 65535:
            raise bad
        return f"[{host}]" + (f":{int(port)}" if port else "")
    if v.count(":") == 1:
        host, port = v.split(":")
    elif v.count(":") > 1:                             # IPv6 sin corchetes (sin puerto)
        try:
            return str(ipaddress.IPv6Address(v))
        except ValueError:
            raise bad
    if port is not None and not (port.isdigit() and 1 <= int(port) <= 65535):
        raise bad
    if re.fullmatch(r"[0-9.]+", host):                 # parece IPv4: debe serlo
        try:
            host = str(ipaddress.IPv4Address(host))
        except ValueError:
            raise bad
    else:
        host = host.rstrip(".").lower()
        if len(host) > 253 or not all(_LABEL.match(p) for p in host.split(".")):
            raise bad
    return host + (f":{int(port)}" if port else "")


def clean_api_key(v: str) -> str:
    """Token Bearer del agente: ASCII visible sin espacios (seguro como valor de cabecera HTTP)."""
    v = str(v).strip()
    if not re.fullmatch(r"[\x21-\x7e]{8,300}", v):
        raise ValueError("API Key no válida: use el texto completo que muestra el portal del servidor (8 a 300 caracteres, sin espacios).")
    return v


def clean_backup_minutes(v) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError("El intervalo debe ser un número de minutos.")
    if not BACKUP_MIN <= n <= BACKUP_MAX:
        raise ValueError(f"El intervalo debe estar entre {BACKUP_MIN} minutos y {BACKUP_MAX // 60} horas.")
    return n


# ---------------------------------------------------------------- franja horaria
def clean_timezone(v: str) -> str:
    """"" = usar la zona del equipo; si no, un nombre IANA existente (America/Mexico_City, UTC…)."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    v = str(v).strip()
    if not v:
        return ""
    bad = ValueError("Franja horaria no reconocida. Elija una de la lista.")
    if not re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", v):
        raise bad
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise bad
    return v


def tz_for(name: str):
    """tzinfo de la franja configurada; vacío (o ilegible) = la zona del equipo."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo


def fmt_ts(ts: float, name: str, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    from datetime import datetime
    return datetime.fromtimestamp(ts, tz_for(name)).strftime(fmt)


def utc_offset_min(name: str, ts: float = None) -> int:
    import time as _t
    from datetime import datetime
    off = datetime.fromtimestamp(ts if ts is not None else _t.time(), tz_for(name)).utcoffset()
    return int(off.total_seconds() // 60) if off else 0


def offset_label(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "−"
    m = abs(minutes)
    return f"UTC{sign}{m // 60:02d}:{m % 60:02d}"


def list_timezones(now: float = None) -> list:
    """[{name, offset_min}] ordenadas por nombre (los Etc/* y alias técnicos se omiten; UTC se conserva)."""
    from zoneinfo import available_timezones
    out = []
    for n in sorted(available_timezones()):
        if n.startswith(("Etc/", "posix", "right", "SystemV/")) or n in ("localtime", "Factory") or "/" not in n and n != "UTC":
            continue
        out.append({"name": n, "offset_min": utc_offset_min(n, now)})
    return out


def system_timezone_label() -> str:
    """Nombre de la zona del equipo si se puede saber (macOS/Linux), si no, la abreviatura."""
    import os
    import time as _t
    try:
        p = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in p:
            return p.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return _t.tzname[0]
