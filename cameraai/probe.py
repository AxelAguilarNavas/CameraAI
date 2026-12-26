"""Sondas de solo lectura: TCP, ISAPI (Hikvision), ONVIF y RTSP.

Extraído de audit_camaras.py (T-009). Módulo único y compartido: la auditoría
por consola, el descubrimiento y el backend web usan estas mismas funciones.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .paths import popen_flags

TIMEOUT = 5

NS_DEVICE = "http://www.onvif.org/ver10/device/wsdl"
NS_MEDIA = "http://www.onvif.org/ver10/media/wsdl"


# ---------------------------------------------------------------- utilidades
def tcp_open(ip, port, timeout=TIMEOUT):
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def strip_ns(xml_text):
    """Quita namespaces y prefijos para buscar etiquetas por nombre simple."""
    xml_text = re.sub(r'\sxmlns(:\w+)?="[^"]+"', "", xml_text)
    xml_text = re.sub(r"<(/?)\w+:", r"<\1", xml_text)
    return re.sub(r"(\s)\w+:(\w+=)", r"\1\2", xml_text)


def parse(xml_text):
    try:
        return ET.fromstring(strip_ns(xml_text))
    except ET.ParseError:
        return None


def find(xml_text, tag):
    root = parse(xml_text)
    el = root.find(f".//{tag}") if root is not None else None
    return (el.text or "").strip() if el is not None else ""


def findall(xml_text, tag):
    root = parse(xml_text)
    return [(e.text or "").strip() for e in root.iter(tag)] if root is not None else []


# --------------------------------------------------------------------- ISAPI
def isapi_get(ip, port, user, pwd, path, timeout=TIMEOUT):
    """GET con autenticación Digest (fallback Basic). Devuelve (status, texto)."""
    base = f"http://{ip}:{port}"
    pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    pm.add_password(None, base, user, pwd)
    opener = urllib.request.build_opener(
        urllib.request.HTTPDigestAuthHandler(pm),
        urllib.request.HTTPBasicAuthHandler(pm),
    )
    try:
        with opener.open(base + path, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        return 0, str(e)


def http_head_info(ip, port, path="/", timeout=2):
    """GET sin credenciales: devuelve (status, Server, WWW-Authenticate, inicio del cuerpo)."""
    try:
        req = urllib.request.Request(f"http://{ip}:{port}{path}")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (r.status, r.headers.get("Server", ""), r.headers.get("WWW-Authenticate", ""),
                    r.read(2048).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        h = e.headers
        return e.code, (h.get("Server", "") if h else ""), (h.get("WWW-Authenticate", "") if h else ""), ""
    except Exception:
        return 0, "", "", ""


# --------------------------------------------------------------------- ONVIF
def _wsse(user, pwd):
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(
        hashlib.sha1(nonce + created.encode() + pwd.encode()).digest()).decode()
    return (
        '<s:Header><Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/'
        'wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken>'
        f"<Username>{_xml_escape(user)}</Username>"
        '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-'
        f'username-token-profile-1.0#PasswordDigest">{digest}</Password>'
        f'<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-'
        f'wss-soap-message-security-1.0#Base64Binary">{base64.b64encode(nonce).decode()}</Nonce>'
        f'<Created xmlns="http://docs.oasis-open.org/wss/2003/01/oasis-200301-wss-'
        f'wssecurity-utility-1.0.xsd">{created}</Created>'
        "</UsernameToken></Security></s:Header>"
    )


def _xml_escape(text):
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def onvif_call(url, body, user=None, pwd=None, timeout=TIMEOUT):
    header = _wsse(user, pwd) if user else ""
    env = ('<?xml version="1.0" encoding="utf-8"?>'
           '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
           f"{header}<s:Body>{body}</s:Body></s:Envelope>")
    req = urllib.request.Request(
        url, data=env.encode(),
        headers={"Content-Type": "application/soap+xml; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def onvif_reachable(ip, oport, timeout=2):
    """¿Responde ONVIF (sin credenciales) en este puerto?"""
    st, txt = onvif_call(
        f"http://{ip}:{oport}/onvif/device_service",
        f'<GetSystemDateAndTime xmlns="{NS_DEVICE}"/>', timeout=timeout)
    return st == 200 and "SystemDateAndTime" in txt


def _service_url(ip, oport, xaddr):
    """Reconstruye la URL del servicio con la IP/puerto conocidos (evita redirecciones a otros hosts)."""
    parts = urlsplit(xaddr)
    return f"http://{ip}:{oport}{parts.path}"


def onvif_probe(ip, oport, user, pwd, timeout=TIMEOUT):
    """Consulta ONVIF (solo lectura). Devuelve un dict con la información disponible."""
    out = {"reachable": False, "error": "", "model": "", "firmware": "", "serial": "",
           "profiles": [], "ptz_path": ""}
    dev = f"http://{ip}:{oport}/onvif/device_service"
    st, _ = onvif_call(dev, f'<GetSystemDateAndTime xmlns="{NS_DEVICE}"/>', timeout=timeout)
    if st != 200:
        return out
    out["reachable"] = True
    st, txt = onvif_call(dev, f'<GetDeviceInformation xmlns="{NS_DEVICE}"/>', user, pwd, timeout)
    if st != 200:
        out["error"] = "auth"
        return out
    out["model"] = find(txt, "Model")
    out["firmware"] = find(txt, "FirmwareVersion")
    out["serial"] = find(txt, "SerialNumber")

    st, txt = onvif_call(
        dev, f'<GetCapabilities xmlns="{NS_DEVICE}"><Category>All</Category></GetCapabilities>',
        user, pwd, timeout)
    root = parse(txt) if st == 200 else None
    media = ptz = ""
    if root is not None:
        m = root.find(".//Media/XAddr")
        p = root.find(".//PTZ/XAddr")
        media = (m.text or "").strip() if m is not None else ""
        ptz = (p.text or "").strip() if p is not None else ""
    if not media:
        st, txt = onvif_call(
            dev, f'<GetCapabilities xmlns="{NS_DEVICE}"><Category>Media</Category></GetCapabilities>',
            user, pwd, timeout)
        media = find(txt, "XAddr") if st == 200 else ""
    if not media:
        return out
    media_url = _service_url(ip, oport, media)
    st, txt = onvif_call(media_url, f'<GetProfiles xmlns="{NS_MEDIA}"/>', user, pwd, timeout)
    root = parse(txt) if st == 200 else None
    if root is None:
        return out
    for p in root.findall(".//Profiles")[:4]:
        token = p.get("token", "")
        enc = p.find(".//VideoEncoderConfiguration/Encoding")
        w = p.find(".//VideoEncoderConfiguration/Resolution/Width")
        h = p.find(".//VideoEncoderConfiguration/Resolution/Height")
        st2, txt2 = onvif_call(
            media_url,
            f'<GetStreamUri xmlns="{NS_MEDIA}"><StreamSetup>'
            '<Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>'
            '<Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>RTSP</Protocol>'
            f"</Transport></StreamSetup><ProfileToken>{_xml_escape(token)}</ProfileToken></GetStreamUri>",
            user, pwd, timeout)
        out["profiles"].append({
            "token": token,
            "encoding": (enc.text or "").strip() if enc is not None else "",
            "width": int(w.text) if w is not None and (w.text or "").isdigit() else 0,
            "height": int(h.text) if h is not None and (h.text or "").isdigit() else 0,
            "uri": find(txt2, "Uri") if st2 == 200 else "",
            "has_ptz": p.find("PTZConfiguration") is not None,
        })
    if ptz:
        out["ptz_path"] = urlsplit(ptz).path
    return out


# ---------------------------------------------------------------------- RTSP
def with_credentials(url, user, pwd):
    """Inserta usuario/clave en una URL RTSP descubierta (sin credenciales)."""
    from .netutil import build_rtsp
    parts = urlsplit(url)
    if parts.username:
        return url
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    return build_rtsp(user, pwd, parts.hostname or "", parts.port or 554, path)


def probe_rtsp_full(url, timeout_s=15):
    """ffprobe de todos los streams. Devuelve dict con estado, video y audio."""
    res = {"state": "", "video": None, "audio": None, "error": ""}
    if not shutil.which("ffprobe"):
        res["state"] = "ffprobe no instalado"
        return res
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-of", "json",
             "-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate,sample_rate,channels",
             "-timeout", "8000000", url],
            capture_output=True, text=True, timeout=timeout_s, creationflags=popen_flags())
    except subprocess.TimeoutExpired:
        res["state"] = "timeout"
        return res
    if out.returncode != 0:
        res["state"] = "FALLA"
        res["error"] = out.stderr.strip()[:120]
        return res
    try:
        streams = json.loads(out.stdout).get("streams", [])
    except json.JSONDecodeError:
        streams = []
    for s in streams:
        if s.get("codec_type") == "video" and res["video"] is None:
            res["video"] = {"codec": s.get("codec_name", ""), "width": s.get("width", 0),
                            "height": s.get("height", 0), "fps": s.get("avg_frame_rate", "")}
        elif s.get("codec_type") == "audio" and res["audio"] is None:
            res["audio"] = {"codec": s.get("codec_name", ""), "rate": s.get("sample_rate", ""),
                            "channels": s.get("channels", 0)}
    res["state"] = "OK" if res["video"] else "FALLA"
    if not res["video"]:
        res["error"] = "sin video"
    return res


def probe_rtsp(url):
    """Compatibilidad con audit_camaras.py: (estado, códec, 'WxH@fps')."""
    r = probe_rtsp_full(url)
    if r["state"] != "OK":
        return r["state"], "", r["error"]
    v = r["video"]
    return "OK", v["codec"], f'{v["width"]}x{v["height"]}@{v["fps"]}'
