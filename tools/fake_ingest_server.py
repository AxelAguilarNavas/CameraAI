#!/usr/bin/env python3
"""Servidor de ingesta simulado para probar el envío de CameraAI sin el servidor real (solo desarrollo).

Aplica las reglas del contrato schema_version 1 (docs/ENVIO_AL_SERVIDOR.md): token Bearer, sobre y eventos
estrictos (campo no permitido = rechazado), deduplicación por event_id y límites de 500 eventos / 5 MB.
Guarda todo en memoria. No cifra (HTTP): úselo en localhost.

Uso:  python tools/fake_ingest_server.py [--port 28080] [--key CLAVE]
      Configure en CameraAI → Configuración: servidor 127.0.0.1:28080, «Usar HTTPS» apagado y esa API Key.
      GET /_stats muestra lo recibido (por tipo, rechazos y solicitudes).
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COMMON = {"event_id", "type", "camera_id", "ts"}
ALLOWED = {"count": COMMON | {"camera_name", "count"},
           "zone_history": COMMON | {"camera_name", "zone_id", "zone_name", "interval", "age_scheme", "data"},
           "heat_bucket": COMMON | {"cells"}, "keyword": COMMON | {"word", "cat", "conf"}}
DATA_KEYS = {"samples", "window", "avg", "min", "max", "gender", "age", "cross"}
AGES = {"0-20", "21-40", "41-60", "61-80", "81-100", "sin_rostro"}
ENVELOPE = {"schema_version", "agent_version", "sent_at", "events", "site_id", "agent_id"}


def contract_error(ev):
    if not isinstance(ev, dict) or ev.get("type") not in ALLOWED:
        return "type: opción inválida"
    extra = set(ev) - ALLOWED[ev["type"]]
    if extra:
        return f"campos no permitidos: {sorted(extra)}"
    if not isinstance(ev.get("event_id"), str) or not 1 <= len(ev["event_id"]) <= 200:
        return "event_id inválido"
    if not isinstance(ev.get("camera_id"), int) or ev["camera_id"] < 0 or not isinstance(ev.get("ts"), (int, float)) or ev["ts"] <= 0:
        return "camera_id/ts inválidos"
    t = ev["type"]
    if t == "count" and not (isinstance(ev.get("count"), int) and ev["count"] >= 0):
        return "count inválido"
    if t == "zone_history":
        d = ev.get("data")
        if not isinstance(d, dict) or set(d) - DATA_KEYS or not {"samples", "avg", "min", "max"} <= set(d):
            return "data inválido"
        if not isinstance(ev.get("interval"), int) or not 1 <= ev["interval"] <= 86400 or not ev.get("zone_name"):
            return "interval/zone_name inválidos"
        if ("age" in d or "cross" in d) and ev.get("age_scheme") != "20y-v1":
            return "age_scheme requerido (20y-v1)"
        if any(k not in AGES for k in d.get("age", {})):
            return "age: etiqueta inválida"
    if t == "heat_bucket":
        c = ev.get("cells")
        if not isinstance(c, dict) or not c or any(not k.isdigit() or len(k) > 3 or int(k) > 575 or v <= 0 for k, v in c.items()):
            return "cells inválido"
    if t == "keyword" and (ev.get("cat") not in ("mal_sonante", "personalizada") or not 0 <= ev.get("conf", -1) <= 1):
        return "keyword inválido"
    return None


def make_handler(key):
    state = {"stored": {}, "rejected": [], "requests": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/healthz":
                return self._json(200, {"status": "ok"})
            if self.path == "/_stats":
                tipos = {}
                for e in state["stored"].values():
                    tipos[e["type"]] = tipos.get(e["type"], 0) + 1
                return self._json(200, {"stored": len(state["stored"]), "by_type": tipos, "requests": state["requests"],
                                        "rejected": state["rejected"][-10:]})
            self._json(404, {"error": "no existe"})

        def do_POST(self):
            if self.path != "/v1/ingest":
                return self._json(404, {"error": "no existe"})
            n = int(self.headers.get("Content-Length", 0))
            if n > 5 * 1024 * 1024:
                return self._json(413, {"error": "cuerpo demasiado grande"})
            if self.headers.get("Authorization") != f"Bearer {key}":
                return self._json(401, {"error": "token inválido"})
            state["requests"] += 1
            try:
                env = json.loads(self.rfile.read(n))
            except ValueError:
                return self._json(400, {"error": "JSON inválido"})
            if not isinstance(env, dict) or set(env) - ENVELOPE or env.get("schema_version") != 1:
                return self._json(400, {"error": "sobre inválido"})
            evs = env.get("events")
            if not isinstance(evs, list) or not 1 <= len(evs) <= 500:
                return self._json(400, {"error": "events debe tener de 1 a 500 elementos"})
            res = []
            for ev in evs:
                err = contract_error(ev)
                eid = ev.get("event_id") if isinstance(ev, dict) else None
                if err:
                    state["rejected"].append({"event_id": eid, "reason": err})
                    res.append({"event_id": eid, "status": "rejected", "reason": err})
                elif eid in state["stored"]:
                    res.append({"event_id": eid, "status": "duplicate"})
                else:
                    state["stored"][eid] = ev
                    res.append({"event_id": eid, "status": "accepted"})
            self._json(200, {"results": res})
    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=28080)
    ap.add_argument("--key", default="clave-de-prueba-ingesta-0001")
    a = ap.parse_args()
    print(f"Servidor de ingesta simulado en http://127.0.0.1:{a.port}  (API Key: {a.key})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.key)).serve_forever()


if __name__ == "__main__":
    main()
