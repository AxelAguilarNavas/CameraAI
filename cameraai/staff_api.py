"""Cliente del contrato de empleados del servidor (T-054): `register`, `faces` y `withdraw`.

Contrato: CameraAI_Server/docs/CONTRATO_EMPLEADOS.md. Reutiliza el transporte de `ingest` (sin redirecciones,
HTTPS por defecto, API Key solo en la cabecera). Solo viajan datos del perfil y vectores; nunca imágenes.
"""
import json

from .ingest import IngestNetworkError, base_url

SCHEMA_VERSION = 1

# motivos que el servidor devuelve como `reason`/`error` -> texto para el administrador
MESSAGES = {
    "baja_solicitada": "Esa persona pidió su baja por el portal del servidor; no se puede volver a registrar.",
    "correo_en_uso": "Ese correo ya pertenece a otra persona en el servidor.",
}


class StaffApiError(Exception):
    """Fallo al hablar con el servidor. `retry`=True si reintentar más tarde puede funcionar."""

    def __init__(self, message, code=None, retry=False):
        super().__init__(message)
        self.code, self.retry = code, retry


def _detail(resp) -> str:
    if isinstance(resp, dict):
        for k in ("error", "reason", "detail", "message"):
            if resp.get(k):
                return str(resp[k])[:200]
    return str(resp)[:200] if resp else ""


class StaffClient:
    def __init__(self, poster):
        self.post = poster

    def _call(self, cfg: dict, path: str, payload: dict = None, method: str = "POST") -> dict:
        if not (cfg.get("server_host") and cfg.get("api_key")):
            raise StaffApiError("Configure primero el servidor y la API Key en Configuración.", "sin_servidor")
        body = json.dumps({"schema_version": SCHEMA_VERSION, **payload}, separators=(",", ":")).encode() if method == "POST" else None
        try:
            code, resp = self.post(method, base_url(cfg) + path, cfg["api_key"], body, 30 if method == "GET" else 20)
        except IngestNetworkError as e:
            raise StaffApiError(f"Sin conexión con el servidor: {e}", "red", retry=True)
        if code == 200 and isinstance(resp, dict):
            return resp
        reason = _detail(resp)
        if code == 401:
            raise StaffApiError("El servidor rechazó la API Key (inválida, revocada o negocio desactivado).", "401")
        if code == 429:
            raise StaffApiError("El servidor limitó la frecuencia (429); intente de nuevo en un minuto.", "429", retry=True)
        if code >= 500:
            raise StaffApiError(f"Error del servidor ({code}).", str(code), retry=True)
        if code == 404:
            raise StaffApiError("El servidor no reconoce a esa persona en este negocio.", "404")
        if code == 403:
            raise StaffApiError("El servidor no autoriza a esa persona (sin consentimiento vigente o de otro negocio).", "403")
        if code == 409:
            raise StaffApiError(MESSAGES.get(reason, f"El servidor rechazó la solicitud (409): {reason}"), "409:" + reason)
        raise StaffApiError(f"El servidor rechazó la solicitud ({code}): {reason}", str(code))

    def register(self, cfg, external_id, name, email, phone, policy_version, accepted_at) -> dict:
        p = {"external_id": external_id, "name": name,
             "consent": {"policy_version": policy_version, "accepted_at": int(accepted_at)}}
        if email:
            p["email"] = email
        if phone:
            p["phone"] = phone
        r = self._call(cfg, "/v1/employees/register", p)
        if not isinstance(r.get("person_id"), int):
            raise StaffApiError("Respuesta inesperada del servidor al registrar.", "respuesta")
        return r

    def add_face(self, cfg, external_id, model, model_version, embedding, replace=False) -> dict:
        return self._call(cfg, "/v1/employees/faces", {
            "external_id": external_id, "model": model, "model_version": model_version,
            "embedding": [round(float(x), 6) for x in embedding], "replace": bool(replace)})

    def withdraw(self, cfg, external_id, delete=True) -> dict:
        return self._call(cfg, "/v1/employees/withdraw", {"external_id": external_id, "delete": bool(delete)})

    def list_employees(self, cfg, model, model_version) -> dict:
        """GET /v1/employees: lo que el servidor tiene autorizado para este negocio (sincronización)."""
        from urllib.parse import quote
        r = self._call(cfg, f"/v1/employees?model={quote(model)}&model_version={quote(model_version)}", method="GET")
        if not isinstance(r.get("employees"), list) or not isinstance(r.get("pending_enrollment", []), list):
            raise StaffApiError("Respuesta inesperada del servidor al sincronizar (o demasiado grande).", "respuesta")
        return r
