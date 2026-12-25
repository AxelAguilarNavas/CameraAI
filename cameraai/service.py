"""Alta de cámaras: prueba de conexión (reutiliza la auditoría) y extracción de metadatos."""
from .audit import audit, public_fields
from .netutil import build_rtsp, url_path, validate_camera_ip, validate_port

BRANDS = ("hikvision", "generica")
KINDS = ("camara", "nvr")


def _sub_from_main(main_path: str) -> str:
    # Convención Hikvision y de muchas cámaras compatibles: canal X01 = principal, X02 = secundario.
    if main_path.endswith("01") and "/Streaming/Channels/" in main_path:
        return main_path[:-2] + "02"
    return main_path


def describe_camera(ip, brand, kind, http_port, rtsp_port, onvif_port, user, pwd, rtsp_tpl=""):
    """Valida entradas, prueba la cámara y devuelve las columnas listas para guardar.

    Lanza ValueError si los datos no son válidos. Solo lectura sobre la cámara.
    """
    ip = validate_camera_ip(ip)
    brand = (brand or "hikvision").lower()
    kind = (kind or "camara").lower()
    if brand not in BRANDS or kind not in KINDS:
        raise ValueError("Marca o tipo no válido")
    http_port = validate_port(http_port, 80)
    rtsp_port = validate_port(rtsp_port, 554)
    onvif_port = validate_port(onvif_port, http_port)
    if rtsp_tpl and not rtsp_tpl.startswith("rtsp://"):
        raise ValueError("La plantilla RTSP debe empezar con rtsp://")

    res = audit({
        "ip": ip, "marca": brand, "tipo": kind, "puerto_http": str(http_port),
        "puerto_rtsp": str(rtsp_port), "puerto_onvif": str(onvif_port),
        "usuario": user, "clave": pwd, "rtsp_url": rtsp_tpl,
    })
    onvif = res.get("_onvif") or {}
    profiles = onvif.get("profiles") or []
    video, audio = res.get("_video") or {}, res.get("_audio") or {}

    main_path = res["_rtsp_path"]
    sub_path = ""
    if not rtsp_tpl and profiles and profiles[0].get("uri"):
        main_path = url_path(profiles[0]["uri"])
        if len(profiles) > 1 and profiles[1].get("uri"):
            sub_path = url_path(profiles[1]["uri"])
    if not main_path and brand == "hikvision":
        main_path = "/Streaming/Channels/101"
    sub_path = sub_path or _sub_from_main(main_path)

    ptz_profile = next((p["token"] for p in profiles if p.get("has_ptz")), "")
    return {
        "columns": {
            "ip": ip, "brand": brand, "kind": kind, "http_port": http_port,
            "rtsp_port": rtsp_port, "onvif_port": onvif_port, "main_path": main_path,
            "sub_path": sub_path, "audio_codec": audio.get("codec", ""),
            "video_codec": video.get("codec", ""), "width": video.get("width", 0),
            "height": video.get("height", 0),
            "ptz_path": onvif.get("ptz_path", "") if ptz_profile else "",
            "ptz_profile": ptz_profile, "verdict": res["veredicto"],
            "model": res["modelo"], "notes": res["notas"],
        },
        "audit": public_fields(res),
    }


def source_url(cam: dict, user: str, pwd: str, quality: str) -> str:
    path = cam["sub_path"] if quality == "sub" and cam["sub_path"] else cam["main_path"]
    return build_rtsp(user, pwd, cam["ip"], cam["rtsp_port"], path)
