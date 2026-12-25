# Servitecsa – IA sobre cámaras Hikvision

## Hoja de ruta por fases

| Fase | Objetivo | Resultado |
|---|---|---|
| **1. Viabilidad de conexión** | Confirmar que las cámaras/NVR existentes pueden entregar video y eventos a una plataforma de IA | Informe de compatibilidad por sitio + decisión de arquitectura |
| 2. Piloto (1–2 sitios) | Un caso de uso: conteo de personas + mapa de calor (el más simple y común a los 4 verticales) | Métricas reales, precisión medida |
| 3. Casos de uso por vertical | Asistencia facial, filas, ANPR, mesas, prevención de pérdidas | Módulos por vertical |
| 4. Integración | POS/ERP, auditoría factura+video, app gerencial multisitio, central 24/7 | Producto comercial |
| 5. Escala | Despliegue multisitio, monitoreo, soporte | Operación |

## Fase 1 – Qué hay que responder

1. **¿Podemos sacar el video?** RTSP por `rtsp://usuario:clave@IP:554/Streaming/Channels/101` (101 = canal 1 stream principal, 102 = sub-stream). Requiere puerto 554 alcanzable y usuario con permiso de "reproducción remota".
2. **¿Podemos sacar eventos/metadatos?** ISAPI (HTTP, Digest) y su flujo de alertas `/ISAPI/Event/notification/alertStream`. Útil si la cámara ya hace analítica en el borde (línea cruzada, intrusión, conteo, rostro).
3. **¿El video es utilizable para IA?** Resolución mínima ≥1080p (≥4MP para placas/rostros), H.264/H.265, ≥10–15 fps, buena iluminación, ángulo adecuado por caso de uso.
4. **¿Dónde corre la IA?** Decidir entre:
   - **Edge (servidor/mini-PC en el local)**: baja latencia, poco ancho de banda, mejor privacidad. Recomendado para reconocimiento facial y ANPR.
   - **Nube**: más simple de operar, pero consume subida (≈1–4 Mbps por cámara a sub-stream; mucho más en main).
   - **Híbrido** (edge extrae eventos, nube agrega y muestra): recomendado como arquitectura objetivo.
5. **¿Qué tan bien está la red?** Ancho de banda de subida del local, VLAN/segmentación, acceso a las cámaras sin exponerlas a Internet (VPN/túnel saliente; **nunca** abrir puertos de cámaras al público).
6. **Legal y privacidad**: consentimiento y aviso para reconocimiento facial (clientes y personal), retención de datos, ley de protección de datos del país. Definir antes del piloto.

## Qué puede bloquear la viabilidad

- Firmware antiguo sin ISAPI o con RTSP deshabilitado.
- Cámaras analógicas (HDTVI/CVI) detrás de un DVR: el video sale por el DVR, con menor resolución y sin analítica en el borde.
- NVR con canales PoE internos: la cámara puede no ser alcanzable directamente; se extrae el video del NVR (`/Streaming/Channels/<n>01`).
- Límite de conexiones RTSP simultáneas en NVR/cámara (típico 6–20); la IA se suma a las existentes.
- Credenciales desconocidas, cuentas bloqueadas por intentos fallidos, redes sin acceso remoto.
- Cámara mal ubicada (contraluz, ángulo cenital para rostros, distancia para placas).
- Carga de CPU de la cámara si se abren varios streams en main.

## Procedimiento

1. **Inventario**: llenar `inventario_ejemplo.csv` (sitio, IP, tipo, usuario) para una muestra representativa: 1 sitio por vertical (restaurante, farmacia, gasolinera, MiPyme) y todos los modelos/firmware distintos.
2. **Cuenta de auditoría**: crear en cada NVR/cámara un usuario de solo lectura/operador dedicado (no usar `admin`).
3. **Auditoría automática** desde un equipo en la misma red del sitio:
   ```bash
   python3 audit_camaras.py inventario.csv resultado.csv
   ```
   Reporta: puertos HTTP/RTSP, modelo, firmware, serie, nº de canales, códec y resolución, y prueba real de lectura de video RTSP (necesita `ffprobe`).
4. **Revisión en sitio** de lo que el script no ve: ángulos, iluminación, ancho de banda de subida, hardware disponible para edge.
5. **Prueba de concepto técnica (1 cámara por sitio)**: leer el stream con un detector de personas (p. ej. YOLO) por 24–48 h y medir FPS sostenidos, CPU y estabilidad de la conexión.
6. **Informe**: semáforo por cámara (Verde = listo, Amarillo = requiere ajuste/firmware, Rojo = reemplazar) y recomendación de arquitectura edge/nube/híbrida con costo de hardware estimado.

## Criterios de salida de Fase 1

- ≥80 % de las cámaras de la muestra en verde/amarillo.
- Un stream estable por 24 h sin cortes en cada vertical.
- Arquitectura y ubicación del procesamiento decididas.
- Postura legal sobre reconocimiento facial definida.
- Lista de cámaras/ubicaciones a corregir o reemplazar con costo.

## Opciones de plataforma a evaluar

- **Analítica nativa Hikvision** (AcuSense, DeepinView, conteo, Hik-Partner Pro / HikCentral): rápido, ya licenciado en muchas cámaras; limitado en personalización y vertical-específico.
- **IA propia sobre RTSP/ISAPI** (Python + modelos abiertos + servidor GPU/Jetson): máxima flexibilidad para los módulos de los videos (mesas, filas, stock bajo, ANPR); mayor desarrollo.
- **Híbrido recomendado**: usar eventos nativos donde existan (conteo, intrusión) y IA propia para lo diferencial.

## Datos que necesito de ustedes para avanzar

- Modelos de cámaras y NVR/DVR instalados (y cuántos sitios por vertical).
- Versiones de firmware si las conocen.
- ¿Acceso remoto actual? (Hik-Connect, VPN, IP pública).
- ¿Hay servidor/PC en cada local o solo el NVR?
- País (para el marco legal de datos biométricos).
