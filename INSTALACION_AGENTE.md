# Instalación de CameraAI por un agente de IA (macOS, Apple Silicon)

Instrucciones para que un agente (por ejemplo Claude Code) instale CameraAI en esta Mac y deje el icono
**CameraAI** en el Launchpad. `instalar.command` es el que crea `~/Applications/CameraAI.app`.

## Reglas
- No escriba, pida ni guarde usuarios o claves de cámaras. Las introduce la persona en la app.
- No suba nada a Internet ni cambie ajustes del sistema. No use `sudo`.
- No toque procesos que no haya iniciado (otro servidor de CameraAI puede estar en marcha en el puerto 8080).
- Descargas permitidas: solo las que hace el instalador (dependencias de PyPI, go2rtc de GitHub, modelos con SHA-256 verificado).
  Antes de ejecutarlo, diga a la persona que descargará unos 300–500 MB y pida su OK.

## Pasos
1. Comprobar el equipo: `uname -sm` debe ser `Darwin arm64`. Si no, avisar y parar.
2. Obtener el código (si aún no está): `git clone <URL-del-repositorio> CameraAI` y `cd CameraAI`.
   Si ya está, `git pull --ff-only`.
3. Comprobar requisitos: `python3.12 --version` (o 3.10+) o `uv --version`, y `ffmpeg -version`, `ffprobe -version`.
   - Si falta algo y hay Homebrew (`brew --version`), el instalador lo ofrece instalar solo.
   - Si no hay Homebrew, parar y decir a la persona qué instalar (https://www.python.org/downloads/ y https://brew.sh).
4. Ejecutar sin preguntas (acepta los modelos opcionales de edad/sexo y de voz):
   ```bash
   CAMERAAI_YES=1 ./instalar.command
   ```
   Para omitir los modelos opcionales, ejecute `./instalar.command` en una terminal interactiva y responda «n».
5. Verificar (ninguna de estas comprobaciones debe fallar):
   ```bash
   ls -d ~/Applications/CameraAI.app
   plutil -lint ~/Applications/CameraAI.app/Contents/Info.plist
   .venv/bin/python -m cameraai doctor
   .venv/bin/python -m pytest tests -q
   ```
6. Opcional, abrir la app: `open ~/Applications/CameraAI.app` (arranca todos los servicios y abre
   http://127.0.0.1:8080). Si el puerto 8080 ya estaba en uso por CameraAI, solo abrirá el navegador.
7. Informar a la persona:
   - El icono **CameraAI** está en el Launchpad (si no se ve al instante, cerrar y reabrir el Launchpad).
   - La primera vez debe crear el usuario administrador y aceptar el permiso de «Red local» de macOS.
   - Detener: `./packaging/detener.sh`. Quitar el icono: `./desinstalar.command` (conserva los datos).
   - Actualizar: `git pull && ./instalar.command`.

## Si algo falla
- «Falta Python / ffmpeg»: instalar y repetir el paso 4 (es repetible).
- Error de red en descargas: repetir; los archivos con SHA-256 distinto se rechazan.
- El icono no abre: revisar `~/Library/Application Support/CameraAI/logs/cameraai.log`.
