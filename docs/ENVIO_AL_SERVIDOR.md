# Envío de eventos al servidor (CameraAI → CameraAI Server)

Implementa el contrato de ingesta `schema_version = 1` del equipo del servidor (`POST /v1/ingest`, `GET /healthz`,
token Bearer = «API Key de ingesta», una por negocio/agente). Código: `cameraai/ingest.py`; configuración y estado
en la ventana **Configuración** de la aplicación. Datos que se envían: `docs/DATOS_EVENTOS_PARA_SERVIDOR.md`.

## Configuración (solo administradores)
| Ajuste | Detalle |
|---|---|
| Servidor | IP o nombre con puerto opcional (`192.168.1.50`, `eventos.ejemplo.com:8443`). Vacío = no se envía nada. |
| Usar HTTPS | Activo por defecto. Apagarlo pide confirmación (la API Key y los datos viajarían sin cifrar); solo para pruebas en red local. |
| API Key | **Solo escritura**: se guarda cifrada (Fernet, igual que las claves de cámara), nunca se devuelve al navegador, ni se escribe en logs, estado o auditoría (la auditoría solo dice «configurada/quitada»). Campo vacío = conservar; botón «Quitar» la elimina. Se valida: ASCII visible, sin espacios, 8–300 caracteres. |
| Frecuencia | 5 min a 16 h (nunca más que la retención local; ciclo normal de envío). «Enviar ahora» adelanta el ciclo. |
| Eliminar del equipo lo ya enviado | **Apagado por defecto.** Pide confirmación. Al activarlo, lo que el servidor confirma (`accepted`/`duplicate`) se borra de la base local hasta el cursor enviado; lo pendiente no se toca y con fallos no se borra nada. Efecto: las gráficas locales (historial por zona, mapa de calor, conteos) solo muestran lo aún no enviado. |
| Enviar palabras detectadas | **Apagado por defecto.** Pide confirmar que el cliente lo autorizó. Solo envía eventos **posteriores** a la activación (lo anterior no se envía nunca). Apagarlo descarta el cursor. |

El envío está activo solo si hay servidor **y** API Key. «Probar conexión» guarda lo escrito, consulta `/healthz` y envía un
lote vacío para comprobar la clave (401 = rechazada; 400 = clave aceptada y sobre vacío rechazado, que es lo esperado).
*Esa interpretación del 400 es una suposición sobre el servidor real: verificarla en la primera prueba con él.*

## Cómo envía
- **Sin cola duplicada**: los eventos se arman desde las tablas locales (`ai_history`, `zone_history`, `ai_heat`, `kw_events`)
  con un **cursor persistente por fuente** (tabla `ingest_state`). Un cursor solo avanza con `accepted`, `duplicate` o un
  rechazo de validación (reintentar no lo arregla; se cuenta y se guarda el motivo de los últimos 5). Un fallo de red, 401, 429,
  5xx o «error interno al guardar» no avanza nada: los datos siguen locales y se reintentan.
- **Retención local**: lo **ya enviado** (y todo si no hay envío configurado) se purga a las **16 h** (`RETENTION_HOURS`). Lo **aún no enviado** se sigue acumulando mientras no haya conexión, hasta **7 días** como máximo (`UNSENT_HOURS`); pasado eso se pierde lo más antiguo. Las palabras solo se acumulan si el envío de palabras está autorizado. Las gráficas y descargas de la aplicación muestran como máximo las últimas 16 h. El panel muestra «pendientes».
- **Tipos y `event_id` estables** (idempotentes): `count` `c-{cam}-{ts}` (una muestra por cámara cada 60 s), `zone_history`
  `zh-{cam}-{zona}-{ts}` (con `age_scheme: "20y-v1"` solo si la zona mide edad), `heat_bucket` `h-{cam}-{cubeta}` (solo cubetas de 10 min
  **ya cerradas**, celdas > 0, índices 0–575), `keyword` `k-{cam}-{ms}-{id}`. Lo no medido se **omite** (ausente ≠ cero).
- **Lotes** de hasta 500 eventos y 4,5 MB, ~0,6 s entre solicitudes (límite 120/min). 413 → lote a la mitad.
- **Sin internet o error del servidor**: no se reintenta de inmediato. Los eventos se acumulan en el equipo y se envían todos en la **siguiente actualización programada** (el intervalo configurado).
- **Hora**: todo se guarda y envía como instante Unix en UTC (correcto con cualquier franja); la franja horaria configurada solo cambia cómo se muestra (interfaz, CSV, capturas).
- Al cambiar de servidor o de API Key se reenvía lo retenido (el servidor
  deduplica); las palabras nunca retroceden.
- **Seguridad del cliente HTTP**: verificación TLS siempre activa (sin modo inseguro), **no sigue redirecciones** (el token no
  viaja a otro sitio), tiempo máximo 30 s. Los campos de cada evento son una lista cerrada (el servidor rechaza extras).

## API local
`GET /api/ingest/status` (estado, último envío, pendientes, enviados/duplicados/rechazados, últimos motivos de rechazo; nunca la clave),
`POST /api/ingest/test`, `POST /api/ingest/send-now` (estos dos, solo admin; auditados).

## Probar sin el servidor real
`python tools/fake_ingest_server.py --port 28080` (valida el contrato de forma estricta; `GET /_stats`). En Configuración:
servidor `127.0.0.1:28080`, «Usar HTTPS» apagado y la API Key que imprime el script.

## Pendiente / no verificado
Probar contra el servidor real (HTTPS, 400/401 de la prueba, límites), envío con volumen real durante días, y la decisión
legal (T-005) antes de activar palabras o edad/sexo en un cliente.
