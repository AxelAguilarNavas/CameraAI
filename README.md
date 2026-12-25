# CameraAI — Servitecsa

Visor web **local** que descubre las cámaras de la red, muestra su video y audio en el navegador y añade
**IA local** (sin nube): conteo de personas, zonas, mapa de calor, estimación opcional de edad y sexo y detección
opcional de palabras en el audio. Pensado para las cámaras que ya tienen los clientes de Servitecsa
(Hikvision y cualquier cámara ONVIF/RTSP): restaurantes, farmacias, gasolineras y MiPymes.

> Estado: **POC funcional** (ver `TASKS.md`). Probado con una Arenti O3 y con cámara simulada; Hikvision real, Linux,
> Windows y Docker están sin probar.

## Qué hace
- **Descubre** cámaras en la red (ONVIF/WS-Discovery y escaneo) y las **audita** (solo lectura).
- **Video y audio en vivo** por WebRTC, rejilla 1, 2×2, 3×2 y 3×3, pantalla completa, captura y PTZ (si la cámara lo tiene).
- **Conteo de personas** (YOLOX + ONNX Runtime) con recuadros en la imagen.
- **Configuración de zonas:** dibujar zonas de conteo o de exclusión, con color propio, y elegir qué medir en cada una
  (personas, sexo, edad) y cada cuánto guardar su historial (10 s a 10 min), con desglose, gráfico y CSV.
- **Mapa de calor** de presencia (15 min a 16 h).
- **Envío de resúmenes a CameraAI Server** (opcional): servidor y API Key en Configuración; solo conteos, historial por zona, mapa de calor y, si se autoriza, palabras; nunca imágenes ni audio (`docs/ENVIO_AL_SERVIDOR.md`).
- **Edad y sexo aproximados** (opcional, apagado por defecto) y **palabras en el audio** (POC, opcional, apagado por defecto).

## Instalación en macOS (Apple Silicon) con icono en el Launchpad
```bash
git clone <URL-del-repositorio> CameraAI && cd CameraAI
./instalar.command          # o doble clic en instalar.command
```
El instalador crea el entorno Python, descarga go2rtc y los modelos (SHA-256 verificado) y crea **CameraAI.app**
(con el logo y el nombre) en `~/Applications`, visible en el Launchpad y en Spotlight. Al abrirla inicia los
servicios en segundo plano (si no estaban) y abre <http://127.0.0.1:8080>.

- Sin requisitos previos (solo internet): si falta Python 3.10+ descarga `uv` y con él Python 3.12; si falta ffmpeg/ffprobe, baja binarios estáticos a `tools/bin/` (SHA-256 verificado, pide confirmación).
- Es repetible: para **actualizar**, `git pull && ./instalar.command`.
- **Detener:** `./packaging/detener.sh` · **Quitar el icono:** `./desinstalar.command` (no borra sus datos).
- macOS pedirá el permiso de «Red local» al buscar cámaras; acéptelo.
- Para que un agente de IA haga la instalación: `INSTALACION_AGENTE.md`.

### Instalación manual (macOS / Linux / Windows)
Requisitos: Python 3.10+, `ffmpeg` y `ffprobe` en el PATH.
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python tools/fetch_go2rtc.py                # gateway go2rtc para este sistema
python tools/fetch_models.py                # modelos YOLOX (SHA-256 verificado)
python tools/fetch_models.py demografia     # opcional: edad y sexo aproximados
python tools/fetch_models.py rostros         # opcional: alta de empleados y reconocimiento en cámara (~40 MB); ver docs/EMPLEADOS.md y docs/RECONOCIMIENTO.md
python tools/fetch_models.py voz            # opcional: palabras en el audio (~40 MB)
python -m cameraai doctor                   # diagnóstico: hardware, red, herramientas
python -m cameraai run                      # inicia y abre el portal http://127.0.0.1:8080 en el navegador
python -m cameraai run --no-browser         # sin abrir el navegador (también: CAMERAAI_NO_BROWSER=1)
```

## Primeros pasos
1. La primera vez cree el usuario administrador (contraseña de 10+ caracteres).
2. Pulse **Seleccionar cámara** → **+ Agregar** → **Buscar cámaras en la red**, elija una y escriba su usuario y clave
   (de **solo lectura**; nunca `admin`) → *Probar y guardar*.
3. Con el menú ⋯ de cada cámara: detener, audio, calidad, **IA: conteo**, **Configuración de zonas**, mapa de calor, captura y
   pantalla completa (pase el cursor sobre cada opción para ver qué hace). El botón **(i)** abre el panel del agente de IA.

## Requisitos de la cámara
- ONVIF y RTSP **activados** (muchas cámaras de consumo los traen apagados) y un **usuario de solo lectura**.
- Video H.264 (H.265 se transcodifica si hace falta). El audio AAC se convierte a Opus automáticamente.
- La red no debe tener «aislamiento de clientes» (si lo tiene, nada podrá descubrirse).

## Privacidad y seguridad
- Las credenciales de cámaras se cifran en reposo (Fernet) y **nunca** llegan al navegador.
- La IA **no guarda video, imágenes ni audio** y **no hace reconocimiento facial**. Solo se guardan números.
- **Edad y sexo** y **palabras en el audio** son opcionales, anónimos y están **apagados por defecto**; no guardan imágenes,
  rostros ni transcripciones. Activarlos en un cliente exige aviso, base legal y consentimiento según su país.
- Escucha solo en `127.0.0.1`. `--host 0.0.0.0` abre la app a la red local (no usa HTTPS). Las cámaras no deben exponerse a Internet.

## Arquitectura
```
Navegador ──▶ Backend FastAPI (login, registro cifrado, descubrimiento, PTZ) ──▶ go2rtc (solo 127.0.0.1) ◀── RTSP ── Cámaras
                                                                                  └─▶ re-emisión RTSP local ──▶ IA (YOLOX, edad/sexo) y voz (Vosk)
```
Stack: Python 3.12, FastAPI, SQLite + Fernet, go2rtc, ffmpeg, ONNX Runtime y OpenCV; interfaz web sin dependencias (`cameraai/web`).

## Desarrollo y pruebas
```bash
python -m pytest tests -q                   # pruebas automáticas
./reiniciar.sh                              # reinicia el servidor con --reload (se actualiza al guardar un .py)
# Solo puede haber una instancia por carpeta de datos: un segundo arranque avisa y no inicia otra.
python tools/fake_camera.py                 # cámara RTSP simulada, sin hardware
python tools/benchmark.py                   # rendimiento de la IA en este equipo
python -m cameraai discover | audit inventario.csv salida.csv | create-user NOMBRE
```
Más contexto: `PLAN_VISOR_WEB.md` (plan y decisiones), `CLAUDE.md` (reglas del proyecto), `TASKS.md` (tablero) y
`models/NOTICE.md` (licencias de los modelos de terceros).
