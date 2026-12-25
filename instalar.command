#!/usr/bin/env bash
# Instalador de CameraAI para macOS (Apple Silicon). Doble clic o: ./instalar.command
# Es repetible: sirve también para actualizar después de `git pull`.
#   - crea el entorno Python e instala dependencias
#   - descarga go2rtc y los modelos (con verificación SHA-256)
#   - crea CameraAI.app (icono + nombre) en ~/Applications, visible en Launchpad y Spotlight
# Variables útiles: CAMERAAI_YES=1 (acepta opciones por defecto), CAMERAAI_APPS_DIR=<carpeta del .app>
set -u
cd "$(dirname "$0")"
ROOT="$(pwd)"
APPS="${CAMERAAI_APPS_DIR:-$HOME/Applications}"
APP="$APPS/CameraAI.app"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n\033[31m%s\033[0m\n' "$*"; read -r -p "Pulse Enter para cerrar…" _ </dev/tty 2>/dev/null; exit 1; }
ask() { [ "${CAMERAAI_YES:-}" = 1 ] && return 0; local r; read -r -p "$1 [S/n] " r </dev/tty; case "$r" in n|N|no|NO) return 1 ;; *) return 0 ;; esac; }

say "CameraAI — instalación"
[ "$(uname -s)" = "Darwin" ] || die "Este instalador es para macOS."
[ "$(uname -m)" = "arm64" ] || echo "Aviso: esta Mac no es Apple Silicon; go2rtc se descargará para su arquitectura y no está probado."

# ---- Python 3.10+
PYBIN=""
for c in python3.12 python3.11 python3.10 python3; do
  p="$(command -v "$c" 2>/dev/null)" || continue
  "$p" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null && { PYBIN="$p"; break; }
done
UV="$(command -v uv 2>/dev/null || true)"
if [ -z "$PYBIN" ] && [ -z "$UV" ]; then
  if command -v brew >/dev/null 2>&1 && ask "No hay Python 3.10+. ¿Instalar Python 3.12 con Homebrew?"; then
    brew install python@3.12 || die "Falló brew install python@3.12"
    PYBIN="$(command -v python3.12)"
  else
    die "Falta Python 3.10 o superior. Instálelo desde https://www.python.org/downloads/ (o con Homebrew: brew install python@3.12) y ejecute este instalador otra vez."
  fi
fi

# ---- ffmpeg / ffprobe
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1 && ask "Falta ffmpeg. ¿Instalarlo con Homebrew?"; then
    brew install ffmpeg || die "Falló brew install ffmpeg"
  else
    die "Falta ffmpeg (y ffprobe). Instale Homebrew (https://brew.sh) y ejecute: brew install ffmpeg. Luego repita este instalador."
  fi
fi
FFDIR="$(dirname "$(command -v ffmpeg)")"
say "Python: ${PYBIN:-uv}   ffmpeg: $FFDIR"

# ---- entorno virtual y dependencias
if [ ! -x .venv/bin/python ]; then
  say "Creando entorno Python (.venv)…"
  if [ -n "$UV" ]; then "$UV" venv --python 3.12 .venv 2>/dev/null || "$UV" venv .venv || die "No se pudo crear .venv"
  else "$PYBIN" -m venv .venv || die "No se pudo crear .venv"; fi
fi
say "Instalando dependencias…"
if .venv/bin/python -m pip --version >/dev/null 2>&1; then
  .venv/bin/python -m pip install -q -r requirements.txt || die "Falló la instalación de dependencias"
elif [ -n "$UV" ]; then
  "$UV" pip install -q --python .venv/bin/python -r requirements.txt || die "Falló la instalación de dependencias"
else
  die "El entorno .venv no tiene pip. Bórrelo (rm -rf .venv) y repita."
fi

# ---- gateway y modelos
[ -x tools/go2rtc/go2rtc ] || { say "Descargando go2rtc…"; .venv/bin/python tools/fetch_go2rtc.py || die "Falló la descarga de go2rtc"; }
[ -f models/yolox_nano.onnx ] || { say "Descargando modelo de personas (YOLOX nano)…"; .venv/bin/python tools/fetch_models.py nano || die "Falló la descarga del modelo"; }
if [ ! -f models/age_gender_retail_0013.onnx ] && ask "¿Instalar el modelo opcional de edad y sexo aproximados (~10 MB)? Requiere aviso y consentimiento en cada cliente."; then
  .venv/bin/python tools/fetch_models.py demografia || echo "Aviso: no se instaló el modelo de edad/sexo."
fi
if [ ! -d models/vosk-es/am ] && ask "¿Instalar el modelo opcional de voz para detectar palabras (~40 MB)? Requiere aviso y consentimiento en cada cliente."; then
  .venv/bin/python tools/fetch_models.py voz || echo "Aviso: no se instaló el modelo de voz."
fi

# ---- lanzador CameraAI.app (icono + nombre)
say "Creando CameraAI.app en $APPS…"
mkdir -p "$APPS"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp packaging/CameraAI.icns "$APP/Contents/Resources/CameraAI.icns"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>CameraAI</string>
  <key>CFBundleDisplayName</key><string>CameraAI</string>
  <key>CFBundleIdentifier</key><string>com.servitecsa.cameraai</string>
  <key>CFBundleExecutable</key><string>CameraAI</string>
  <key>CFBundleIconFile</key><string>CameraAI</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>CameraAI busca y muestra las cámaras de su red local.</string>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/CameraAI" <<LAUNCHER
#!/bin/bash
export PATH="$FFDIR:\$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
exec "$ROOT/packaging/iniciar.sh"
LAUNCHER
chmod +x "$APP/Contents/MacOS/CameraAI" packaging/iniciar.sh packaging/detener.sh reiniciar.sh
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true      # firma ad-hoc (sin cuenta de Apple)
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true

say "Listo."
echo "  • Abra «CameraAI» desde el Launchpad (o Spotlight) — la primera vez crea el usuario administrador."
echo "  • Detener:       $ROOT/packaging/detener.sh"
echo "  • Actualizar:    git pull && ./instalar.command"
echo "  • Datos y registros: ~/Library/Application Support/CameraAI"
echo "  • Aviso: macOS pedirá permiso de «Red local» al buscar cámaras; acéptelo."
[ "${CAMERAAI_YES:-}" = 1 ] || read -r -p "Pulse Enter para cerrar…" _ </dev/tty
