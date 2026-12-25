# CameraAI — Servitecsa

Visor web local que **descubre** las cámaras de la red, muestra su **video y audio** en el navegador y cuenta **personas con IA local**. Estado: POC funcional (ver `TASKS.md`).

## Instalación en macOS con icono en el Launchpad (recomendada)

```bash
git clone <URL-del-repositorio> CameraAI && cd CameraAI
./instalar.command        # o doble clic en instalar.command
```
Crea el entorno Python, descarga go2rtc y los modelos (SHA-256 verificado) y crea **CameraAI.app** (con el logo y el nombre) en `~/Applications`: aparece en el Launchpad y en Spotlight. Al abrirla inicia el servidor en segundo plano (si no estaba) y abre `http://127.0.0.1:8080`. Requiere Apple Silicon, Python 3.10+ y ffmpeg (si falta y hay Homebrew, el instalador ofrece instalarlos). Es repetible: para **actualizar**, `git pull && ./instalar.command`. Para **detener**: `./packaging/detener.sh`. Para **quitar** el icono: `./desinstalar.command` (no borra sus datos). La app está firmada ad-hoc y se crea en la propia Mac, así que no muestra la advertencia de «desarrollador no identificado»; macOS pedirá el permiso de «Red local» al buscar cámaras. El icono se regenera con `python tools/make_icon.py` a partir de `packaging/logo.png`.

## Instalación manual (macOS / Linux / Windows)

Requisitos: Python 3.10+, `ffmpeg` y `ffprobe` en el PATH.

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python tools/fetch_go2rtc.py        # descarga el gateway go2rtc para este sistema
python tools/fetch_models.py        # descarga los modelos YOLOX (verifica SHA-256)
python tools/fetch_models.py demografia   # opcional: edad/género aproximados (YuNet + age-gender, ver models/NOTICE.md)
python -m cameraai doctor           # diagnóstico: hardware, red, herramientas
```

## Uso

```bash
python -m cameraai run              # abre http://127.0.0.1:8080
```

1. La primera vez crea el usuario administrador en la página (contraseña de 10+ caracteres).
2. **Buscar cámaras** → elija una → **Agregar** → escriba usuario y clave (solo lectura) → *Probar y guardar*.
3. Haga clic en la cámara en la lista para verla. Controles: detener/reproducir, silencio y volumen, calidad principal/secundaria, captura, pantalla completa, rejilla (1, 2×2, 3×2, 3×3), **IA: conteo** y PTZ (solo si la cámara lo tiene).
4. **Exportar informe** (en la ventana de búsqueda) genera un CSV sin claves, útil para reuniones de ventas.

Zonas y mapa de calor: en el menú ⋯ de cada cámara, «Zonas de conteo» permite dibujar polígonos «Contar aquí» o «No contar aquí» (se mide por la posición de los pies; «No contar» tiene prioridad) y «Mapa de calor» superpone la presencia acumulada (15 min a 7 días). El botón (i) muestra el conteo por zona. Solo se guardan números por celda, nunca imágenes. Solo para cámaras fijas: si se mueve la cámara, hay que redibujar las zonas.

**Configuración de zonas:** cada zona de conteo elige qué medir (personas siempre; sexo y edad opcionales y aproximados) y si guarda historial, con un deslizador de 10 s a 10 min. El panel (i) muestra el desglose en vivo, un gráfico por zona y un resumen del periodo (promedio, pico, mínimo, sexo × edad) y permite exportarlo a CSV. Los registros se conservan 14 días; son promedios de ocupación por categoría, sin datos por persona. Pase el cursor sobre cada opción del menú ⋯ para ver qué hace.

**Palabras en el audio (POC, opcional):** detecta palabras mal sonantes (lista básica) o específicas en el audio en vivo, con reconocimiento local (Vosk, Apache-2.0). Instalar: `pip install vosk` y `python tools/fetch_models.py voz` (≈40 MB). Se activa por cámara en el panel (i) → «Palabras en el audio». No se graba audio ni se guarda lo que se dice: solo el evento (hora y palabra de la lista), 14 días, con exportación CSV. Requiere aviso y consentimiento según la ley local. Precisión limitada con ruido y micrófonos de cámara.

Desarrollo: `python -m cameraai run --reload` reinicia el servidor y la IA al cambiar un `.py` de `cameraai/` (los archivos de `cameraai/web/` solo requieren recargar el navegador). No es para producción.

Otros comandos: `python -m cameraai discover`, `python -m cameraai audit inventario.csv salida.csv` (auditoría por lotes, mismo motor), `python -m cameraai create-user NOMBRE`, `python tools/benchmark.py` (rendimiento de la IA en este equipo) y `python tools/fake_camera.py` (cámara RTSP simulada para pruebas sin hardware).

## Requisitos de la cámara
- ONVIF y RTSP **activados** (muchas cámaras de consumo los traen apagados; ver su app) y un **usuario de solo lectura**.
- Video H.264 (H.265 se transcodifica si hace falta). Audio AAC se convierte a Opus automáticamente.
- La red no debe tener «aislamiento de clientes» (si lo tiene, nada podrá descubrirse).

## Arquitectura

```
Navegador ──▶ Backend FastAPI (login, registro cifrado, descubrimiento, PTZ) ──▶ go2rtc (solo 127.0.0.1) ◀── RTSP ── Cámaras
                                                                                  └─▶ re-emisión RTSP local ──▶ Proceso de IA (YOLOX + ONNX Runtime)
```

- Las credenciales de cámaras se cifran en reposo (Fernet) y **nunca** llegan al navegador; go2rtc las recibe solo en memoria.
- La IA es un proceso independiente que lee la copia local del stream secundario y publica solo contadores y cajas: **no guarda video, imágenes ni audio, y no hace reconocimiento facial.** Opcionalmente (apagado por defecto, por cámara) estima de forma aproximada y anónima el género y el rango de edad de cada persona; solo se guardan conteos agregados. Requiere aviso y consentimiento según la ley del país del cliente. Se activa desde el botón de información (i) de cada cámara.
- Escucha solo en `127.0.0.1`. `--host 0.0.0.0` abre la app a la red local (no usa HTTPS).

## Pruebas
```bash
python -m pytest tests -q
```
Más contexto: `PLAN_VISOR_WEB.md` (plan y decisiones), `CLAUDE.md` (reglas del proyecto), `TASKS.md` (tablero).
