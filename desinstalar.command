#!/usr/bin/env bash
# Quita CameraAI.app del Launchpad y detiene el servidor. NO borra sus datos (cámaras, usuarios, historial).
cd "$(dirname "$0")"
APPS="${CAMERAAI_APPS_DIR:-$HOME/Applications}"
./reiniciar.sh --detener 2>/dev/null
rm -rf "$APPS/CameraAI.app" && echo "Se quitó $APPS/CameraAI.app"
echo "Sus datos siguen en ~/Library/Application Support/CameraAI (bórrelos a mano si desea eliminarlos)."
