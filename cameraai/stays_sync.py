"""Envío de estancias al servidor: `POST /v1/stays` (T-072).

Reutiliza el transporte de `ingest` (HTTPS por defecto, sin redirecciones, API Key solo en la cabecera). Lotes de
hasta 500. Lo pendiente es lo marcado `dirty` en la tabla `stays` (ese marcador hace de cursor): si falla la red o el
servidor, se conserva y se reintenta en la siguiente vuelta, hasta 7 días (`UNSENT_SECONDS`); lo confirmado y cerrado se
purga. Solo viajan estancias de empleados inscritos: persona, cámara, zona y tiempos. Nunca imágenes ni vectores.
"""
import json
import time

from .ingest import IngestNetworkError, base_url

SCHEMA_VERSION = 1
BATCH = 500
MAX_BATCHES = 10
# motivos en que reintentar no sirve: el servidor no los va a aceptar nunca tal cual
PERMANENT = ("persona_no_autorizada", "zona_excluida", "persona_desconocida", "sin_consentimiento", "dato_invalido", "invalido")


def _payload(st: dict) -> dict:
    d = {"stay_id": st["stay_id"], "external_id": st["external_id"], "camera_id": int(st["camera_id"]), "zone_id": int(st["zone_id"]),
         "zone_name": st["zone_name"][:80], "entered_at": int(st["entered_at"]), "last_seen_at": int(st["last_seen_at"])}
    if st["left_at"] is not None:
        d["left_at"] = int(st["left_at"])
    return d


def flush_stays(db, post, cfg: dict, now: float = None) -> dict:
    """Devuelve {"sent", "rejected", "pending", "error"}. `error` vacío si todo salió bien."""
    now = now or time.time()
    db.stays_purge(now)
    st = db.ingest_state_get("stays_status", {})
    res = {"sent": 0, "rejected": 0, "error": ""}
    if not (cfg.get("server_host") and cfg.get("api_key")):
        res["error"] = "sin_servidor"
        res["pending"] = db.stays_count_pending()
        return res
    for _ in range(MAX_BATCHES):
        batch = db.stays_pending(BATCH)
        if not batch:
            break
        body = json.dumps({"schema_version": SCHEMA_VERSION, "stays": [_payload(s) for s in batch]}, separators=(",", ":")).encode()
        try:
            code, resp = post("POST", base_url(cfg) + "/v1/stays", cfg["api_key"], body, 30)
        except IngestNetworkError as e:
            res["error"] = f"Sin conexión con el servidor: {e}"
            break
        if code == 401:
            res["error"] = "El servidor rechazó la API Key (inválida, revocada o negocio desactivado)."
            break
        if code == 429:
            res["error"] = "El servidor limitó la frecuencia (429); se reintentará."
            break
        results = resp.get("results") if isinstance(resp, dict) else None
        if code != 200 or not isinstance(results, list) or len(results) != len(batch):
            res["error"] = f"Respuesta inesperada del servidor ({code})."
            break
        by_id = {r.get("stay_id"): r for r in results if isinstance(r, dict)}
        retry = False
        for s in batch:
            r = by_id.get(s["stay_id"]) or {}
            if r.get("status") == "accepted":
                db.stays_confirm(s["stay_id"], s["last_seen_at"], s["left_at"])
                res["sent"] += 1
            elif r.get("status") == "rejected" and str(r.get("reason", "")) in PERMANENT:
                db.stays_drop(s["stay_id"])                    # no se aceptará nunca: no tiene caso conservarla
                res["rejected"] += 1
                st["last_rejected"] = (st.get("last_rejected", []) + [{"stay_id": s["stay_id"], "reason": str(r.get("reason"))[:80]}])[-5:]
            else:
                retry = True                                   # error al guardar u otro estado: se reintenta luego
        if retry:
            res["error"] = "El servidor no pudo guardar algunas estancias; se reintentarán."
            break
    res["pending"] = db.stays_count_pending()
    st.update(ts=now, sent=st.get("sent", 0) + res["sent"], rejected=st.get("rejected", 0) + res["rejected"],
              pending=res["pending"], error=res["error"])
    db.ingest_state_set("stays_status", st)
    return res
