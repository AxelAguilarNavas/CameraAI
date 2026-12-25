#!/usr/bin/env bash
# Detiene CameraAI (solo sus procesos: servidor, IA, voz y go2rtc).
exec "$(cd "$(dirname "$0")/.." && pwd)/reiniciar.sh" --detener
