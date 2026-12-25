# Plan 1 — Flujo de creación de usuario (alta de empleados con consentimiento)

Estado: **implementado** (T-049…T-060, ver `TASKS.md` y `docs/EMPLEADOS.md`); falta la verificación formal de QA, probar con el servidor real y una webcam física.
Contrato con el servidor: `CameraAI_Server/docs/CONTRATO_EMPLEADOS.md`. Contexto: `CameraAI_Server/docs/CONTEXTO_CAMERAAI_RECONOCIMIENTO.md`.

## 1. Objetivo
Una sección **«Empleados»** en la app donde un administrador da de alta a una persona, **la persona misma acepta el consentimiento**, la app captura su rostro con una webcam, genera los vectores en el equipo y los envía al servidor configurado en Configuración (`register` y luego `faces`).

**Fuera de esta iteración:** reconocimiento en vivo, tracker, estancias, descarga de empleados (`GET /v1/employees`). Eso es el Plan 2.

## 2. Decisiones ya tomadas
- CameraAI crea al empleado y recoge el consentimiento; el servidor solo recibe.
- **Los perfiles se conservan indefinidamente** hasta que un administrador da de baja. Es una **excepción a la retención de 16 h** (T-047/T-048), que sigue valiendo para conteos, zonas, calor y palabras.
- Se toman varias capturas; se **descartan las borrosas** y se conservan las de buena calidad (máx. 10, límite del servidor).
- Webcam en esta iteración: **la del navegador** (`getUserMedia`); sirve en Mac, Windows y Linux. La webcam como cámara del sistema (go2rtc) es el Plan 2.
- Modelo de vectores: **SFace** (128 dims) + YuNet para detectar y alinear. Nombre y versión del modelo viajan con cada vector.
- Las imágenes **nunca se guardan ni se envían**: se procesan en memoria y se descartan.

## 3. Diseño
**Flujo:** Datos (nombre, correo/teléfono opcionales; `external_id` generado por CameraAI) → Consentimiento (texto y `policy_version`; casilla vacía que marca la persona) → Captura (ráfaga con indicaciones de pose) → Envío (`register`, luego `faces`) → Estado.

**Estados locales:** `borrador` → `registrado` (register OK) → `inscrito` (faces OK) → `baja_pendiente` (retiro por avisar al servidor). `register` es idempotente: si `faces` falla se reintenta sin duplicar.

**Calidad de la ráfaga** (~15–20 fotogramas): nitidez (varianza del Laplaciano en el recorte), tamaño mínimo del rostro y puntuación de YuNet, iluminación, un solo rostro en cuadro, consistencia entre vectores (se descarta el atípico) y diversidad (se quitan casi idénticos). Umbrales configurables y calibrados con personas reales.

**Datos locales:** `employees` y `employee_faces` con vectores y contacto cifrados (Fernet, el mismo mecanismo de las claves de cámaras), excluidas de toda purga. Alta bloqueada si no hay servidor configurado o no responde (evita guardar biometría pendiente de enviar).

**Baja:** solo administrador. Borra de inmediato vectores y datos locales y llama a `withdraw` con `delete:true`; si el servidor no responde queda `baja_pendiente` y se reintenta. Todo auditado (`db.log`).

**Seguridad:** solo rol admin; API Key como hoy (cifrada, nunca al navegador ni a logs); sin redirecciones; HTTPS por defecto; cuerpos sin campos extra.

## 4. Tareas

| ID | Tarea | Ejecutor | Depende de | Criterio de aceptación (evidencia) |
|---|---|---|---|---|
| T-049 | Veredicto de diseño: excepción de retención, biometría local cifrada, SFace, webcam del navegador | Arquitecto | — | Veredicto escrito y aprobado por el PO |
| T-050 | Modelo SFace + `cameraai/ai/faceid.py` (detectar, alinear, vector 128-d); `tools/fetch_models.py` y `models/NOTICE.md` | Codificador | T-049 | Prueba: misma persona > umbral y distinta < umbral con imágenes libres de derechos en `tests/assets`; licencia de SFace verificada y anotada |
| T-051 | Selección de ráfaga: filtros de calidad y elección ≤10 vectores (`cameraai/ai/faceburst.py`) | Codificador | T-050 | Pruebas con fotogramas borrosos, oscuros, con 2 rostros y de otra persona: se descartan; sobrevive solo lo bueno |
| T-052 | Tablas `employees`/`employee_faces` cifradas, exentas de purga, CRUD y auditoría | Codificador | T-049 | Prueba: dato de 20 h sigue tras la purga; el vector no es legible en el archivo SQLite |
| T-053 | Consentimiento versionado (`cameraai/consent.py`): texto, `policy_version`, registro de aceptación (fecha UTC, administrador que operó) | Codificador | T-049 | Sin aceptación explícita no se permite continuar; la aceptación queda guardada y auditada. Texto marcado **borrador** hasta cerrar T-005 |
| T-054 | Cliente del servidor (`register`, `faces`, `withdraw`) reutilizando `ingest.http_request` | Codificador | T-052 | Pruebas con servidor simulado: 200, 403, 409 `baja_solicitada`/`correo_en_uso`, 409 diez vectores, red caída; la clave no aparece en logs |
| T-055 | Endpoints `/api/employees` (alta con ráfaga multipart, lista, estado, baja, reintentar); solo admin; auditados | Codificador | T-051, T-052, T-053, T-054 | Pruebas de API: alta completa, rol no admin → 403, sin servidor → rechazo claro, sin imágenes en disco |
| T-056 | Baja con borrado local inmediato y aviso pendiente con reintento | Codificador | T-055 | Prueba: servidor caído → `baja_pendiente`, vector ya borrado; al volver, `withdraw delete:true` enviado una vez |
| T-057 | UI de la sección «Empleados»: lista con estados y baja con confirmación | UX/UI | T-055 | Verificado en navegador: lista, estados, baja |
| T-058 | UI del asistente de alta: datos, consentimiento, captura con webcam del navegador (selector de dispositivo, indicaciones, ráfaga, aceptadas/descartadas), envío | UX/UI | T-055 | Verificado en navegador con webcam real (Mac): alta completa contra servidor simulado |
| T-059 | Ampliar `tools/fake_ingest_server.py` con el contrato de empleados | Codificador | T-054 | El simulador aplica el contrato y rechaza campos extra |
| T-060 | QA de punta a punta y documentación (`docs/EMPLEADOS.md`, excepción de retención en `CLAUDE.md`) | QA, luego Documentador | todas | Evidencia de QA adjunta; documentación solo de lo verificado |

Paralelo posible: T-050/T-052/T-053 tras T-049; T-057 y T-058 en paralelo tras T-055.

## 5. Riesgos y pendientes
- **T-005 (legal) bloquea el uso con datos reales en clientes.** Se construye y prueba con personas de prueba.
- Los umbrales de calidad dependen de la webcam y la luz; hay que calibrarlos.
- `getUserMedia` solo funciona en `localhost` o HTTPS; si el administrador abre la app desde otro equipo por HTTP, la webcam estará bloqueada.
- Si un empleado trabaja en otro local, debe usar el mismo `external_id` (el administrador lo escribe en el segundo local). Definir cómo se ofrece en la UI.
- La precisión de SFace con selfies de webcam frente a cámaras de techo no está medida (Plan 2, T-074).
