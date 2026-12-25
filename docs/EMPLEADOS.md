# Alta de empleados con consentimiento (plan 1)

Estado: implementado y verificado en pruebas automáticas y en el navegador con servidor simulado. **No probado** con el servidor real, con una webcam física ni en Windows/Linux. **T-005 (legal) sigue bloqueando su uso con datos reales en clientes**; el texto del consentimiento es un borrador.
Plan: `PLAN_FLUJO_ALTA_EMPLEADOS.md`. Contrato con el servidor: `CameraAI_Server/docs/CONTRATO_EMPLEADOS.md`.

## Qué hace
Botón **Empleados** (solo administradores): lista de perfiles y asistente de alta en 4 pasos.
1. **Datos:** nombre, correo y teléfono opcionales, id opcional (si la persona trabaja en otro local, se escribe el mismo id).
2. **Consentimiento:** texto versionado (`cameraai/consent.py`, `cai-v1-borrador`); la propia persona marca la casilla.
3. **Captura:** webcam del navegador (selector de dispositivo), ráfaga de 17 fotogramas con indicaciones de pose; se revisa la calidad y se puede repetir.
4. **Envío:** `register` y luego un `faces` por vector al servidor configurado en Configuración.

## Reglas
- **Las imágenes nunca se guardan ni se envían:** se procesan en memoria. Solo quedan vectores de 128 números (SFace + YuNet, modelo `sface` versión `2021dec`).
- **Calidad** (`cameraai/ai/faceburst.py`): se descartan fotogramas borrosos, oscuros, con demasiada luz, rostro pequeño o cortado, de perfil, con más de un rostro o de otra persona; se conservan hasta 10 vectores variados. Mínimo 3. Los umbrales son iniciales y deben calibrarse con la webcam real.
- **Perfiles permanentes:** tablas `employees`, `employee_faces` y `employee_withdrawals`. **No se les aplica la retención de 16 h** (T-047/T-048); se conservan hasta la baja administrativa. Nombre, contacto y vectores van cifrados (Fernet, la misma clave maestra que las credenciales de cámaras). La auditoría registra el id del empleado, nunca el nombre.
- **El alta exige servidor:** sin servidor configurado o si no responde, no se guarda nada. Si `register` funciona pero falla un `faces`, el perfil queda «registrado» y el botón de reintento envía solo los vectores pendientes.
- **Editar contacto:** `PUT /api/employees/{id}` (solo administradores; botón del lápiz en la lista). Cambia nombre, correo y teléfono sin repetir rostro ni consentimiento. Primero reenvía `register` al servidor con el mismo `external_id` y el consentimiento ya aceptado (idempotente: actualiza datos); solo si responde 200 se guarda en el equipo, así ambos lados no quedan distintos. Si falla (sin red, 409 `correo_en_uso` o `baja_solicitada`) no se cambia nada aquí y se muestra el motivo. Sin cambios no se llama al servidor. La auditoría anota `empleado_edicion` con el id, nunca los datos.
- **Sincronización con el servidor (manual y diaria):** botón «Sincronizar con el servidor» (`POST /api/employees/sync`, solo administradores) y, sola, **todos los días a las 3:00 (hora del negocio)**. Usa `GET /v1/employees?model=sface&model_version=2021dec`. El servidor es la fuente compartida entre locales, así que se **importa el 100 % de sus empleados autorizados con sus vectores** (para reconocerlos aquí); el servidor no entrega correo ni teléfono, y solo da el nombre de quienes aún no tienen vectores. Reglas por persona:
  - Está en el servidor y no aquí → se importa (`source=servidor`, vectores cifrados, nombre = su id si el servidor no lo da). Si tiene consentimiento pero aún no vectores → «Falta capturar rostro». Vectores de otro modelo se ignoran y se avisa.
  - Está en ambos con vectores distintos → **gana el servidor** (otro local pudo reemplazarlos) y se sustituyen los locales.
  - Solo hay vectores aquí y el servidor tiene consentimiento sin vectores → se reenvían.
  - Inscrito aquí y el servidor ya no lo autoriza (baja o revocación) → se borran sus vectores y queda «Revocado en el servidor»; si era importado, se quita del equipo.
  - Los importados no se editan ni se dan de baja desde aquí (la baja revocaría a la persona en todos los locales); eso se hace donde se inscribió.
  La sincronización diaria no corre sin servidor configurado. Si falla, reintenta **hasta 2 veces más** con una espera aleatoria de 30 s a 20 min entre intentos; si los 3 fallan, queda `empleado_sync_agotada` en la auditoría y espera al día siguiente. Si el equipo estaba apagado a las 3:00, se pone al día al arrancar. Se anota el resultado de la última (pantalla de empleados) y `empleado_sync` en la auditoría con conteos, sin datos personales. La respuesta del servidor incluye todos los vectores; el cliente la lee hasta 20 MB (miles de empleados).
- **Baja:** borra de inmediato el perfil y los vectores del equipo y avisa al servidor con `withdraw` (`delete:true`). Si el servidor no responde, queda anotado solo el id y se reintenta cada 5 min, al abrir la lista y con el botón. Un alta nueva con ese mismo id primero avisa la baja anterior.
- Rutas `/api/employees*` solo para administradores, con cabecera anti-CSRF y auditoría.

## Pruebas
`python -m pytest tests/test_employees.py -q` (28 pruebas; requieren `python tools/fetch_models.py rostros`). Servidor simulado: `tools/fake_ingest_server.py` (ahora también simula `register`, `faces` y `withdraw`).
