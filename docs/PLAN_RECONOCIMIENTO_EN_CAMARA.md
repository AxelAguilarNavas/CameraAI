# Plan 2 — Reconocimiento facial en la cámara

Estado: **implementado salvo lo pendiente de T-061/T-064/T-074/T-076** (ver `TASKS.md` y `docs/RECONOCIMIENTO.md`). **Depende del Plan 1** (`faceid.py`, tablas de empleados, cliente del servidor).
Contrato: `CameraAI_Server/docs/CONTRATO_EMPLEADOS.md`.

## 1. Objetivo
Que CameraAI reconozca **solo a empleados inscritos** en sus cámaras, **incluidas las webcams USB o integradas**, y reporte al servidor sus estancias por zona (`POST /v1/stays`). Quien no esté inscrito no se identifica ni se guarda.

## 2. Decisiones ya tomadas
- Las webcams se incorporan **como cámaras del sistema** (visor, IA y reconocimiento), además de usarse en el alta (Plan 1). Demos en **macOS**; instalación final en **Windows o Linux**: el diseño no puede depender de un sistema operativo.
- Reconocimiento al inicio hasta identificar al mejor candidato (votos/promedio), luego **seguimiento (tracker)** conservando la identidad y **reverificación cada X segundos**.
- El servidor solo guarda y entrega; el reconocimiento ocurre en el agente. No viajan imágenes.
- Por cámara es **opt-in, apagado por defecto**, con confirmación de aviso/consentimiento (como T-035/T-038).

## 3. Diseño
**A. Webcams como cámaras.** Enumeración con ffmpeg por sistema (`avfoundation` en macOS, `dshow` en Windows, `/dev/video*` y `v4l2` en Linux). La cámara se guarda con `kind=webcam` y un identificador de dispositivo (sin IP ni credenciales) y entra a go2rtc con una fuente `ffmpeg:device?...#video=h264`; la sintaxis exacta por sistema se valida en el spike T-061. **Restricción:** en Windows y Linux la webcam suele admitir un solo lector; la interfaz debe avisarlo y, si la webcam ya es cámara del sistema, el alta usa un fotograma de ese flujo en lugar de `getUserMedia`. En macOS, `CameraAI.app` necesita `NSCameraUsageDescription` en su `Info.plist`.

**B. Reconocimiento.** Pipeline por cámara en el worker de IA:
1. **Sincronización:** `GET /v1/employees` al arrancar y cada N minutos; caché local cifrada; quien deja de aparecer se borra del equipo; se respetan `max_gap_seconds` y `excluded_zones`.
2. **Detección y tracker:** YOLOX da las personas; un tracker ligero (IoU y movimiento, sin dependencias nuevas) les da `track_id`.
3. **Identificación:** solo para tracks sin identidad o a reverificar, se busca un rostro de YuNet dentro de la caja de la persona, se calcula el vector y se compara (coseno) con la galería en memoria. Los resultados se acumulan por candidato.
4. **Confirmación:** se asigna el nombre con al menos N observaciones buenas, similitud sobre el umbral y ventaja sobre el segundo candidato. Si no, el track sigue anónimo (solo cuenta en el conteo agregado).
5. **Reverificación** cada X s; si contradice de forma sostenida se descarta el nombre. Tras cruces u oclusiones fuertes el track pasa a «a reconfirmar» y la estancia se cierra y reabre al confirmar. Una persona que sale y vuelve a entrar es un track nuevo.
6. **Estancias:** por empleado, cámara y zona (misma regla de pies de `zones.py`): abrir, actualizar `last_seen_at`, cerrar tras `max_gap_seconds` sin verlo; nunca en zonas excluidas. `stay_id` estable: `cam{cámara}-z{zona}-{persona}-{entrada}`. Estado persistente en SQLite para sobrevivir reinicios.
7. **Envío:** `POST /v1/stays` en lotes ≤500, con cursor y reintentos como `ingest.py`; las estancias aún no enviadas se conservan hasta 7 días (misma regla que T-048); lo confirmado y cerrado se purga.

Los umbrales (N, similitud, ventaja, X) son configurables y se calibran con la herramienta T-074. Nada de lo reconocido se guarda como imagen.

## 4. Tareas

| ID | Tarea | Ejecutor | Depende de | Criterio de aceptación (evidencia) |
|---|---|---|---|---|
| T-061 | **Spike:** comprobar en esta Mac que go2rtc + ffmpeg sirven la FaceTime como flujo (fuente, resolución, fps) y que el permiso de cámara funciona desde `CameraAI.app`; anotar la sintaxis para Windows y Linux | Codificador | — | Informe con comandos y capturas de la salida; imagen de prueba obtenida del flujo |
| T-062 | `cameraai/webcams.py`: enumeración multiplataforma con parsers | Codificador | T-061 | Pruebas con salidas de ffmpeg de macOS (real), Windows y Linux (muestras); en el Mac lista la FaceTime |
| T-063 | Cámaras tipo `webcam`: columna `device`, alta/edición, fuente go2rtc por sistema, sin credenciales; visor e IA de conteo funcionan | Codificador | T-062 | Prueba de API; en el Mac la webcam se ve en la rejilla y cuenta personas |
| T-064 | Permiso de cámara en `instalar.command` (`NSCameraUsageDescription`), detección del acceso exclusivo y notas de permisos para Windows/Linux | Codificador | T-061 | La app instalada pide permiso y funciona; con la webcam ocupada se muestra un error claro |
| T-065 | UI «Detectar cámaras web» en Agregar cámara, aviso de uso exclusivo y, en el alta de empleados, ofrecer fotograma del flujo del sistema | UX/UI | T-063, Plan 1 | Verificado en navegador en el Mac |
| T-066 | Sincronización `GET /v1/employees`: caché cifrada, borrado de quien sale, filtro por modelo, `max_gap_seconds`, `excluded_zones` | Codificador | Plan 1 | Pruebas con servidor simulado: baja o revocación elimina el vector local en el siguiente ciclo |
| T-067 | Galería en memoria y comparación por coseno, umbrales configurables | Codificador | T-066 | Pruebas con vectores sintéticos: acierta, rechaza desconocidos y exige ventaja sobre el segundo |
| T-068 | Tracker ligero (`cameraai/ai/tracker.py`) | Codificador | — | Pruebas con trayectorias simuladas: mantiene el id, no lo transfiere en cruces simples |
| T-069 | Acumulador de identidad: votos, confirmación, reverificación cada X s, «a reconfirmar» | Codificador | T-067, T-068 | Pruebas de escenarios: identificación, pérdida de rostro, contradicción, cruce |
| T-070 | Integración en el worker: rostro↔persona, solo tracks sin identidad o a reverificar; opt-in por cámara apagado por defecto | Codificador | T-069 | Con cámara simulada reconoce a una persona inscrita y no a un desconocido; CPU medida y registrada |
| T-071 | Gestor de estancias persistente (abrir/actualizar/cerrar, zonas, excluidas, `stay_id` estable) | Codificador | T-070 | Pruebas: cierre tras `max_gap_seconds`, reinicio no duplica, zona excluida no registra |
| T-072 | Envío `POST /v1/stays` con cursor, reintentos y retención (pendientes hasta 7 días) | Codificador | T-071 | Pruebas con servidor simulado: aceptadas, rechazadas por motivo, red caída y recuperación |
| T-073 | UI: interruptor por cámara con confirmación de aviso/consentimiento, panel «presentes ahora», ajustes de umbral y X | UX/UI | T-070 | Verificado en navegador |
| T-074 | `tools/calibrate_faces.py`: mide aciertos y falsos positivos con empleados de prueba y propone umbrales | Codificador | T-067 | Informe con tasas medidas en la Mac con la webcam |
| T-075 | Ampliar `fake_camera.py` y el servidor simulado: escenas con identidades que se cruzan y contrato de `stays` | Codificador | T-068 | Escenarios reproducibles usados por las pruebas de T-069/T-072 |
| T-076 | QA de punta a punta en el Mac con la webcam real y documentación (`docs/RECONOCIMIENTO.md`) | QA, luego Documentador | todas | Evidencia adjunta; lo no probado en Windows/Linux queda declarado |

Paralelo posible: bloque A (T-061…T-065) y bloque B (T-066…T-069) en paralelo; T-070 junta ambos.

## 5. Riesgos y pendientes
- **T-005 (legal) bloquea el uso en clientes**; la política de consentimiento sigue en borrador.
- **Windows y Linux no se prueban en el Mac de demo.** Los parsers se prueban con muestras, pero la instalación final necesita una prueba real en cada sistema antes de entregarse.
- **Precisión sin medir:** cámaras de techo, rostros pequeños y poca luz bajan el acierto de SFace. T-074 lo mide; si no alcanza, evaluar otro modelo (el servidor admite cambiar el modelo, pero obliga a reinscribir).
- **Intercambio de identidades** en cruces: se reduce con «a reconfirmar», pero no se elimina.
- **Carga de CPU:** reconocer solo tracks sin identidad o a reverificar es clave en equipos modestos; medirlo en T-070.
- Cobertura: sin cámara no hay registro; una estancia puede quedar abierta hasta `max_gap_seconds`.
