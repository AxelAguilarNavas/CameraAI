"""Descubrimiento automático de cámaras en la red local.

Dos estrategias complementarias (T-010, T-011):
  1. WS-Discovery de ONVIF (multicast UDP 239.255.255.250:3702).
  2. Escaneo de puertos TCP de video en la subred (respaldo; funciona aunque el
     multicast esté bloqueado, p. ej. dentro de Docker en Windows/macOS).

Solo lectura: no envía credenciales ni cambia nada en los equipos. Solo escanea
rangos de red privados, nunca Internet.
"""
import ipaddress
import re
import select
import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

import ifaddr

from .netutil import allow_loopback
from .probe import http_head_info, onvif_reachable, tcp_open

WS_ADDR = ("239.255.255.250", 3702)
RTSP_PORTS = (554, 8554, 10554)
SCAN_PORTS = (554, 8554, 10554, 8000, 80, 8080, 8899, 2020)
ONVIF_PORTS = (80, 8000, 8080, 8899, 2020)
MAX_HOSTS = 1024

PROBE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
    'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
    'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header>'
    "<w:MessageID>uuid:{mid}</w:MessageID>"
    "<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>"
    "<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>"
    "<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>"
)


# ------------------------------------------------------------ interfaces
def local_networks():
    """Redes IPv4 privadas de las interfaces activas: [(ip_local, red)]."""
    nets = []
    for adapter in ifaddr.get_adapters():
        for ipinfo in adapter.ips:
            if not ipinfo.is_IPv4:
                continue
            ip = ipinfo.ip
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local or not addr.is_private:
                continue
            prefix = max(ipinfo.network_prefix, 22)   # nunca más de 1024 hosts
            net = ipaddress.ip_network(f"{ip}/{prefix}", strict=False)
            nets.append((ip, net))
    return nets


# ------------------------------------------------------------ WS-Discovery
def parse_probe_matches(data: str, source_ip: str):
    """Extrae XAddrs, nombre y hardware de una respuesta ProbeMatches."""
    xaddrs = re.findall(r"https?://[^\s<]+", " ".join(re.findall(r"<[^>]*XAddrs[^>]*>([^<]*)<", data)))
    scopes = " ".join(re.findall(r"<[^>]*Scopes[^>]*>([^<]*)<", data))
    name = hardware = ""
    m = re.search(r"onvif://www\.onvif\.org/name/(\S+)", scopes)
    if m:
        name = m.group(1)
    m = re.search(r"onvif://www\.onvif\.org/hardware/(\S+)", scopes)
    if m:
        hardware = m.group(1)
    ips = set()
    for x in xaddrs:
        host = re.match(r"https?://([^/:]+)(?::(\d+))?", x)
        if host:
            ips.add((host.group(1), int(host.group(2) or 80)))
    return {"source_ip": source_ip, "xaddrs": xaddrs, "name": unquote(name),
            "hardware": unquote(hardware), "hosts": sorted(ips)}


def ws_discovery(timeout=3.0, interfaces=None):
    """Envía la sonda ONVIF por cada interfaz local y reúne respuestas."""
    found = {}
    local_ips = interfaces or [ip for ip, _ in local_networks()]
    socks = []
    for lip in local_ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lip))
            s.bind((lip, 0))
            s.setblocking(False)
            s.sendto(PROBE.format(mid=uuid.uuid4()).encode(), WS_ADDR)
            socks.append(s)
        except OSError:
            continue
    deadline = time.time() + timeout
    while socks and time.time() < deadline:
        ready, _, _ = select.select(socks, [], [], max(0.0, deadline - time.time()))
        for s in ready:
            try:
                data, addr = s.recvfrom(65535)
            except OSError:
                continue
            info = parse_probe_matches(data.decode("utf-8", "replace"), addr[0])
            for host, port in info["hosts"]:
                if _usable_host(host):
                    found[host] = {**info, "ip": host, "onvif_port": port}
    for s in socks:
        s.close()
    return found


def _usable_host(host):
    try:
        a = ipaddress.ip_address(host)
    except ValueError:
        return False
    if a.is_loopback:
        return allow_loopback()
    return a.is_private and not a.is_link_local


# ------------------------------------------------------------ escaneo de puertos
def warm_arp(hosts, wait=0.8):
    """Envía un datagrama UDP a cada host para que el sistema resuelva ARP antes del escaneo.

    Sin esto, los primeros SYN a equipos desconocidos pueden perderse (visto en pruebas
    con la Arenti en Wi-Fi) y el escaneo no los detecta.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setblocking(False)
    for h in hosts:
        try:
            s.sendto(b"\x00", (h, 9))
        except OSError:
            pass
    s.close()
    time.sleep(wait)


def port_scan(hosts, ports=None, timeout=0.6, workers=200):
    """Escaneo TCP concurrente. Devuelve {ip: [puertos abiertos]}."""
    ports = ports or SCAN_PORTS
    tasks = [(h, p) for h in hosts for p in ports]
    result = {}

    def check(t):
        host, port = t
        return t if tcp_open(host, port, timeout) else None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for hit in ex.map(check, tasks):
            if hit:
                result.setdefault(hit[0], []).append(hit[1])
    return result


HIK_SERVERS = re.compile(r"(app-webs|hikvision|dnvrs-webs|webs)", re.I)


def fingerprint(ip, open_ports):
    """Identifica ONVIF e ISAPI (Hikvision) sin credenciales.

    ISAPI solo se marca si el equipo responde 401 con autenticación Digest y un
    encabezado Server típico de Hikvision, o 200 con XML de DeviceInfo. Un router
    que pide login en cualquier ruta NO cuenta.
    """
    info = {"onvif_port": 0, "isapi": False, "server": ""}
    for p in ONVIF_PORTS:
        if p in open_ports and onvif_reachable(ip, p):
            info["onvif_port"] = p
            break
    for p in (80, 8080):
        if p in open_ports:
            st, server, www_auth, body = http_head_info(ip, p, "/ISAPI/System/deviceInfo")
            if server:
                info["server"] = server
            if (st == 401 and "digest" in www_auth.lower() and HIK_SERVERS.search(server)) or (st == 200 and "DeviceInfo" in body):
                info["isapi"] = True
                break
    return info


def discover(timeout=3.0, scan=True, ws=True, networks=None):
    """Descubre cámaras. Devuelve lista ordenada de dicts, sin credenciales."""
    nets = networks if networks is not None else local_networks()
    own = {ip for ip, _ in nets}
    devices = {}
    methods = {}

    if ws:
        for ip, info in ws_discovery(timeout).items():
            devices[ip] = {"ip": ip, "name": info["name"], "hardware": info["hardware"],
                           "onvif_port": info["onvif_port"], "open_ports": [], "isapi": False,
                           "server": "", "sources": ["ws-discovery"]}
        methods["ws_discovery"] = bool(devices)

    if scan:
        hosts = []
        for _, net in nets:
            hosts += [str(h) for h in net.hosts()][:MAX_HOSTS]
        hosts = sorted(set(hosts) - own)
        warm_arp(hosts)
        ports = port_scan(hosts)
        # Segunda pasada: solo los equipos sin ningún puerto abierto, con más margen.
        missing = [h for h in hosts if h not in ports]
        for ip, op in port_scan(missing, ports=(554, 8554, 8000), timeout=1.2, workers=200).items():
            ports[ip] = op
        with ThreadPoolExecutor(max_workers=32) as ex:
            fps = dict(zip(ports, ex.map(lambda ip: fingerprint(ip, ports[ip]), list(ports))))
        for ip, open_ports in ports.items():
            fp = fps[ip]
            video_ports = [p for p in open_ports if p in RTSP_PORTS]
            if not (video_ports or fp["onvif_port"] or fp["isapi"]):
                continue            # router, impresora, etc.
            d = devices.setdefault(ip, {"ip": ip, "name": "", "hardware": "", "onvif_port": 0,
                                        "open_ports": [], "isapi": False, "server": "",
                                        "sources": []})
            d["open_ports"] = sorted(open_ports)
            d["isapi"] = d["isapi"] or fp["isapi"]
            d["server"] = d["server"] or fp["server"]
            d["onvif_port"] = d["onvif_port"] or fp["onvif_port"]
            if "port-scan" not in d["sources"]:
                d["sources"].append("port-scan")
        methods["port_scan"] = True

    out = []
    for ip, d in devices.items():
        d["rtsp_port"] = next((p for p in d["open_ports"] if p in RTSP_PORTS), 0)
        d["brand_hint"] = "hikvision" if d["isapi"] else ""
        if d["onvif_port"] and d["rtsp_port"]:
            d["state"] = "onvif_rtsp"
        elif d["onvif_port"]:
            d["state"] = "onvif"
        elif d["rtsp_port"]:
            d["state"] = "rtsp"
        else:
            d["state"] = "isapi" if d["isapi"] else "unknown"
        out.append(d)
    out.sort(key=lambda d: tuple(int(x) for x in d["ip"].split(".")))
    return {"devices": out, "networks": [str(n) for _, n in nets], "methods": methods}
