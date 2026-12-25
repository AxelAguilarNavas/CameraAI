#!/usr/bin/env bash
# Inicia CameraAI en segundo plano (si no está ya en marcha) y abre el navegador.
# Lo usa el lanzador CameraAI.app; también puede ejecutarse a mano.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
PORT="${CAMERAAI_PORT:-8080}"
URL="http://127.0.0.1:$PORT"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
LOGDIR="$HOME/Library/Application Support/CameraAI/logs"; mkdir -p "$LOGDIR"
up() { curl -s -m 2 -o /dev/null "$URL/"; }

if ! up; then
  if [ ! -x .venv/bin/python ]; then
    osascript -e 'display dialog "CameraAI no está instalado correctamente. Ejecute instalar.command de nuevo." buttons {"OK"} with icon stop' >/dev/null 2>&1
    exit 1
  fi
  if lsof -tiTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    osascript -e "display dialog \"El puerto $PORT está ocupado por otro programa.\" buttons {\"OK\"} with icon stop" >/dev/null 2>&1
    exit 1
  fi
  CAMERAAI_NO_BROWSER=1 nohup .venv/bin/python -m cameraai run --port "$PORT" >> "$LOGDIR/cameraai.log" 2>&1 &
  disown 2>/dev/null
  for _ in $(seq 1 60); do up && break; sleep 1; done
fi
if up; then
  [ "${CAMERAAI_NO_BROWSER:-}" = 1 ] || open "$URL"
else
  osascript -e 'display dialog "CameraAI no pudo iniciar. Revise ~/Library/Application Support/CameraAI/logs/cameraai.log" buttons {"OK"} with icon stop' >/dev/null 2>&1
  exit 1
fi
