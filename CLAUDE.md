# CameraAI — Servitecsa

Proyecto para añadir inteligencia artificial a las cámaras de seguridad que ya
tienen los establecimientos de los clientes de Servitecsa (principalmente
Hikvision, pero el diseño es multimarca vía RTSP/ONVIF).

## Verticales objetivo
Restaurantes, farmacias, gasolineras y MiPymes. Funcionalidades de referencia:
`/Users/axelaguilar/Downloads/an_lisis_de_videos_soluciones_servitecsa.md`
(conteo, mapas de calor, filas, asistencia facial, ANPR, mesas, prevención de
pérdidas, auditoría factura+video, app gerencial multisitio).

## Fases (roadmap)
1. **Viabilidad de conexión** (fase actual) — ver `FASE1_viabilidad.md`
2. Piloto en 1–2 sitios (conteo de personas + mapa de calor)
3. Casos de uso por vertical
4. Integración (POS/ERP, auditoría factura+video, app gerencial, central 24/7)
5. Escala

## Stack (implementado; pendiente de veredicto formal del Arquitecto, T-008)
- Python 3.12 (venv `.venv`), backend FastAPI, frontend web sin dependencias (`cameraai/web`).
- Gateway go2rtc v1.11.0 (RTSP → WebRTC/JPEG/re-emisión RTSP local), ffmpeg/ffprobe.
- IA: YOLOX (Apache-2.0) vía ONNX Runtime (CoreML/CUDA/DirectML/OpenVINO/CPU) + OpenCV.
- Video: RTSP. Metadatos: ONVIF (todas las marcas) e ISAPI (solo Hikvision). SQLite + cifrado Fernet.
- Comandos y arquitectura: ver `README.md`; plan y decisiones: `PLAN_VISOR_WEB.md`.

## Estado real (verificado)
- `audit_camaras.py` (envoltorio de `cameraai/audit.py`) audita cámaras/NVR multimarca.
- Probado en hardware real: Xiaomi C200 → ROJO; Arenti O3 con ONVIF/RTSP activado → VERDE (H.264 2560x1440) y descubierta por la app en la red (192.168.3.71, ONVIF:8000, RTSP:8554).
- Probado con cámara simulada: WebRTC con video y audio (AAC→Opus), rejilla, reconexión, captura, conteo de personas con IA en el visor.
- **No probado:** visor con la Arenti real (necesita usuario/clave introducidos por el usuario en la app), Hikvision real, PTZ en hardware, Linux/Windows, Docker.
- 45 pruebas automáticas (`python -m pytest tests -q`).

## Estándares (aplican a todos los agentes)
Atomicidad, reutilización, seguridad y verificación con evidencia — ver
`.claude/agents/README.md`. Reglas específicas de este proyecto:

- **Credenciales**: usuarios/claves de cámaras nunca se versionan ni se muestran
  en chat, logs ni reportes (las URL RTSP se enmascaran como `rtsp://***@...`).
  Los CSV con claves (`inventario.csv`) se borran tras usarse.
- **Cuentas de auditoría**: siempre usuario de solo lectura, nunca `admin`.
- **Solo lectura por defecto**: las herramientas de Fase 1 no cambian la
  configuración de las cámaras.
- **Red**: las cámaras no se exponen a Internet; acceso por red local, VPN o
  túnel saliente.
- **Datos biométricos** (rostros, placas): requieren consentimiento, aviso,
  minimización y retención definida según la ley del país del cliente. Nada de
  reconocimiento facial en producción sin decisión legal documentada.
- **Edad y género (T-035)**: es una estimación aproximada y anónima (no identifica a nadie),
  opcional y apagada por defecto en cada cámara. No guarda imágenes, rostros ni vectores;
  en la base solo quedan conteos agregados por rango. Activarla en un cliente exige aviso,
  base legal y consentimiento según su país (T-005 sigue abierta). No hay reconocimiento facial.
  Por zona también puede activarse sexo/edad y guardar historial (T-038): se guardan solo promedios
  de ocupación por categoría (sin datos por persona), 14 días; cada activación pide confirmar aviso/consentimiento.
- **Palabras en el audio (T-039, POC)**: opt-in y apagado por defecto por cámara. El audio se procesa en memoria
  y se descarta; NO se guarda audio ni transcripción (la base solo guarda evento: hora, palabra de la lista,
  categoría). No identifica a quien habla. Activarlo exige aviso, base legal y consentimiento según el país
  (grabación/interceptación de conversaciones, privacidad laboral; T-005 abierta). La UI pide confirmación.
- **Envío al servidor (T-043)**: solo agregados anónimos (conteos, historial por zona, mapa de calor); nunca imágenes, audio ni texto libre. La API Key es un secreto (cifrada, nunca en repo, logs, UI ni chat). Las palabras detectadas solo se envían si el cliente lo autorizó (interruptor apagado por defecto, con confirmación). HTTPS por defecto. Ver `docs/ENVIO_AL_SERVIDOR.md`.
- **Sin firmware modificado** en cámaras de clientes.
- **Audio**: solo en vivo; nunca se graba ni se guarda. La IA no guarda video ni imágenes.
- **Descubrimiento**: solo en redes privadas propias y con autorización de TI del cliente.

## Fuentes de verdad
- Este archivo, `FASE1_viabilidad.md`, `TASKS.md` (tablero) y `docs/` (docs vivas).
- `ARQUITECTURA.md` aún no existe: tarea T-002/T-008 del Arquitecto (ver `TASKS.md`).
