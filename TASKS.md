# Tablero de tareas — CameraAI

Estados: `pending → in_progress → blocked → done → verified`

Propiedad: solo **PO** y **Planificador** crean tareas o las pasan a `blocked`.
Solo **Codificador/UX-UI** pasan `in_progress → done`. Solo **QA** pasa a
`verified`, con evidencia adjunta.

| ID | Tarea | Ejecutor | Estado | Criterio de aceptación / Evidencia |
|---|---|---|---|---|
| T-001 | Script de auditoría multimarca (`audit_camaras.py`) | Codificador | done | Ejecutado contra Xiaomi C200 (ROJO) y Arenti O3 (VERDE, H.264 2560x1440). Pendiente verificación formal de QA |
| T-002 | Escribir `ARQUITECTURA.md` (capas edge/nube, ingesta RTSP/ONVIF, límites de módulos) | Arquitecto | pending | Documento aprobado por el PO, cubre atomicidad, reutilización y seguridad |
| T-003 | Prueba con una Hikvision real (ISAPI + RTSP) y clasificar semáforo | Codificador | pending | Reporte `resultado_*.csv` con veredicto y modelo/firmware reales |
| T-004 | Prueba de estabilidad del stream (≥24 h: cortes, FPS reales, CPU) | Codificador | pending | Log con cortes y FPS medidos; depende de T-003 o de la Arenti |
| T-005 | Postura legal sobre reconocimiento facial/placas por país | PO (decisión de negocio) | blocked | Pregunta abierta: ¿en qué países opera Servitecsa y qué consentimiento exige cada uno? |
| T-006 | Informe de Fase 1 (semáforo por cámara + arquitectura recomendada) | Documentador | pending | Depende de T-003, T-004 y T-005 verificadas |
| T-007 | Spike visor: go2rtc + Arenti en navegador (video+audio, latencia, códec de audio) | Codificador | done | Spike OK con cámara simulada (H.264 720p + AAC): WebRTC conectado, video 1280x720@15fps y audio Opus recibido en el navegador. **Falta con la Arenti real** (requiere usuario/clave) |
| T-008 | Decisiones de arquitectura del visor (gateway, stack, auth, cifrado) | Arquitecto | pending | Depende de T-007 y T-002; veredicto aprobado por el PO |
| T-009 | Extraer módulo compartido de `audit_camaras.py` sin cambiar su comportamiento | Codificador | done | Módulo `cameraai/probe.py` compartido; `audit_camaras.py` es un envoltorio. Prueba `test_cli_audit_camaras_sigue_funcionando` |
| T-010 | Descubrimiento WS-Discovery (ONVIF) | Codificador | done | `discovery.ws_discovery` + parser probado; con la Arenti real respondió en algunas ejecuciones y en otras no (intermitente); el escaneo cubre la ausencia |
| T-011 | Descubrimiento por escaneo de puertos (respaldo) | Codificador | done | Escaneo de puertos con precalentamiento ARP: encontró la Arenti (192.168.3.71, puertos 8000/8554) en la red real, sin falsos positivos (router excluido). 6-15 s |
| T-012 | Registro de cámaras con credenciales cifradas + API CRUD | Codificador | done | Registro SQLite con credenciales Fernet; prueba confirma que no hay claves en claro en el archivo ni en respuestas de la API |
| T-013 | Autenticación de la app (login/sesión) | Codificador | done | Login scrypt, sesión HttpOnly/SameSite, anti-CSRF, bloqueo por fuerza bruta; pruebas automáticas |
| T-014 | Integración con gateway y proxy autenticado | Codificador | done | Gateway go2rtc + proxy autenticado; WebRTC, captura JPEG y re-emisión RTSP local verificados |
| T-015 | UI: lista, descubrir, credenciales, estados | UX/UI | done | UI de lista, búsqueda, alta y estados probada en navegador |
| T-016 | UI: visor video+audio, controles básicos, reconexión | UX/UI | done | Visor con video+audio, silencio/volumen, pantalla completa, reconexión (probada reiniciando la cámara simulada) |
| T-017 | Selector de calidad principal/secundaria | Codificador, luego UX/UI | done | Selector principal/secundaria; rejilla usa secundaria (640x360@10fps verificado) |
| T-018 | Endpoint de captura JPEG | Codificador | done | Endpoint de captura JPEG con sesión; prueba automática |
| T-019 | Botón de captura en el visor | UX/UI | done | Botón de captura en el visor (descarga de imagen); no se probó la descarga en navegador |
| T-020 | PTZ por ONVIF/ISAPI (capacidades y comandos) | Codificador | done | PTZ ONVIF implementado; **no verificado en hardware** (solo servidor ONVIF simulado); velocidades acotadas |
| T-021 | Panel PTZ condicional | UX/UI | done | Panel PTZ condicional (oculto si la cámara no lo declara); verificado oculto con la cámara sin PTZ |
| T-022 | Pruebas de seguridad y auditoría del visor | QA + Arquitecto | pending | Depende de fases B y C |
| T-023 | Empaquetado, arranque y guía de uso | Codificador | pending | Depende de T-022 |
| T-024 | Documentación del visor en `docs/` | Documentador | pending | Depende de T-022 |
| T-025 | Rejilla de varias cámaras (celda reutilizable, sub-stream por celda) | UX/UI | done | Rejilla 1x1, 2x2, 3x2, 3x3 con celda reutilizable; verificado 2x2 con una cámara |
| T-026 | Medición de carga y tope de cámaras simultáneas (valida o corrige las especificaciones estimadas de PLAN_VISOR_WEB.md §7) | Codificador | done | Medido con `tools/benchmark.py` en esta M1 (solo IA): nano ~117-147 inf/s (~27 cám@5fps); s CoreML ~39-42 inf/s (~8 cám); s CPU ~8-11 inf/s (~2 cám). No incluye decodificación ni gateway; solo con una fuente de video |
| T-027 | Punto de enganche de IA: re-emisión RTSP local y lectura de prueba con OpenCV | Codificador | done | Re-emisión RTSP local `rtsp://127.0.0.1:18554/camN_sub`; el worker de IA la lee con OpenCV sin credenciales |
| T-028 | POC IA: conteo de personas presentes (detector pequeño sobre el enganche local), con medición de precisión | Codificador | done | Conteo: autobús=4 y 2 personas = 2 con YOLOX-s; end-to-end con cámara simulada mostrando 4 en el visor con cajas. **Falta medir precisión con ≥50 fotogramas reales** de la cámara real |
| T-029 | Hoja de ruta de IA: validar prioridad de iteraciones y requisitos (POS, ángulos, dataset) | Arquitecto + PO | pending | Depende de T-028; ver PLAN_VISOR_WEB.md §8 |
| T-030 | Informe de descubrimiento exportable (hallazgos + semáforo) para reuniones de venta | Codificador, luego UX/UI | done | Informe CSV exportable sin claves; prueba automática y botón en la ventana de búsqueda |

**Alcance del primer POC:** T-007, T-008, T-009, T-012, T-013, T-014, T-010, T-011, T-030, T-015, T-016, T-027, T-028, T-026, T-022 (ver PLAN_VISOR_WEB.md §10).
| T-031 | Contrato entre servicios, configuración portable y almacén de credenciales multiplataforma | Codificador | done | Rutas portables y cifrado Fernet con clave en variable o archivo 0600. **Pendiente:** integración con llavero del sistema |
| T-032 | Capa de inferencia portable (ONNX Runtime) y exportación de modelos candidatos | Codificador | pending | Depende de T-028 |
| T-033 | Comando `doctor` de diagnóstico de hardware y red | Codificador | done | `python -m cameraai doctor` verificado en este Mac |
| T-034 | Lanzador multiplataforma y pruebas en macOS, Linux y Windows | Codificador | done | Lanzador `python -m cameraai run` en macOS. **Sin probar en Linux/Windows** |
| T-035 | Estimación aproximada de edad y género por persona (opt-in por cámara) y panel de información del agente de IA | Codificador, luego UX/UI | done | YuNet (MIT) + age-gender-retail-0013 (Apache-2.0, convertido a ONNX). Apagado por defecto, sin guardar imágenes ni vectores; en BD solo agregados por rango. 51 pruebas automáticas; verificado en navegador con imagen de referencia. **Sin medir la precisión en escena real; la política legal sigue en T-005 (blocked).** |
| T-036 | Zonas de conteo/ignorado dibujables sobre la imagen, con conteo por zona | Codificador, luego UX/UI | done | Editor en la celda, API validada (máx. 20 zonas), filtrado en el worker por la posición de los pies. 12 pruebas automáticas nuevas; verificado en navegador (zona «ignorar»: 2 → 1 persona, «fuera de zona: 1»). **Sin probar con la Arenti real.** |
| T-037 | Mapa de calor (presencia acumulada en cuadrícula 32x18) y modo `run --reload` para desarrollo | Codificador, luego UX/UI | done | Solo se guardan números por celda (7 días, cubetas de 10 min). `--reload` verificado: cambia el pid del servidor, no deja procesos huérfanos y se cierra con Ctrl+C/TERM. **Sin servicio permanente (decisión del usuario).** |
| T-038 | Configuración de zonas (personas / sexo / edad por zona), historial por zona cada 10 s–10 min con desglose completo, gráfico y CSV; tooltips en el menú de la cámara | Codificador, luego UX/UI | done | 74 pruebas automáticas (11 nuevas); verificado en navegador con dos zonas de configuración distinta y registros cada 10 s en BD y CSV. **Sin probar con la Arenti real; precisión de edad/sexo sin medir en escena.** |
| T-039 | POC detección de palabras (mal sonantes / específicas) en el audio en vivo: Vosk + modelo español, proceso `audio_worker`, eventos en el panel (i), CSV | Codificador, luego UX/UI | done | 78 pruebas automáticas (4 nuevas); verificado de extremo a extremo con cámara simulada y voz sintética (4/4 palabras). **Sin probar con la Arenti real (¿entrega audio por RTSP?); precisión con ruido real sin medir; T-005 (legal) sigue bloqueando su uso en clientes.** |
| T-040 | Instalador macOS (`instalar.command`) que crea `CameraAI.app` con logo y nombre en `~/Applications` (Launchpad), `iniciar.sh`/`detener.sh`, `desinstalar.command`; color por zona (T-038 ampliada); repositorio git local | Codificador | done | Probado en una carpeta de prueba y en esta Mac: lanzador con PATH mínimo, reutiliza servidor en marcha, detener limpio. **Sin probar en otra Mac ni abriendo desde el Launchpad con clic real; no subido a GitHub.** |
| T-041 | Sección «Configuración» de la app: nombre del local (se muestra en la cabecera), servidor receptor de eventos (IP o nombre, con puerto opcional, validado) y frecuencia de envío (slider de 5 min a 24 h); tabla `settings`, `GET/PUT /api/settings` (solo admin, auditado) | Codificador y UX/UI | done | 98 pruebas automáticas (18 nuevas); verificado en el navegador (modal, error de servidor inválido, guardado, persistencia tras recargar). **Solo guarda la configuración: el envío de eventos al servidor NO está implementado (falta el servidor y el contrato, ver `docs/DATOS_EVENTOS_PARA_SERVIDOR.md`).** |
| T-042 | Editar la información de cada cámara desde el selector (lápiz): nombre, IP, marca, tipo, puertos, usuario/clave (vacío = conservar) y URL RTSP; `PUT /api/cameras/{id}` parcial, vuelve a probar la cámara solo si cambia la conexión y rehace sus streams; auditado | Codificador y UX/UI | done | 108 pruebas automáticas (7 nuevas); verificado en el navegador (formulario precargado, cambio de nombre) y por API (IP sin respuesta → 422 sin cambios). **Igual que el alta, solo el veredicto ROJO se bloquea: un cambio de puerto con ONVIF vivo puede quedar en ámbar.** |

**Pendientes del POC** (no hechos): T-008 (veredicto formal del Arquitecto sobre las decisiones tomadas), T-022 (QA y auditoría de seguridad formal), T-023 (empaquetado Docker/instalador), T-024 (documentación en `docs/`), T-029 (validar hoja de ruta de IA).
**Ninguna tarea está `verified`:** esa transición es de QA y aún no ha intervenido; los estados `done` llevan la evidencia de las pruebas del Codificador.
