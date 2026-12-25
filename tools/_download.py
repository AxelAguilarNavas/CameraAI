"""Descarga con respaldo: urllib y, si el certificado no se valida, curl (usa el llavero de macOS).

Las redes con inspección TLS (proxy corporativo) suelen fallar en Python pero no en curl.
Es seguro porque cada llamador verifica SHA-256 del contenido antes de usarlo.
"""
import ssl
import subprocess
import urllib.error
import urllib.request


def fetch(url, timeout=180, headers=None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "CameraAI-installer"})
    try:
        return urllib.request.urlopen(req, timeout=timeout).read()
    except (ssl.SSLError, urllib.error.URLError) as e:
        reason = getattr(e, "reason", e)
        if not isinstance(reason, ssl.SSLError):
            raise
    print("  (certificado no validado por Python; reintentando con curl)", flush=True)
    r = subprocess.run(["curl", "-fsSL", "--max-time", str(timeout), "-A", "CameraAI-installer", url],
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl falló ({r.returncode}) al descargar {url}")
    return r.stdout
