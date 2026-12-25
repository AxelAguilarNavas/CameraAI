#!/usr/bin/env python3
"""Auditoría de viabilidad (Fase 1) multimarca para cámaras y NVR.

Uso:
    python3 audit_camaras.py inventario.csv resultado.csv

inventario.csv (con encabezado):
    sitio,nombre,ip,marca,tipo,puerto_http,puerto_rtsp,puerto_onvif,usuario,clave,rtsp_url

  marca       hikvision | generica      (por defecto hikvision)
  tipo        camara | nvr              (por defecto camara)
  puerto_*    opcionales (80 / 554 / igual al HTTP)
  rtsp_url    opcional. Plantilla con {user} {pass} {ip} {port}, ej.:
              rtsp://{user}:{pass}@{ip}:{port}/stream1
              Si se omite: Hikvision usa /Streaming/Channels/101; otras marcas
              intentan descubrir la URL por ONVIF.

Pruebas por equipo (solo lectura, no cambia configuración):
  1. Puertos TCP (HTTP, RTSP).
  2. ONVIF (todas las marcas): disponibilidad, info del dispositivo y URL RTSP.
  3. ISAPI (solo Hikvision): modelo, firmware, canales, códec y resolución.
  4. Lectura real de video por RTSP con ffprobe (opcional si está instalado).

Use un usuario de solo lectura creado para la auditoría. La lógica vive en el
paquete `cameraai` (módulos compartidos con el visor web).
"""
import sys

from cameraai.audit import main

if __name__ == "__main__":
    main(sys.argv)
