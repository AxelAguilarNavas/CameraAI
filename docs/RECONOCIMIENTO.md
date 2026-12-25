# Reconocimiento de empleados en la cámara (plan 2)

Estado: implementado y verificado con pruebas automáticas (incluida la canalización completa con los modelos reales de rostros sobre escenas simuladas) y con la interfaz en el navegador usando un servidor de demostración. **No probado:** captura real de la webcam FaceTime desde `CameraAI.app` (macOS pidió un permiso de cámara que no se pudo conceder desde la sesión de desarrollo), Windows, Linux, el servidor real, la precisión con rostros reales en cámaras de techo, y ninguna tarea está verificada por QA. **T-005 (legal) sigue bloqueando su uso con datos reales en clientes.**
Plan: `PLAN_RECONOCIMIENTO_EN_CAMARA.md`. Contrato con el servidor: `CameraAI_Server/docs/CONTRATO_EMPLEADOS.md` (`GET /v1/employees`, `POST /v1/stays`).

## Qué hace
Identifica **solo a empleados inscritos** (con consentimiento) en las cámaras donde el administrador lo activa y reporta al servidor cuánto tiempo estuvo cada uno en cada zona. Quien no está inscrito no recibe nombre y no se guarda: solo cuenta en el conteo agregado de siempre. El servidor únicamente guarda; el reconocimiento ocurre aquí. **Nunca viajan ni se guardan imágenes ni vectores en las estancias.**

## Webcams como cámaras del sistema
- **Agregar cámara → «Detectar cámaras web»** lista los dispositivos y los da de alta con `kind=webcam` y un identificador de dispositivo (sin IP ni credenciales; en la columna `ip` queda el marcador `webcam`). Una webcam solo permite cambiar el nombre.
- `cameraai/webcams.py` enumera por sistema con ffmpeg: **macOS** `avfoundation` (probado con la FaceTime de esta Mac; omite capturas de pantalla y audio), **Windows** `dshow` (formato antiguo y nuevo; probado con muestras), **Linux** `/sys/class/video4linux` y `/dev/video*` (probado con muestras; ignora nodos de metadatos). El identificador guardado es el nombre (macOS/Windows) o la ruta (Linux); al abrir se vuelve a resolver el índice actual.
- Fuente go2rtc: `ffmpeg:device?video=…&video_size=1280x720&framerate=15#video=h264`. **La sintaxis exacta por sistema sigue sin validarse con go2rtc real** (T-061). El flujo secundario reutiliza el principal por la re-emisión RTSP local, para que la webcam tenga un solo lector.
- **Uso exclusivo:** en Windows/Linux la webcam suele admitir un solo lector; la interfaz lo avisa y, si la webcam ya es cámara del sistema, el alta de empleados ofrece «(cámara del sistema)» en el selector y usa fotogramas de ese flujo en vez de `getUserMedia`. Si no está conectada o no hay permiso, el alta/prueba lo dice (veredicto ROJO).
- **macOS:** `instalar.command` añade `NSCameraUsageDescription` al `Info.plist` de `CameraAI.app`. Pendiente comprobar que el permiso se concede al subproceso ffmpeg de go2rtc al abrir la app instalada.

## Cómo reconoce (por cámara, en el worker de IA)
1. **Sincronización:** `GET /v1/employees` al arrancar la sincronización diaria de las 3:00 **y cada 15 min mientras haya alguna cámara con reconocimiento**. Guarda `max_gap_seconds` y `excluded_zones` (estado `emp_policy`). Quien deja de aparecer pierde su vector local; el worker relee la galería cada 30 s, así una baja o revocación deja de reconocerse y cierra su estancia en ese plazo. El «caché cifrado» es la tabla de empleados ya existente (Fernet).
2. **Detección y seguimiento:** YOLOX da las personas; `ai/tracker.py` (IoU contra la caja predicha, sin dependencias nuevas) les da `track_id` y marca `crossed` cuando dos personas se solapan o la asignación es ambigua.
3. **Identificación:** solo los tracks sin identidad o a reverificar buscan un rostro (YuNet dentro de la parte alta de su caja); se calcula el vector (SFace) y se compara por coseno con la galería en memoria (`ai/gallery.py`). Con reconocimiento activo el worker lee el flujo **principal** (los rostros necesitan resolución).
4. **Confirmación** (`ai/identity.py`): nombre solo con ≥ `min_obs` observaciones buenas del mismo candidato, similitud ≥ umbral y ventaja ≥ `margin` sobre otra persona. Un rostro pequeño o dudoso no cuenta como evidencia a favor ni en contra.
5. **Reverificación:** cada `reverify_s` s. `contradict_n` contradicciones seguidas descartan el nombre. Tras un cruce el track pasa a «a reconfirmar»: se suspende el nombre, se cierra la estancia y se reabre al confirmar. Un mismo nombre en dos personas a la vez suspende a ambas. Quien sale y vuelve es un track nuevo; si regresa dentro de `max_gap` continúa su estancia.
6. **Estancias** (`ai/stays.py`, tabla `stays`): por empleado, cámara y zona (los pies, misma regla que `zones.py`). **Solo se registra en las zonas con «Rostro» activado** (Configuración de zonas → Medir → Rostro, con confirmación de aviso/consentimiento; nunca en zonas «no contar»); si la cámara tiene zonas pero ninguna con «Rostro», no se registra a nadie. Sin zonas de conteo, la cámara entera es la zona 0 «Toda la cámara» (**por confirmar con el servidor que acepta `zone_id` 0**). `stay_id = cam{cámara}-z{zona}-{persona}-{entrada}`. Se cierra tras `max_gap` sin verlo, al verlo en otra zona o al perder la identidad; nunca en zonas excluidas; sobrevive reinicios y una abierta tras un apagado largo se cierra donde se vio por última vez. Una abierta solo se marca para reenvío cada ≥ 30 s.
7. **Envío** (`stays_sync.py`): `POST /v1/stays` cada minuto en lotes ≤ 500 usando el mismo transporte que `ingest.py`. Lo pendiente es lo marcado `dirty` (hace de cursor). Red caída, 401, 429 o respuesta rara → se conserva y se reintenta; rechazos con motivo definitivo (`persona_no_autorizada`, `zona_excluida`, …) se descartan y se cuentan; lo pendiente se conserva **hasta 7 días**; lo confirmado y cerrado se purga. La baja de un empleado borra también sus estancias locales.

## Opt-in, consentimiento y privacidad
- **Por cámara, apagado por defecto.** Activar exige: sesión de administrador, IA de conteo activa, modelos de rostros instalados, al menos un empleado inscrito y confirmar el aviso (la UI pide confirmación; la API exige `acknowledged: true`). Queda `reconocimiento_on/off` en la auditoría.
- No se guardan imágenes, rostros ni vectores de personas no inscritas; los fotogramas se procesan en memoria. «Presentes ahora» (`recog_present`) solo guarda el último instante (se oculta lo de más de 15 s y se limpia al apagar).
- Las estancias son datos por persona (nombre/id, zona, horas): a diferencia de los conteos agregados, **sí identifican a empleados inscritos**. Ver `CLAUDE.md`.

## Interfaz
- Agregar cámara → **Detectar cámaras web**.
- Panel de información de la cámara (ⓘ) → **Reconocer empleados** (interruptor con confirmación y lista de presentes de esa cámara).
- Configuración de zonas (por cámara) → **Medir → Rostro**: activa el reconocimiento dentro de cada zona dibujada. Al guardar, si la cámara aún no tenía el reconocimiento encendido, se enciende (exige confirmar el aviso, IA de conteo activa, modelos de rostros y ≥1 empleado inscrito; si falta algo, el guardado se rechaza con el motivo). El empleado identificado se muestra con su nombre bajo su recuadro en el visor (solo a usuarios con sesión; no se guarda).
- Los umbrales ya no tienen pantalla: se cambian por API (`GET/PUT /api/recognition/config`, se aplican en < 30 s).
- API: `GET /api/webcams`, `GET/POST /api/cameras/{id}/recognition`, `GET /api/recognition/present`, `GET/PUT /api/recognition/config`, `POST /api/recognition/flush`.

## Umbrales (`RecogConfig`)
`similarity` 0.363 (referencia de SFace), `margin` 0.05, `min_obs` 3, `reverify_s` 10, `contradict_n` 3, `check_every_s` 0.7, `min_face_px` 40, `min_face_score` 0.7. **Son iniciales y no están calibrados con rostros reales de cámara.** Calibrar con `tools/calibrate_faces.py` (fotos por persona en carpetas; con `--capturar NOMBRE` toma fotos de la webcam): imprime acierto, confundidos y desconocidos con nombre por umbral y propone el de mayor acierto con el índice de falsos pedido. Si SFace no alcanza (techo, rostros pequeños, poca luz) habría que evaluar otro modelo, lo que obliga a reinscribir.

## Medición de CPU (T-070)
En esta Mac (CPU, sin aceleración), con una escena simulada de 2 personas que se cruzan, 200 fotogramas 1280×720: **≈ 3,7 ms de reloj por fotograma** con la lógica «solo si hace falta» (≈ 10 ms de CPU por fotograma entre hilos), frente a **≈ 136 ms** por fotograma si se detectaran y vectorizaran rostros en cada cuadro. No incluye YOLOX ni la decodificación del flujo principal; la carga real con una cámara física no se midió.

## Pruebas
`python -m pytest tests/test_recognition.py -q` (42 pruebas: parsers de webcams con la salida real de macOS y muestras de Windows/Linux, tracker, galería, identidad, estancias, envío con servidor simulado, canalización con modelos reales sobre `tools/fake_scene.py`, API y calibración). Las pruebas con rostros requieren `python tools/fetch_models.py rostros`. Herramientas: `tools/fake_scene.py` (escenas `walk`/`cross`/`still` reproducibles, a video con `--out`), `tools/fake_camera.py --video`, `tools/fake_ingest_server.py` (ahora con `POST /v1/stays` y `excluded_zones`).

## Límites conocidos
- Sin cámara no hay registro; una estancia puede quedar abierta hasta `max_gap`.
- El intercambio de identidades en cruces se reduce con «a reconfirmar», pero no se elimina.
- El tracker es simple (sin apariencia): en multitudes densas o cámaras cenitales puede perder ids; el efecto es perder el nombre, no inventarlo.
- Windows y Linux no se probaron; hace falta una prueba real en cada sistema antes de entregar.
