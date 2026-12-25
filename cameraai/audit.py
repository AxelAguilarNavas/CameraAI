"""Auditoría de viabilidad multimarca (usada por la consola y por el backend web)."""
import csv
import sys

from .netutil import build_rtsp, mask_url, url_path
from .probe import (find, findall, isapi_get, onvif_probe, probe_rtsp_full,
                    tcp_open, with_credentials)


def audit_isapi(res, ip, hport, user, pwd, tipo, notas):
    st, txt = isapi_get(ip, hport, user, pwd, "/ISAPI/System/deviceInfo")
    res["isapi"] = st
    if st == 200:
        res["modelo"] = res["modelo"] or find(txt, "model")
        res["firmware"] = res["firmware"] or find(txt, "firmwareVersion")
        res["serie"] = res["serie"] or find(txt, "serialNumber")
    elif st == 401:
        notas.append("ISAPI: credenciales rechazadas (o cuenta bloqueada)")
        return
    elif st in (403, 404):
        notas.append("ISAPI no disponible (¿firmware antiguo?)")
        return
    else:
        return
    st2, txt2 = isapi_get(ip, hport, user, pwd, "/ISAPI/Streaming/channels")
    if st2 == 200:
        res["canales_video"] = len(findall(txt2, "id"))
        res["codec_main"] = find(txt2, "videoCodecType")
        w, h = find(txt2, "videoResolutionWidth"), find(txt2, "videoResolutionHeight")
        res["resolucion_main"] = f"{w}x{h}" if w else ""
    if tipo == "nvr":
        st3, txt3 = isapi_get(ip, hport, user, pwd, "/ISAPI/ContentMgmt/InputProxy/channels")
        if st3 == 200:
            res["canales_nvr"] = len(findall(txt3, "id"))


def audit_onvif(res, ip, oport, user, pwd, notas):
    """Devuelve (URL RTSP descubierta por ONVIF o '', resultado ONVIF completo)."""
    p = onvif_probe(ip, oport, user, pwd)
    if not p["reachable"]:
        res["onvif"] = "NO"
        notas.append("ONVIF no responde")
        return "", p
    res["onvif"] = "SI"
    if p["error"] == "auth":
        res["onvif"] = "SI (credenciales rechazadas)"
        notas.append("ONVIF: autenticación fallida (¿ONVIF requiere usuario propio?)")
        return "", p
    res["modelo"] = p["model"]
    res["firmware"] = p["firmware"]
    res["serie"] = p["serial"]
    profiles = p["profiles"]
    res["canales_video"] = res["canales_video"] or len(profiles)
    if not profiles:
        return "", p
    first = profiles[0]
    if first["encoding"] and not res["codec_main"]:
        res["codec_main"] = first["encoding"]
    if first["width"] and not res["resolucion_main"]:
        res["resolucion_main"] = f'{first["width"]}x{first["height"]}'
    return first["uri"], p


def audit(row):
    ip = row["ip"].strip()
    marca = (row.get("marca") or "hikvision").strip().lower()
    tipo = (row.get("tipo") or "camara").strip().lower()
    hport = (row.get("puerto_http") or "80").strip()
    rport = (row.get("puerto_rtsp") or "554").strip()
    oport = (row.get("puerto_onvif") or hport).strip()
    user, pwd = row["usuario"], row["clave"]
    url_tpl = (row.get("rtsp_url") or "").strip()
    res = {
        "sitio": row.get("sitio", ""), "nombre": row.get("nombre", ""),
        "ip": ip, "marca": marca, "tipo": tipo,
        "http_abierto": tcp_open(ip, hport), "rtsp_abierto": tcp_open(ip, rport),
        "onvif": "", "isapi": "", "modelo": "", "firmware": "", "serie": "",
        "canales_video": "", "canales_nvr": "", "codec_main": "",
        "resolucion_main": "", "url_rtsp_usada": "", "rtsp_prueba": "",
        "veredicto": "", "notas": "",
        # Claves privadas (empiezan con "_"): no se escriben en el CSV.
        "_onvif": None, "_rtsp_path": "", "_video": None, "_audio": None,
    }
    notas = []
    if not res["http_abierto"] and not res["rtsp_abierto"]:
        notas.append("sin respuesta en HTTP ni RTSP (red, IP o firewall)")
        res.update(veredicto="ROJO", notas="; ".join(notas))
        return res

    from urllib.parse import quote
    rtsp_url = (url_tpl.replace("{user}", quote(user, safe="")).replace("{pass}", quote(pwd, safe=""))
                .replace("{ip}", ip).replace("{port}", str(rport))) if url_tpl else ""
    if res["http_abierto"]:
        if marca == "hikvision":
            audit_isapi(res, ip, hport, user, pwd, tipo, notas)
        onvif_uri, onvif = audit_onvif(res, ip, oport, user, pwd, notas)
        res["_onvif"] = onvif
        if not rtsp_url and onvif_uri:
            rtsp_url = with_credentials(onvif_uri, user, pwd)
    if not rtsp_url and marca == "hikvision":
        rtsp_url = build_rtsp(user, pwd, ip, rport, "/Streaming/Channels/101")
    if not rtsp_url:
        notas.append("sin URL RTSP: indíquela en 'rtsp_url' (ver manual del modelo)")

    if rtsp_url and res["rtsp_abierto"]:
        res["url_rtsp_usada"] = mask_url(rtsp_url)
        res["_rtsp_path"] = url_path(rtsp_url)
        full = probe_rtsp_full(rtsp_url)
        estado = full["state"]
        res["rtsp_prueba"] = estado
        res["_video"], res["_audio"] = full["video"], full["audio"]
        if full["video"]:
            v = full["video"]
            if not res["codec_main"]:
                res["codec_main"] = v["codec"]
            if not res["resolucion_main"]:
                res["resolucion_main"] = f'{v["width"]}x{v["height"]}@{v["fps"]}'
        if estado == "FALLA" and full["error"]:
            notas.append(f"RTSP: {mask_url(full['error'])}")
    elif not res["rtsp_abierto"]:
        notas.append("puerto RTSP cerrado")

    if res["rtsp_prueba"] == "OK":
        res["veredicto"] = "VERDE"
    elif res["rtsp_prueba"] == "ffprobe no instalado":
        res["veredicto"] = "REVISAR (instale ffprobe)"
    elif res["onvif"].startswith("SI") or res["isapi"] == 200 or res["rtsp_abierto"]:
        res["veredicto"] = "AMARILLO"
    else:
        res["veredicto"] = "ROJO"
    res["notas"] = "; ".join(notas)
    return res


def public_fields(res):
    return {k: v for k, v in res.items() if not k.startswith("_")}


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    with open(argv[1], newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    results = []
    for r in rows:
        print(f"Auditando {r.get('sitio','')} / {r.get('nombre','')} ({r['ip']}) ...")
        results.append(public_fields(audit(r)))
    if results:
        with open(argv[2], "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
            w.writeheader()
            w.writerows(results)
    ok = sum(1 for r in results if r["veredicto"] == "VERDE")
    print(f"\nListo: {ok}/{len(results)} en VERDE (video RTSP accesible). Reporte: {argv[2]}")
