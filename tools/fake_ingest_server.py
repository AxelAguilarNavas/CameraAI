#!/usr/bin/env python3
"""Servidor de ingesta simulado para probar el envío de CameraAI sin el servidor real (solo desarrollo).

Aplica las reglas del contrato schema_version 1 (docs/ENVIO_AL_SERVIDOR.md): token Bearer, sobre y eventos
estrictos (campo no permitido = rechazado), deduplicación por event_id y límites de 500 eventos / 5 MB.
Guarda todo en memoria. No cifra (HTTP): úselo en localhost.

Uso:  python tools/fake_ingest_server.py [--port 28080] [--key CLAVE]
      Configure en CameraAI → Configuración: servidor 127.0.0.1:28080, «Usar HTTPS» apagado y esa API Key.
      GET /_stats muestra lo recibido (por tipo, rechazos y solicitudes).
      También simula el contrato de empleados (CameraAI_Server/docs/CONTRATO_EMPLEADOS.md): register, faces, withdraw,
      el listado `GET /v1/employees` (con `excluded_zones` configurables) y `POST /v1/stays` (estancias, T-072/T-075).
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


# ---------------------------------------------------------------- contrato de empleados
EMP_ENVELOPE = {"register": {"schema_version", "external_id", "name", "email", "phone", "consent"},
                "faces": {"schema_version", "person_id", "external_id", "model", "model_version", "embedding", "replace"},
                "withdraw": {"schema_version", "person_id", "external_id", "delete"}}
MAX_FACES = 10


def new_employee_state():
    return {"people": {}, "next_id": 1, "blocked": set(), "faces_calls": 0,     # people: external_id -> dict
            "excluded_zones": [], "max_gap": 300, "stays": {}, "stays_calls": 0}


def employees_endpoint(st: dict, action: str, p: dict):
    """Devuelve (código_http, cuerpo). Aplica las reglas del contrato: campos extra rechazados, consentimiento
    obligatorio, idempotencia por external_id y máximo de 10 vectores por persona."""
    if not isinstance(p, dict) or set(p) - EMP_ENVELOPE[action] or p.get("schema_version") != 1:
        return 400, {"error": "campos no permitidos o schema_version inválido"}
    if action == "register":
        ext, name, cons = p.get("external_id"), p.get("name"), p.get("consent")
        if not isinstance(ext, str) or not 1 <= len(ext) <= 64 or not isinstance(name, str) or not name.strip():
            return 400, {"error": "external_id/name inválidos"}
        if not isinstance(cons, dict) or set(cons) != {"policy_version", "accepted_at"} or not cons["policy_version"] \
                or not isinstance(cons["accepted_at"], int) or cons["accepted_at"] <= 0:
            return 400, {"error": "consentimiento inválido"}
        if ext in st["blocked"]:
            return 409, {"error": "baja_solicitada"}
        if p.get("email") and any(v["email"] == p["email"] and k != ext for k, v in st["people"].items()):
            return 409, {"error": "correo_en_uso"}
        person = st["people"].get(ext)
        if not person:
            person = st["people"][ext] = {"person_id": st["next_id"], "faces": [], "withdrawn": False}
            st["next_id"] += 1
        person.update(name=name, email=p.get("email", ""), phone=p.get("phone", ""), consent=cons, withdrawn=False)
        return 200, {"person_id": person["person_id"], "external_id": ext, "consent": "active"}
    ext = p.get("external_id")
    if (ext is None) == (p.get("person_id") is None):
        return 400, {"error": "indique external_id o person_id, no ambos"}
    person = st["people"].get(ext) if ext is not None else next(
        (v for v in st["people"].values() if v["person_id"] == p["person_id"]), None)
    if action == "faces":
        st["faces_calls"] += 1
        emb = p.get("embedding")
        if not isinstance(emb, list) or not 8 <= len(emb) <= 4096 or any(not isinstance(x, (int, float)) for x in emb) \
                or not p.get("model") or not p.get("model_version"):
            return 400, {"error": "embedding/model inválidos"}
        if not person or person["withdrawn"]:
            return 403, {"error": "persona no autorizada"}
        if p.get("replace"):
            person["faces"] = []
        if len(person["faces"]) >= MAX_FACES:
            return 409, {"error": "ya tiene 10 vectores"}
        person["faces"].append({"model": p["model"], "model_version": p["model_version"], "dims": len(emb), "embedding": emb})
        return 200, {"face_id": len(person["faces"])}
    if not person:
        return 404, {"error": "no pertenece a su negocio"}
    person["withdrawn"], person["faces"] = True, []
    if p.get("delete"):
        st["people"].pop(next(k for k, v in st["people"].items() if v is person))
        return 200, {"person_id": person["person_id"], "consent": "revoked", "deleted": True}
    return 200, {"person_id": person["person_id"], "consent": "revoked", "deleted": False}


def employees_list(st: dict, query: dict):
    """GET /v1/employees: autorizados con sus vectores, y quienes tienen consentimiento pero aún no vectores."""
    model, ver = query.get("model", [None])[0], query.get("model_version", [None])[0]
    emps, pend = [], []
    for ext, v in st["people"].items():
        if v["withdrawn"]:
            continue
        faces = [{"id": i + 1, "model": f["model"], "model_version": f["model_version"], "dims": f["dims"],
                  "embedding": f.get("embedding") or [0.0] * f["dims"]} for i, f in enumerate(v["faces"])
                 if (not model or f["model"] == model) and (not ver or f["model_version"] == ver)]
        if v["faces"]:
            emps.append({"person_id": v["person_id"], "external_id": ext, "faces": faces})
        else:
            pend.append({"person_id": v["person_id"], "external_id": ext, "name": v.get("name", "")})
    return 200, {"schema_version": 1, "policy_version": "borrador", "max_gap_seconds": st.get("max_gap", 300), "employees": emps,
                 "pending_enrollment": pend, "excluded_zones": st.get("excluded_zones", [])}


STAY_KEYS = {"stay_id", "external_id", "person_id", "camera_id", "zone_id", "zone_name", "entered_at", "last_seen_at", "left_at"}


def stays_endpoint(st: dict, p: dict):
    """POST /v1/stays: hasta 500; estable por `stay_id` (reenviar actualiza/cierra); rechaza personas no autorizadas
    y zonas excluidas con el motivo del contrato."""
    if not isinstance(p, dict) or set(p) - {"schema_version", "stays"} or p.get("schema_version") != 1:
        return 400, {"error": "sobre inválido"}
    items = p.get("stays")
    if not isinstance(items, list) or not 1 <= len(items) <= 500:
        return 400, {"error": "stays debe tener de 1 a 500 elementos"}
    st["stays_calls"] += 1
    res = []
    for s in items:
        sid = s.get("stay_id") if isinstance(s, dict) else None
        bad = (not isinstance(s, dict) or set(s) - STAY_KEYS or not isinstance(sid, str) or not sid
               or not all(isinstance(s.get(k), int) for k in ("camera_id", "zone_id", "entered_at", "last_seen_at"))
               or ("left_at" in s and not isinstance(s["left_at"], int)))
        if bad:
            res.append({"stay_id": sid, "status": "rejected", "reason": "dato_invalido"})
            continue
        person = st["people"].get(s.get("external_id"))
        if not person or person["withdrawn"]:
            res.append({"stay_id": sid, "status": "rejected", "reason": "persona_no_autorizada"})
        elif {"camera_id": s["camera_id"], "zone_id": s["zone_id"]} in st["excluded_zones"]:
            res.append({"stay_id": sid, "status": "rejected", "reason": "zona_excluida"})
        else:
            st["stays"][sid] = s
            res.append({"stay_id": sid, "status": "accepted"})
    return 200, {"results": res}


def make_handler(key):
    state = {"stored": {}, "rejected": [], "requests": 0, "employees": new_employee_state()}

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
            if self.path.split("?")[0] == "/v1/employees":
                if self.headers.get("Authorization") != f"Bearer {key}":
                    return self._json(401, {"error": "token"})
                from urllib.parse import urlparse, parse_qs
                return self._json(*employees_list(state["employees"], parse_qs(urlparse(self.path).query)))
            if self.path == "/_stats":
                tipos = {}
                for e in state["stored"].values():
                    tipos[e["type"]] = tipos.get(e["type"], 0) + 1
                return self._json(200, {"stored": len(state["stored"]), "by_type": tipos, "requests": state["requests"],
                                        "employees": {k: {"faces": len(v["faces"]), "withdrawn": v["withdrawn"]}
                                                      for k, v in state["employees"]["people"].items()},
                                        "stays": len(state["employees"]["stays"]), "rejected": state["rejected"][-10:]})
            self._json(404, {"error": "no existe"})

        def do_POST(self):
            emp = {"/v1/employees/register": "register", "/v1/employees/faces": "faces",
                   "/v1/employees/withdraw": "withdraw"}.get(self.path)
            if self.path != "/v1/ingest" and not emp and self.path != "/v1/stays":
                return self._json(404, {"error": "no existe"})
            n = int(self.headers.get("Content-Length", 0))
            if n > 5 * 1024 * 1024:
                return self._json(413, {"error": "cuerpo demasiado grande"})
            if self.headers.get("Authorization") != f"Bearer {key}":
                return self._json(401, {"error": "token inválido"})
            if emp or self.path == "/v1/stays":
                try:
                    payload = json.loads(self.rfile.read(n))
                except ValueError:
                    return self._json(400, {"error": "JSON inválido"})
                if emp:
                    return self._json(*employees_endpoint(state["employees"], emp, payload))
                return self._json(*stays_endpoint(state["employees"], payload))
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
