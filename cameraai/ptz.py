"""Control PTZ por ONVIF (movimiento continuo y parada).

Estado: implementado, SIN verificar en hardware real (la única cámara de
pruebas, Arenti O3, es fija). Verificado solo contra un servidor ONVIF simulado.
"""
from .probe import onvif_call, _xml_escape

NS_PTZ = "http://www.onvif.org/ver20/ptz/wsdl"
NS_SCHEMA = "http://www.onvif.org/ver10/schema"


def _clamp(v):
    return max(-1.0, min(1.0, float(v)))


def ptz_move(ip, oport, ptz_path, profile, user, pwd, pan=0.0, tilt=0.0, zoom=0.0):
    body = (
        f'<ContinuousMove xmlns="{NS_PTZ}"><ProfileToken>{_xml_escape(profile)}</ProfileToken>'
        f'<Velocity><PanTilt x="{_clamp(pan)}" y="{_clamp(tilt)}" xmlns="{NS_SCHEMA}"/>'
        f'<Zoom x="{_clamp(zoom)}" xmlns="{NS_SCHEMA}"/></Velocity></ContinuousMove>')
    st, _ = onvif_call(f"http://{ip}:{oport}{ptz_path}", body, user, pwd)
    return st == 200


def ptz_stop(ip, oport, ptz_path, profile, user, pwd):
    body = (f'<Stop xmlns="{NS_PTZ}"><ProfileToken>{_xml_escape(profile)}</ProfileToken>'
            "<PanTilt>true</PanTilt><Zoom>true</Zoom></Stop>")
    st, _ = onvif_call(f"http://{ip}:{oport}{ptz_path}", body, user, pwd)
    return st == 200
