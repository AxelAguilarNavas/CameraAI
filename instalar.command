#!/usr/bin/env bash
# Instalador de CameraAI para macOS (Apple Silicon). Doble clic o: ./instalar.command
# Es repetible: sirve también para actualizar después de `git pull`.
#   - si faltan, descarga uv (→ Python 3.12) y ffmpeg/ffprobe estáticos a tools/bin (SHA-256 verificado, con confirmación)
#   - crea el entorno Python e instala dependencias
#   - descarga go2rtc y los modelos (con verificación SHA-256)
#   - crea CameraAI.app (icono + nombre) en ~/Applications, visible en Launchpad y Spotlight
# Variables útiles: CAMERAAI_YES=1 (acepta opciones por defecto), CAMERAAI_APPS_DIR=<carpeta del .app>
set -u
cd "$(dirname "$0")"
ROOT="$(pwd)"
APPS="${CAMERAAI_APPS_DIR:-$HOME/Applications}"
APP="$APPS/CameraAI.app"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH:$ROOT/tools/bin"
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n\033[31m%s\033[0m\n' "$*"; read -r -p "Pulse Enter para cerrar…" _ </dev/tty 2>/dev/null; exit 1; }
ask() { [ "${CAMERAAI_YES:-}" = 1 ] && return 0; local r; read -r -p "$1 [S/n] " r </dev/tty; case "$r" in n|N|no|NO) return 1 ;; *) return 0 ;; esac; }

say "CameraAI — instalación"
[ "$(uname -s)" = "Darwin" ] || die "Este instalador es para macOS."
[ "$(uname -m)" = "arm64" ] || echo "Aviso: esta Mac no es Apple Silicon; go2rtc se descargará para su arquitectura y no está probado."

# ---- Python 3.10+  (si falta, se usa uv, que descarga su propio Python 3.12)
BIN="$ROOT/tools/bin"; mkdir -p "$BIN"
UV_VER="0.14.0"
UV_SHA="9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1"   # uv-aarch64-apple-darwin.tar.gz
PYBIN=""
for c in python3.12 python3.11 python3.10 python3; do
  p="$(command -v "$c" 2>/dev/null)" || continue
  "$p" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null && { PYBIN="$p"; break; }
done
UV="$(command -v uv 2>/dev/null || true)"
[ -z "$UV" ] && [ -x "$BIN/uv" ] && UV="$BIN/uv"
if [ -z "$PYBIN" ] && [ -z "$UV" ]; then
  [ "$(uname -m)" = "arm64" ] || die "Falta Python 3.10+. En esta Mac (Intel) instálelo desde https://www.python.org/downloads/ y repita."
  ask "No hay Python 3.10+. ¿Descargar uv $UV_VER (~15 MB, de github.com/astral-sh/uv) para que instale Python 3.12 por su cuenta?" || die "Sin Python no se puede continuar."
  T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
  curl -fsSL --max-time 300 -o "$T/uv.tgz" "https://github.com/astral-sh/uv/releases/download/$UV_VER/uv-aarch64-apple-darwin.tar.gz" || die "No se pudo descargar uv."
  [ "$(shasum -a 256 "$T/uv.tgz" | cut -d' ' -f1)" = "$UV_SHA" ] || die "El SHA-256 de uv no coincide; no se instala."
  tar -xzf "$T/uv.tgz" -C "$T" "uv-aarch64-apple-darwin/uv" || die "No se pudo extraer uv."
  cp "$T/uv-aarch64-apple-darwin/uv" "$BIN/uv" && chmod +x "$BIN/uv" && UV="$BIN/uv"
fi
say "Python: ${PYBIN:-uv (Python 3.12 gestionado)}"

# ---- entorno virtual y dependencias
if [ ! -x .venv/bin/python ]; then
  say "Creando entorno Python (.venv)…"
  if [ -n "$UV" ]; then "$UV" venv --python 3.12 .venv || "$UV" venv .venv || die "No se pudo crear .venv (uv necesita internet para bajar Python 3.12)"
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

# ---- ffmpeg / ffprobe (si faltan, se descargan estáticos con SHA-256 a tools/bin)
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  ask "Falta ffmpeg/ffprobe. ¿Descargarlos (~55 MB, build estático de ffmpeg.martin-riedl.de, licencia GPL) a tools/bin?" || die "CameraAI necesita ffmpeg y ffprobe."
  .venv/bin/python tools/fetch_ffmpeg.py || die "Falló la descarga de ffmpeg. También puede instalarlo con Homebrew: brew install ffmpeg"
  xattr -dr com.apple.quarantine "$BIN" 2>/dev/null || true
fi
FFDIR="$(dirname "$(command -v ffmpeg)")"
say "ffmpeg: $FFDIR"

# ---- gateway y modelos
[ -x tools/go2rtc/go2rtc ] || { say "Descargando go2rtc…"; .venv/bin/python tools/fetch_go2rtc.py || die "Falló la descarga de go2rtc"; }
[ -f models/yolox_nano.onnx ] || { say "Descargando modelo de personas (YOLOX nano)…"; .venv/bin/python tools/fetch_models.py nano || die "Falló la descarga del modelo"; }
if [ ! -f models/age_gender_retail_0013.onnx ] && ask "¿Instalar el modelo opcional de edad y sexo aproximados (~10 MB)? Requiere aviso y consentimiento en cada cliente."; then
  .venv/bin/python tools/fetch_models.py demografia || echo "Aviso: no se instaló el modelo de edad/sexo."
fi
if [ ! -f models/face_sface_2021dec.onnx ] && ask "¿Instalar el modelo opcional de rostros para dar de alta empleados (~40 MB)? Requiere consentimiento de cada empleado."; then
  .venv/bin/python tools/fetch_models.py rostros || echo "Aviso: no se instaló el modelo de rostros."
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
  <key>NSCameraUsageDescription</key><string>CameraAI usa la cámara web de este equipo como una cámara más (visor, conteo de personas y, si se activa, reconocimiento de empleados inscritos).</string>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/CameraAI" <<LAUNCHER
#!/bin/bash
export PATH="$FFDIR:\$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$ROOT/tools/bin"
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
