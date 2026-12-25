#!/usr/bin/env bash
# Detiene el servidor de CameraAI que esté en marcha (y solo sus procesos hijos: IA y go2rtc)
# e inicia la versión actual del código.
#
#   ./reiniciar.sh              reinicia en modo desarrollo (--reload: se reinicia solo al guardar un .py)
#   ./reiniciar.sh --normal     reinicia sin --reload
#   ./reiniciar.sh --detener    solo detiene el servidor
#   PORT=8081 ./reiniciar.sh    usa otro puerto (por defecto 8080)
#   MODEL=nano ./reiniciar.sh   modelo de personas: s (por defecto, detecta mejor) o nano (más ligero)
set -u
cd "$(dirname "$0")"
PORT="${PORT:-8080}"
MODEL="${MODEL:-s}"
MODO="--reload"; [ "${1:-}" = "--normal" ] && MODO=""
SOLO_DETENER=0; [ "${1:-}" = "--detener" ] && SOLO_DETENER=1
PY=".venv/bin/python"
[ -x "$PY" ] || { echo "No existe $PY. Cree el entorno virtual primero (ver README.md)."; exit 1; }

descendientes() {            # pid y todos sus descendientes
  local p="$1"; echo "$p"
  for c in $(pgrep -P "$p" 2>/dev/null); do descendientes "$c"; done
}

# Supervisores --reload de este puerto (si no se detienen, reiniciarían el servidor nuevo al guardar).
SUPERVISORES=""
for sp in $(pgrep -f "cameraai run" 2>/dev/null); do
  [ "$sp" = "$$" ] && continue
  c="$(ps -o command= -p "$sp" 2>/dev/null)"
  case "$c" in *"--reload"*) ;; *) continue ;; esac
  p="$(echo "$c" | sed -n 's/.*--port \([0-9]*\).*/\1/p')"; p="${p:-8080}"
  [ "$p" = "$PORT" ] && SUPERVISORES="$SUPERVISORES $sp"
done
if [ -n "$SUPERVISORES" ]; then
  echo "Deteniendo supervisor(es) --reload:$SUPERVISORES"
  kill $SUPERVISORES 2>/dev/null
  sleep 3
fi

PID="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1)"
if [ -n "$PID" ]; then
  CMD="$(ps -o command= -p "$PID")"
  case "$CMD" in
    *cameraai*) ;;
    *) echo "El puerto $PORT lo usa otro programa ($CMD). No lo detengo."; exit 1 ;;
  esac
  # Si el proceso es un hijo de un supervisor --reload, se detiene también el supervisor.
  PADRE="$(ps -o ppid= -p "$PID" | tr -d ' ')"
  case "$(ps -o command= -p "$PADRE" 2>/dev/null)" in *"cameraai run --reload"*|*"cameraai run"*--reload*) PID="$PADRE" ;; esac
  LISTA="$(descendientes "$PID" | sort -u | tr '\n' ' ')"
  echo "Deteniendo CameraAI (pid $PID y sus procesos hijos: $LISTA)…"
  kill $LISTA 2>/dev/null
  for _ in $(seq 1 20); do
    lsof -tiTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1 || break
    sleep 0.5
  done
  for p in $LISTA; do kill -0 "$p" 2>/dev/null && kill -9 "$p" 2>/dev/null; done
  sleep 1
  lsof -tiTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1 && { echo "El puerto $PORT sigue ocupado; no se pudo reiniciar."; exit 1; }
else
  echo "No había ningún servidor en el puerto $PORT."
fi

[ "$SOLO_DETENER" = 1 ] && { echo "CameraAI detenido."; exit 0; }

echo "Iniciando CameraAI en http://127.0.0.1:$PORT $MODO (Ctrl+C para detener)…"
exec "$PY" -m cameraai run --port "$PORT" --no-browser --model "$MODEL" $MODO     # script de desarrollo: no abre otra pestaña en cada reinicio
