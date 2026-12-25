# Plan de implementación — Visor web de cámaras (CameraAI)

**Objetivo (PO):** una página web que, desde la red local, descubra las cámaras
disponibles, deje elegir una, reproduzca su **video y audio** en el navegador y
ofrezca **controles básicos**.

**Encaje en el proyecto:** herramienta de campo de la Fase 1 (valida visualmente
lo que `audit_camaras.py` ya valida por consola) y base de la Fase 2 (la misma
ingesta alimentará la analítica de IA).

Estado: **plan, sin implementar.** Las partes marcadas *(por verificar)* son
supuestos técnicos que la tarea T-007 debe confirmar antes de comprometer el diseño.

---

## 1. El problema técnico central

Los navegadores **no reproducen RTSP**, y una página web **no puede** descubrir
equipos de la red (no hay multicast UDP ni escaneo de puertos desde el navegador).
Por eso hacen falta tres piezas:

| Pieza | Función |
|---|---|
| **Backend en la red local** | Descubre cámaras, guarda credenciales, habla ONVIF/ISAPI (PTZ, info) |
| **Gateway de streaming** | Convierte RTSP → WebRTC/MSE (audio y video en el navegador, baja latencia) |
| **Frontend web** | Lista, visor y controles |

### Opciones de gateway

| Opción | A favor | En contra |
|---|---|---|
| **go2rtc** *(recomendada, por verificar versión)* | Un solo binario; entrada RTSP/ONVIF; salida WebRTC, MSE, HLS, MJPEG; transcodifica audio con ffmpeg | Proyecto externo; hay que vigilar actualizaciones |
| MediaMTX | Maduro; RTSP→WebRTC/HLS | Menos flexible en audio/códecs |
| Backend propio con ffmpeg → HLS | Sin dependencias de terceros | Latencia de 5–15 s; más código |

### Códecs: el riesgo principal
- **Video H.265** (frecuente en Hikvision) no lo reproduce WebRTC en la mayoría de navegadores. Mitigación: usar el sub-stream (`/102`, suele ser H.264) o transcodificar.
- **Audio AAC** no lo admite WebRTC; **G.711 (PCMA/PCMU)** y **Opus** sí. Mitigación: go2rtc transcodifica a Opus/AAC con ffmpeg si hace falta.
- La Arenti O3 ya probada entrega **H.264 2560×1440**; su códec de audio **aún no se ha medido** (primer paso de T-007).

---

## 2. Arquitectura propuesta *(a validar por el Arquitecto, T-008)*

```
Navegador ──HTTPS/WebSocket──▶ Backend (Python, FastAPI)
   ▲                              ├─ /api/discover   (WS-Discovery + escaneo)
   │                              ├─ /api/cameras    (registro, credenciales cifradas)
   │                              ├─ /api/cameras/{id}/ptz|snapshot|streams
   │                              └─ proxy autenticado ▶ go2rtc (solo localhost)
   └── WebRTC/MSE ◀────────────────────────────────── go2rtc ◀── RTSP ── Cámaras
```

Principios:
- **Las credenciales de las cámaras nunca llegan al navegador.** El navegador solo ve ids de cámara y URLs de stream que el backend firma/autoriza.
- go2rtc escucha solo en `127.0.0.1`; el único punto de entrada es el backend.
- El backend reutiliza los módulos de `audit_camaras.py` (ONVIF, ISAPI, enmascarado de URL, pruebas RTSP). Primera tarea de refactor: extraerlos a un módulo compartido en lugar de copiarlos.
- Frontend sin build complejo al inicio (HTML + JS modular); decisión final del stack en T-008.

### 2.1 Decisiones que condicionan el diseño (confirmadas por el PO)

**Se ejecuta en una PC que también correrá IA local (computer vision).**
- El gateway es la **única conexión a cada cámara** (las cámaras tienen límite de conexiones RTSP). Navegador y motor de IA consumen la copia que reparte el gateway, nunca la cámara directamente.
- El gateway ofrece una **re-emisión RTSP local** (`rtsp://127.0.0.1:…/cam_<id>`) solo en localhost: ese es el **punto de enganche de la IA**. La IA lee de ahí con OpenCV/ffmpeg sin tocar credenciales ni el visor.
- La IA debe usar el **sub-stream** (menor resolución, H.264) para detección continua, y el stream principal solo bajo demanda. Esto evita competir con el visor por CPU/GPU.
- Cuidado con la carga: transcodificar video para el navegador y correr inferencia en la misma PC compiten por recursos. Por eso se prefiere **no transcodificar** (pasar H.264 tal cual) siempre que sea posible. El dimensionamiento (CPU/GPU/RAM) se mide en el spike y se documenta.
- La app es un proceso aparte de la IA: el visor no debe romperse si la IA se detiene, ni al revés.

**Rejilla de varias cámaras (preparada, no entregada en v1).**
- El visor se construye como un **componente de "celda de video" reutilizable**: el visor de una cámara es una rejilla de 1×1. Así la rejilla 2×2, 3×3… solo agrega diseño.
- En la rejilla se usa el **sub-stream** de cada cámara y el principal solo en la celda ampliada.
- Las APIs y el registro ya manejan N cámaras desde el principio; ningún módulo asume una sola.
- Tope de cámaras simultáneas definido por la medición de carga (T-007), no por suposición.

**Solo la cámara disponible (Arenti O3) para pruebas.** PTZ no se puede verificar: T-020/T-021 se implementan pero quedan marcadas "no verificado en hardware real" hasta contar con una cámara PTZ, y el panel PTZ permanece oculto en cámaras sin PTZ.

**Sin acceso desde fuera de la red local.** La app escucha solo en `localhost` o en la LAN por opción explícita.

**Audio solo en vivo, sin grabar ni almacenar.** Se comprueba en QA que no se escriba audio a disco.

**Gestión de usuarios a futuro.** v1 tiene un administrador, pero el modelo de datos nace con **tabla de usuarios y campo de rol** (hash de contraseña con argon2/bcrypt, sesiones, registro de auditoría con id de usuario), para que añadir gestión de usuarios no obligue a rehacer la base.

### Descubrimiento (dos mecanismos)
1. **WS-Discovery de ONVIF**: sonda UDP multicast a `239.255.255.250:3702`; devuelve equipos ONVIF con su dirección. Se puede hacer con la biblioteca estándar.
2. **Escaneo de puertos como respaldo** en la subred local: 554, 8554, 8000, 80, 443, 8080. Necesario porque la Arenti respondió por ONVIF en el puerto 8000 y otras cámaras no anuncian WS-Discovery.

Descubrir ≠ poder ver: una cámara descubierta queda "pendiente de credenciales" hasta que el usuario ingresa usuario y clave. Las pruebas ya hechas muestran que aun con la cámara en la red, ONVIF/RTSP pueden estar desactivados (Xiaomi) o requerir activarse (Arenti), y el visor debe explicarlo, no solo fallar.

### Controles básicos (alcance v1)
| Control | Cómo | Disponibilidad |
|---|---|---|
| Reproducir / detener | Cliente | Siempre |
| Silenciar / volumen | Cliente (el audio llega con el stream) | Si la cámara tiene audio |
| Pantalla completa | Cliente | Siempre |
| Calidad principal / secundaria | Cambia entre `/101` y `/102` | Si hay 2 streams |
| Captura (snapshot) | Cliente (canvas) o endpoint JPEG de go2rtc | Siempre |
| **PTZ** (mover, zoom, presets) | ONVIF PTZ o ISAPI en Hikvision | **Solo si la cámara lo declara**; si no, el panel no se muestra |
| Estado | Latencia, códec, resolución, reconexión automática | Siempre |

**Fuera de alcance v1:** grabación y reproducción de archivo, audio bidireccional (hablar a la cámara), gestión de usuarios con roles, acceso desde Internet y la analítica de IA en sí (v1 solo deja el punto de enganche, ver §2.1). Cada uno puede ser una tarea posterior. La **rejilla de varias cámaras** no se entrega en v1 pero el diseño ya la contempla (ver §2.1).

---

## 3. Seguridad y privacidad (no negociables)

- **Login obligatorio** en la app (ver video y audio de un local es información sensible); sesiones con expiración. Escucha solo en `localhost` por defecto; abrir a la LAN es opción explícita.
- **Credenciales de cámaras cifradas en reposo** (clave maestra por variable de entorno o llavero del sistema); nunca en el repo, logs ni respuestas de la API. URL RTSP siempre enmascaradas.
- **Protección contra SSRF:** descubrir y agregar cámaras solo en rangos de IP privados; validar IP y puertos.
- **Cuentas de cámara de solo lectura** salvo para PTZ, que pedirá permiso de operador; se explica al usuario.
- **Sin exposición a Internet:** acceso remoto solo por VPN/túnel (otra fase).
- **Audio:** escuchar o grabar audio de un local puede estar regulado (consentimiento, aviso). Es una decisión legal pendiente junto con T-005; hasta resolverla, el audio se reproduce en vivo pero **no se graba ni almacena**.
- Registro de auditoría: quién vio qué cámara y cuándo (sin guardar video).
- Revisión de seguridad independiente al final (T-022).

---

## 4. Fases y tareas

Ejecutores y dependencias según el equipo. Todas las tareas pasan por QA antes de `verified`.

| Fase | Tarea | Ejecutor | Depende de | Criterio de aceptación (evidencia que QA exige) |
|---|---|---|---|---|
| **A. Spike** | **T-007** Probar go2rtc con la Arenti: video+audio en navegador, medir latencia, códec de audio, CPU | Codificador | — | Captura/descripción de video con audio reproduciéndose en Chrome y Safari; latencia medida (<2 s objetivo); `ffprobe` del audio |
| | **T-008** Decisiones de arquitectura del visor (gateway, stack, auth, cifrado) → `ARQUITECTURA.md` | Arquitecto | T-007 (y T-002) | Veredicto escrito y aprobado por el PO |
| **B. Backend** | **T-009** Extraer de `audit_camaras.py` un módulo compartido (ONVIF/ISAPI/RTSP/enmascarado) sin cambiar su comportamiento | Codificador | T-008 | `audit_camaras.py` da el mismo resultado que antes sobre la Arenti |
| | **T-010** Descubrimiento WS-Discovery | Codificador | T-009 | Encuentra la Arenti por ONVIF; con red vacía devuelve lista vacía sin colgarse |
| | **T-011** Descubrimiento por escaneo de puertos (respaldo) | Codificador | T-009 | Encuentra la Arenti (puerto 8000/8554); solo rangos privados; timeout acotado |
| | **T-012** Registro de cámaras con credenciales cifradas + API CRUD | Codificador | T-008 | Las credenciales no aparecen en la BD en claro, en logs ni en respuestas; `grep` limpio |
| | **T-013** Autenticación de la app (login/sesión) | Codificador | T-008 | Sin sesión → 401 en toda la API y en los streams |
| | **T-014** Integración con el gateway: generar su configuración desde el registro y proxy autenticado | Codificador | T-012, T-013 | Un stream solo se obtiene con sesión válida; go2rtc no accesible desde otra máquina |
| **C. Frontend** | **T-015** UI: lista de cámaras, botón "Descubrir", formulario de credenciales, estados (pendiente / sin ONVIF / en línea) | UX/UI | T-010, T-012, T-013 | Flujo completo con la Arenti; casos borde: lista vacía, credenciales incorrectas, cámara caída |
| | **T-016** UI: visor con video + audio, play/stop, silenciar/volumen, pantalla completa, reconexión | UX/UI | T-014, T-015 | Video y audio se ven y oyen; reconecta tras cortar la red; consola sin errores |
| | **T-017** Selector calidad principal/secundaria (backend + UI) | Codificador, luego UX/UI | T-016 | Cambia de 2560×1440 al secundario sin recargar la página |
| | **T-018** Captura de imagen (endpoint JPEG) | Codificador | T-014 | Devuelve JPEG válido, requiere sesión |
| | **T-019** Botón de captura en el visor | UX/UI | T-016, T-018 | Descarga de imagen válida |
| | **T-025** Rejilla de varias cámaras (reutiliza la celda de video; sub-stream por celda, principal al ampliar) | UX/UI | T-016, T-026 | Con ≥2 streams (la Arenti con principal y secundario como mínimo) se ven a la vez; el tope de celdas respeta la medición de carga |
| | **T-026** Medición de carga y tope de cámaras simultáneas en la PC (CPU/GPU/RAM, con y sin IA) | Codificador | T-014 | Tabla de mediciones: nº de streams vs. CPU/RAM; tope recomendado |
| | **T-027** Punto de enganche de IA: re-emisión RTSP local por cámara y lectura de prueba de un fotograma con OpenCV | Codificador | T-014 | Un script lee fotogramas del RTSP local sin credenciales de la cámara; no abre conexiones adicionales a la cámara |
| **F. IA** | **T-028** POC: conteo de personas presentes sobre el enganche local | Codificador | T-027 | Precisión medida contra conteo manual en ≥50 fotogramas reales; sin reconocimiento facial; no guarda video |
| | **T-029** Validar prioridad de iteraciones de IA y requisitos (POS, ángulos, datos) | Arquitecto + PO | T-028 | Hoja de ruta de §8 aprobada |
| **D. PTZ** | **T-020** Capacidades y comandos PTZ por ONVIF (e ISAPI en Hikvision) | Codificador | T-009 | Con cámara PTZ: mueve y para; con cámara fija (Arenti): informa "sin PTZ" |
| | **T-021** Panel PTZ condicional | UX/UI | T-016, T-020 | Panel visible solo si la cámara tiene PTZ |
| **E. Cierre** | **T-022** Pruebas de seguridad y auditoría de la app completa | QA + Arquitecto | B, C | Informe con evidencia; ningún secreto en repo/logs/respuestas |
| | **T-023** Empaquetado y ejecución (script de arranque o contenedor) y guía de uso | Codificador | T-022 | Arranque en equipo limpio con una sola instrucción |
| | **T-024** Documentación del visor en `docs/` (solo lo verificado) | Documentador | T-022 | Documentos creados a partir de tareas `verified` |

**Orden y paralelismo:** A → (T-009) → en paralelo T-010, T-011, T-012, T-013 → T-014 → frontend; T-018 y T-020 pueden correr en paralelo con el frontend.

**Hito de valor temprano:** al terminar T-016 ya hay un visor funcional (ver una cámara con video y audio); el resto añade comodidad y seguridad. Si el spike T-007 falla, el plan se replantea antes de invertir en el resto.

---

## 5. Riesgos

| Riesgo | Impacto | Mitigación |
|---|---|---|
| Cámaras H.265 no reproducibles en navegador | No se ve video | Usar sub-stream H.264; transcodificar con ffmpeg como último recurso (costo de CPU) |
| Audio AAC sin soporte en WebRTC | Sin sonido | Transcodificar a Opus; probar MSE |
| Muchas cámaras a la vez saturan CPU/red o superan el límite de conexiones RTSP | Cortes | Un solo consumidor RTSP por cámara (el gateway la reparte a todos los espectadores); preferir sub-stream |
| Router con aislamiento de clientes (ya ocurrió) | Descubrimiento no ve nada | Mensaje de diagnóstico en la app |
| Cámaras con ONVIF/RTSP desactivado (Xiaomi, Arenti por defecto) | "Descubierta pero sin video" | Estados claros y guía de activación en la UI |
| Dependencia de go2rtc | Cambios incompatibles | Fijar versión; tarea de actualización controlada |
| Privacidad del audio/video | Riesgo legal y reputacional | Login, sin grabación de audio, decisión legal T-005 |
| La app corre en un Mac y el uso real es en el local del cliente | Despliegue distinto | Decidir dónde corre (ver preguntas) |

---

## 6. Decisiones registradas

| # | Decisión | Efecto en el plan |
|---|---|---|
| 1 | Se ejecuta en una PC que también correrá IA local | Gateway como única conexión a la cámara, re-emisión RTSP local para la IA, medición de carga (§2.1, T-026, T-027) |
| 2 | Prueba con una cámara; arquitectura lista para rejilla | Celda de video reutilizable, N cámaras desde el diseño, sub-stream en rejilla (T-025) |
| 3 | Solo hay la Arenti O3 (fija) | PTZ sin verificación en hardware (T-020/T-021) |
| 4 | Sin acceso fuera de la red local | Sin VPN ni exposición remota en v1 |
| 5 | Audio solo en vivo | Prohibido grabar o guardar audio; QA lo verifica |
| 6 | Gestión de usuarios a futuro | Modelo de usuarios y roles desde el inicio; v1 con un administrador |

## 7. Equipo de ejecución y especificaciones

**Equipos disponibles:** esta PC (MacBook Pro **M1, 16 GB**, 84 GB libres) y una MacBook M5 (~16 GB, 256 GB). Ambos son Apple Silicon, así que el stack debe funcionar en macOS (go2rtc, ffmpeg, OpenCV y modelos con aceleración CoreML/Metal). El empaquetado definitivo en otra PC (Windows/Linux con NVIDIA) queda abierto para T-023.

### Especificaciones para hasta 6 cámaras simultáneas

> **Son estimaciones razonadas, no mediciones.** T-026 las sustituye por datos reales con la Arenti (por ejemplo, 6 conexiones al mismo sub-stream) antes de comprar nada.

Supuestos: video H.264, sub-stream (≈720p, 0,5–2 Mbps) para visor en rejilla e IA; stream principal (4 MP, ≈4–8 Mbps) solo en la celda ampliada; inferencia de personas a 5–10 fotogramas/s por cámara (≈30–60 inferencias/s en total); sin grabar video.

| Componente | Mínimo | Recomendado |
|---|---|---|
| **Aceleración de IA** | Apple Silicon M1 o superior (CoreML/Neural Engine) **o** GPU NVIDIA de 6 GB (clase RTX 3060) | Apple M2 Pro/M4 o superior **o** NVIDIA de 8–12 GB (clase RTX 4060/4070) |
| **CPU** | 8 núcleos modernos | 10–12 núcleos |
| **RAM** | 16 GB | 32 GB |
| **Disco** | 256 GB SSD | 512 GB–1 TB NVMe (modelos, capturas de eventos, base de datos; no video) |
| **Red** | Ethernet Gigabit cableada | Gigabit cableada + switch con PoE para las cámaras |
| **Energía** | Conectada a la corriente | UPS; sin suspensión automática |
| **SO** | macOS reciente o Windows 11 / Ubuntu 22.04+ | igual |

Notas:
- **Sin GPU ni Neural Engine**, una CPU de 8 núcleos sostiene unas 12–30 inferencias/s con un modelo pequeño: justo para 2–3 cámaras a 5 fps, **insuficiente** para 6. Es el motivo de exigir aceleración.
- **Ancho de banda:** 6 sub-streams ≈ 3–12 Mbps (sin problema); 6 principales ≈ 24–48 Mbps (por eso la rejilla usa sub-streams). El Wi-Fi no es recomendable para 6 cámaras 24/7.
- **El disco de 256 GB alcanza** porque no se almacena video. Lo que sí crece: capturas de eventos, base de datos y modelos.
- **Esta MacBook M1 de 16 GB sirve para el POC** (1–3 cámaras con IA, visor para 6). Para operar 6 cámaras con IA de forma continua, el portátil tendrá limitaciones térmicas y de suspensión; es una herramienta de pruebas, no un servidor 24/7.
- **Los casos de mesas sucias o con platos** pueden exigir más GPU (modelo entrenado a medida); se reevalúa en su iteración.

## 8. Hoja de ruta de la IA (visión por computadora)

El visor y el enganche (T-027) son la base. La IA se desarrolla en iteraciones sobre ese enganche. Todas **sin reconocimiento facial**: se cuentan personas de forma anónima, sin identificar a nadie.

| Iteración | Capacidad | Técnica | Qué necesita / riesgos |
|---|---|---|---|
| **POC** | Conteo de personas presentes en el encuadre | Detector de personas (modelo pequeño tipo YOLO) cada N fotogramas | Medir precisión contra conteo manual en fotogramas reales |
| 1 | Personas que entran por una puerta | Detector + seguimiento (tracking) + cruce de línea virtual | Cámara con ángulo cenital o frontal a la puerta; define dirección entrada/salida |
| 2 | Apertura de caja | Difícil solo con video (la gaveta es pequeña y se tapa). Más fiable: **señal del POS** o sensor/relé de la gaveta; el video sirve de respaldo y para auditoría | Decisión: ¿hay integración con el POS? |
| 3 | Mesas disponibles | Zonas (ROI) por mesa + clasificación ocupada/libre (personas, objetos) | Calibración de zonas por local |
| 4 | Mesas sucias o con platos | Detección de objetos entrenada a medida (platos, vasos, bandejas) | Conjunto de imágenes etiquetadas de cada local; mayor costo de GPU; precisión a validar |
| 5 | Personas en fila en caja | Zona de fila + tracking + conteo | Definir la zona de fila por local |
| 6 | Tiempo de espera por persona (inicio de fila → entrega del pedido) | Tracking entre zonas (fila, caja, entrega) **más eventos del POS** (pedido cobrado/entregado) | Seguimiento entre cámaras es frágil; requiere POS o botón de "entregado". Es la iteración más difícil |

**Prioridad sugerida:** POC → 5 (fila) → 3 (mesas libres) → 1 (puerta) → 6 → 4 → 2, porque se apoyan en las mismas piezas (detección + zonas + tracking) y las dos últimas dependen de datos externos o entrenamiento propio. Se confirma con el PO.

**Principios de la IA:** el módulo de IA consume el enganche local de T-027, es un proceso independiente del visor y publica solo **eventos y contadores** (no guarda video); cada iteración se valida contra conteo manual con evidencia antes de considerarse `verified`.

## 9. Decisiones registradas y preguntas abiertas

Las decisiones 1–6 de la sección 6 siguen vigentes. Nuevas:

| # | Decisión |
|---|---|
| 7 | Equipo: esta PC (MacBook M1 16 GB) o MacBook M5; el empaquetado en otra PC queda abierto |
| 8 | POC de IA: conteo de personas en el encuadre; seis iteraciones posteriores (§8) |

**Preguntas abiertas**
1. ¿Hay **integración con el POS** (o un sensor de la gaveta) en los locales donde se probará la apertura de caja y el tiempo de espera?
2. ¿Dónde se instalará la cámara del POC y con qué ángulo (techo, pared, a la puerta)? Define la precisión del conteo.
3. ¿Prefiere la prioridad sugerida de iteraciones, o primero la de la puerta?
4. ¿El equipo definitivo en los locales será Mac o PC con Windows/Linux y GPU NVIDIA?

## 10. Alcance del primer POC (versión vigente)

**Meta:** llegar a una reunión de ventas, conectar la laptop a la red del cliente, **encontrar sus cámaras automáticamente**, ver una en vivo con audio y mostrar **conteo de personas con IA local**.

| Fase | Contenido | Tareas |
|---|---|---|
| 1. Spike | go2rtc + Arenti en el navegador; medir carga | T-007 |
| 2. Arquitectura | Veredicto del Arquitecto | T-008 |
| 3. Núcleo | Módulo compartido, registro cifrado, login, proxy al gateway | T-009, T-012, T-013, T-014 |
| 4. **Descubrimiento** (nuevo en el POC) | WS-Discovery + escaneo de puertos; informe exportable con semáforo | T-010, T-011, T-030 |
| 5. Visor | Lista, estados, video y audio, controles básicos | T-015, T-016 |
| 6. IA | Copia RTSP local + conteo de personas | T-027, T-028 |
| 7. Validación | QA, seguridad, medición de carga | T-026, T-022 |

La IA (fase 6) se puede adelantar y correr en paralelo con las fases 3–5, porque solo depende del RTSP de la cámara (ver T-007/T-027).

**Requisitos de la demostración en un cliente real**
- Autorización escrita de TI del cliente antes de escanear su red.
- Descubrir no es poder ver: se necesita un **usuario de solo lectura** de las cámaras, y ONVIF/RTSP activados. La app debe mostrar el estado de cada cámara y qué falta (sin ONVIF, credenciales incorrectas, red con aislamiento de clientes).
- Ensayar la demostración con la Arenti y una Hikvision antes de la reunión; ninguna cámara del cliente se debe configurar ni cambiar durante la demo.

| ID | Tarea | Ejecutor | Depende de | Criterio de aceptación |
|---|---|---|---|---|
| **T-030** | Informe de descubrimiento exportable: cámaras halladas, marca/modelo, estado y semáforo (reutiliza la auditoría) | Codificador, luego UX/UI | T-010, T-011 | Lista de la red de prueba con la Arenti en VERDE; el informe no contiene claves |

## 11. Candidatos de modelo de visión (para T-028 y T-029)

Criterios: licencia utilizable en un producto comercial cerrado, precisión, velocidad en Apple Silicon y NVIDIA, y facilidad de reentrenar (mesas sucias). Basado en conocimiento general, **sin mediciones propias**; T-028 compara con la Arenti y el Arquitecto confirma las licencias vigentes con asesoría legal antes de producción.

| Puesto | Modelo | Licencia (por confirmar) | Para qué |
|---|---|---|---|
| 1 | RF-DETR (Roboflow) | Apache-2.0 en los tamaños pequeños/medianos | Candidato principal: buena precisión, ajuste fino sencillo (mesas sucias) |
| 2 | YOLOX (Megvii) | Apache-2.0 | El más ligero y probado para el equipo de borde; respaldo si se necesita velocidad |
| 3 | RT-DETR / RT-DETRv2 | Apache-2.0 | Fuerte en escenas con gente junta (filas); más pesado |
| Referencia | YOLO11 (Ultralytics) | AGPL-3.0 (licencia empresarial de pago para uso cerrado) | Solo para comparar; no usar en producto sin licencia |

Complementos: `supervision` + ByteTrack (MIT) para líneas, zonas y seguimiento; Grounding DINO / OWLv2 (Apache-2.0) solo para pre-etiquetar imágenes de entrenamiento, no para tiempo real.

## 12. Despliegue con Docker (T-023)

La arquitectura ya está separada en servicios (backend, go2rtc, IA), así que es compatible con Docker Compose. Sin embargo **no se comporta igual en los tres sistemas**. Basado en conocimiento general; el spike y T-023 lo verifican en cada sistema.

| | Linux | Windows | macOS |
|---|---|---|---|
| Backend + go2rtc en Docker | Sí | Sí (Docker Desktop + WSL2) | Sí |
| Descubrimiento WS-Discovery (multicast UDP) | Sí, con red en modo `host` | Problemático: Docker corre en una VM y el multicast no llega a la LAN | Problemático, igual que en Windows |
| Escaneo de puertos (TCP saliente) | Sí | Sí | Sí |
| IA con GPU dentro del contenedor | Sí (NVIDIA Container Toolkit) | Sí con NVIDIA vía WSL2 | **No**: sin acceso a CoreML/Metal/Neural Engine desde Docker |
| WebRTC (puerto UDP publicado y candidatos ICE) | Sí | Sí, con configuración | Sí, con configuración |

**Diseño recomendado ("híbrido por sistema"):**
- **Linux + GPU NVIDIA:** todo en Docker Compose. Es la ruta de producción más limpia (mini-PC en el local).
- **Windows:** backend y go2rtc en Docker; el descubrimiento multicast y la IA con GPU requieren pruebas (WSL2) o ejecutarse como proceso nativo.
- **macOS:** solo desarrollo y POC. Backend y go2rtc pueden ir en Docker, pero la **IA y el descubrimiento corren nativos** fuera de Docker para usar la aceleración de Apple y ver la LAN.
- El módulo de descubrimiento y el proceso de IA se diseñan como **servicios independientes** que se conectan a go2rtc por RTSP/HTTP, para poder sacarlos del contenedor sin cambiar el código.
- Imágenes multiarquitectura (amd64 y arm64).

## 13. Portabilidad entre sistemas operativos (entrada para T-008)

**Requisito del PO:** la máquina de destino aún no está definida; la solución debe poder instalarse en Linux, Windows y macOS sin reescribirse.

### Principios de diseño
1. **Solo componentes multiplataforma.** Python (backend, descubrimiento, IA), go2rtc (binario único para Linux/Windows/macOS, amd64 y arm64), ffmpeg y frontend web estándar. Nada que dependa de una API de un solo sistema (por ejemplo, captura de cámaras locales de macOS).
2. **Servicios que se hablan por red local** (HTTP/RTSP en `127.0.0.1`). Cada servicio funciona igual como proceso nativo o como contenedor; mover uno fuera de Docker no cambia el código.
3. **Inferencia portable con ONNX Runtime.** Los modelos se exportan a formato ONNX y el hardware se elige por proveedor de ejecución: CoreML (Apple), CUDA/TensorRT (NVIDIA), DirectML (Windows con GPU de cualquier marca), OpenVINO (Intel), CPU como último recurso. La app detecta el proveedor disponible al arrancar. *(Por verificar: que los modelos candidatos exporten a ONNX y den buen rendimiento en cada proveedor; se comprueba en T-032.)*
4. **Descubrimiento por estrategias intercambiables:** WS-Discovery multicast, escaneo de puertos (siempre disponible) y alta manual. Si el multicast no funciona (Docker en Windows/macOS, red con aislamiento), se degrada al escaneo sin romper nada y la interfaz lo indica.
5. **Nada de rutas ni secretos específicos del sistema.** Rutas con `platformdirs`; configuración en un archivo + variables de entorno; almacén de credenciales con una interfaz única que usa Llavero (macOS), Administrador de credenciales (Windows) o Secret Service (Linux), y como respaldo un archivo cifrado con clave maestra.
6. **Lanzador único en Python** que arranca go2rtc, el backend y la IA, igual en los tres sistemas. Se instala como servicio con systemd (Linux), launchd (macOS) o servicio de Windows, y como alternativa con Docker Compose.
7. **Comando `doctor`** (diagnóstico): detecta sistema, CPU/GPU, proveedores de IA disponibles, ffmpeg, interfaces de red, si el multicast funciona y los puertos libres; recomienda cuántas cámaras soporta el equipo. Sirve también para evaluar la PC de un cliente antes de instalar.
8. **Matriz de pruebas por sistema** (macOS local; Linux y Windows en CI o máquinas virtuales). Las rutas con GPU NVIDIA y Windows solo se marcan `verified` si se prueban en hardware real; si no, quedan "no verificado en hardware".

### Niveles de soporte propuestos (se fijan cuando se defina la máquina)
| Nivel | Sistema | Modo |
|---|---|---|
| 1 | macOS Apple Silicon | Nativo (desarrollo, POC y demos) |
| 1 | Linux (con o sin NVIDIA) | Docker Compose o nativo |
| 2 | Windows 10/11 | Nativo o Docker con limitaciones |

### Tareas
| ID | Tarea | Ejecutor | Depende de | Criterio de aceptación |
|---|---|---|---|---|
| **T-031** | Contrato entre servicios, configuración portable y almacén de credenciales con abstracción por sistema | Codificador | T-008 | Mismo código guarda y lee credenciales en macOS y, en CI, en Linux y Windows; sin rutas fijas |
| **T-032** | Capa de inferencia portable (ONNX Runtime) y prueba de exportación a ONNX de los modelos candidatos | Codificador | T-028 | Los modelos candidatos corren en CPU y en el proveedor de este Mac; tabla de rendimiento |
| **T-033** | Comando `doctor` de diagnóstico de hardware y red | Codificador | T-031 | Reporte correcto en este Mac; casos: sin GPU, multicast bloqueado |
| **T-034** | Lanzador multiplataforma y pruebas automáticas en macOS, Linux y Windows | Codificador | T-031 | Arranca los tres servicios en los tres sistemas (Linux/Windows en CI o VM) |

T-023 (empaquetado) se redefine: genera instalador nativo y Docker Compose a partir de este diseño.

## 14. Resultados de la implementación del POC (verificados)

Mediciones en esta MacBook Pro M1 (16 GB), solo la IA (`tools/benchmark.py`; no incluye decodificación de video ni gateway; una sola fuente de video):

| Modelo | Proveedor | 1 hilo | 6 hilos | Cámaras a 5 fps |
|---|---|---|---|---|
| yolox_nano | CoreML | 117/s | 134/s | ~27 |
| yolox_nano | CPU | 101/s | 147/s | ~29 |
| yolox_s | CoreML | 39/s | 42/s | ~8 |
| yolox_s | CPU | 8/s | 11/s | ~2 |

- Esto **corrige la estimación de §7**: una CPU moderna sí sostiene el modelo *nano* (menos preciso: 3 de 4 personas en la imagen de referencia frente a 4 de 4 con *s*). La aceleración es indispensable solo para el modelo *s* o mayores.
- Precisión: en imágenes de referencia, YOLOX-s cuenta 4/4 y 2/2 personas. La precisión real en la escena del cliente **no está medida** (T-028 exige ≥50 fotogramas reales).
- Descubrimiento en la red real: 6 s (ARP caliente) a 15 s (frío). Respuesta WS-Discovery de la Arenti intermitente; el escaneo de puertos la encuentra siempre.
- Decisiones tomadas por el Codificador a la espera del veredicto del Arquitecto (T-008): go2rtc como gateway, FastAPI, SQLite + Fernet, YOLOX/ONNX Runtime, sesiones por cookie.

## 15. Edad y género aproximados (T-035)
- Modelos: YuNet (MIT) para detectar rostros y age-gender-recognition-retail-0013 (Apache-2.0, Intel) convertido de OpenVINO IR a ONNX (`tools/ir_to_onnx_age_gender.py`, sin dependencias nuevas). Ambas licencias permiten uso comercial/SaaS sin regalías; exigen conservar avisos (`models/NOTICE.md`).
- Privacidad: opt-in por cámara (apagado por defecto), sin identificación, sin guardar imágenes ni vectores; la etiqueta por persona es transitoria y la BD solo guarda agregados por rango cada ~10 s. Requiere aviso y base legal por país (T-005 sigue bloqueada).
- Límites (ficha de Intel): solo 18–75 años, error medio de edad ~7 años, ~96 % de acierto en género con datos de Intel. En el stream secundario (rostros pequeños) será peor; se descartan rostros menores de 24 px. En la imagen de referencia ambos hombres salieron como hombres con 97–99 % de confianza; las edades son orientativas (rangos), no medidas contra una escena real.

## 16. Zonas, mapa de calor y --reload (T-036, T-037)
- **Zonas** (por cámara, coordenadas normalizadas 0-1, máx. 20): «contar» o «ignorar». La persona se ubica por el punto medio de la base de su caja (pies). Ignorar gana a contar; si hay zonas de conteo solo se cuentan las personas dentro de ellas; una persona en dos zonas solapadas cuenta en ambas y una sola vez en el total. El conteo publicado, las cajas y la estimación de edad/género usan solo a las personas contadas; se informa además cuántas quedaron fuera.
- **Mapa de calor**: cuadrícula 32x18 de «personas-segundo» de las personas contadas (un hueco >1 s no suma), volcada cada 10 s en cubetas de 10 min con retención de 7 días. API: `GET/DELETE /api/cameras/{id}/heatmap`. No hay imágenes; el borrado exige confirmación en la interfaz.
- **Límites**: solo cámaras fijas (PTZ o cámara movida invalida zonas y calor acumulado); en ángulos amplios la perspectiva distorsiona las zonas lejanas; la exactitud depende de la detección de personas, aún sin medir en escena real (T-028).
- **`run --reload`**: supervisor que lanza `run` en un subproceso y lo reinicia al cambiar un `.py` de `cameraai/` (sondeo de fecha/tamaño, sin dependencias nuevas). Detiene el grupo completo (servidor, worker de IA, go2rtc). Los archivos de `web/` ya se sirven desde disco. Sin servicio permanente por decisión del usuario; las actualizaciones automáticas en equipos de clientes quedan descartadas hasta versionar el código (hoy no es un repositorio git).

## 17. Configuración de zonas e historial con desglose (T-038)
- **Funciones por zona** (solo zonas «contar»): Personas (siempre), Sexo y Edad (opcionales, aproximados; requieren los modelos de §15 y confirmar aviso/consentimiento al activarlas) y «Guardar historial» con intervalo de 10 s a 10 min. Las zonas «no contar» no tienen funciones. Cada zona nueva parte con todo apagado (opt-in).
- **Registro** (tabla `zone_history`, 14 días): cada `intervalo` segundos el worker vuelca un registro por zona con `muestras`, `ventana`, promedio/mín./máx. de personas y, si están activadas, ocupación media por sexo (`F`, `M`, `?`, `sin_rostro`), por rango de edad y el cruce sexo×edad. Son promedios de personas presentes por muestra, sin datos por persona. Las zonas conservan su `id` al editarlas (se mantiene su historial); al quitar una zona se borra su historial.
- **Consulta**: `GET /api/cameras/{id}/zones/{zid}/history?minutes=` (≤300 puntos + resumen ponderado) y `.../history.csv` (todos los registros, con protección contra inyección de fórmulas).
- **UI**: «Configuración de zonas» en el menú ⋯ (reemplaza a «Zonas de conteo»), tooltips propios en cada opción del menú, y en el panel (i) el desglose en vivo, el gráfico y la tabla sexo×edad.
- **Límites**: una sola estimación de rostros por fotograma compartida entre zonas; con rostros pequeños en el stream secundario las categorías «sin rostro» pueden dominar. El costo de almacenamiento crece con la frecuencia (una zona a 10 s ≈ 8 640 registros/día).

## 18. POC: detección de palabras en el audio (T-039)
- **Flujo**: `cameraai.ai.audio_worker` (proceso aparte, lo lanza `run` si hay modelo) lee el audio de la re-emisión RTSP local de go2rtc con ffmpeg (`-vn -ac 1 -ar 16000 s16le` por tubería), lo pasa a Vosk (modelo `vosk-model-small-es-0.42`, Apache-2.0, en `models/vosk-es/`) y compara las frases finales con la lista (coincidencia por palabra o frase completa, confianza ≥ 0,5). El texto se descarta al instante.
- **Datos**: columnas `cameras.kw_enabled`/`kw_config` (lista básica sí/no + hasta 50 palabras), tablas `kw_events` (hora, palabra, categoría, confianza; 14 días) y `kw_status`. Sin audio ni transcripción.
- **API**: `GET/POST /api/cameras/{id}/keywords` (409 sin modelo, 422 palabra inválida o sin palabras), `GET .../keywords/events.csv`. Auditoría: `palabras_on/off/config`.
- **UI**: sección «Palabras en el audio» en el panel (i) con confirmación legal al activar, estado (escuchando / la cámara no entrega audio), conteo por palabra de la última hora, últimas detecciones y CSV.
- **Verificado**: voz sintética (Paulina/Mónica/Jorge) por RTSP simulado → 4/4 palabras; la voz «Eddy» (novedad) reconoció 1/4: depende mucho de la claridad.
- **Límites**: la hora del evento es la del fin de la frase (Vosk cierra tras una pausa o ≈20 s de habla continua); micrófonos de cámara ruidosos; el modelo pequeño es el más ligero, no el más preciso (siguiente paso: faster-whisper). Pendiente medir con la Arenti real.

## 19. Instalador macOS y lanzador (T-040)
- **Distribución**: repositorio git (privado recomendado) + `instalar.command` repetible. No incluye `.venv`, modelos, go2rtc ni datos: se descargan/crean al instalar.
- **Lanzador**: `~/Applications/CameraAI.app` (Info.plist con nombre «CameraAI», id `com.servitecsa.cameraai`, icono `packaging/CameraAI.icns`, permiso de red local, firma ad-hoc). Su ejecutable es un script con PATH fijo (incluye la carpeta de ffmpeg) que llama a `packaging/iniciar.sh`: si el servidor ya responde solo abre el navegador; si no, lo inicia con `nohup` (registro en `~/Library/Application Support/CameraAI/logs/cameraai.log`) y espera hasta 60 s.
- **Límites**: Apple Silicon (go2rtc arm64); autosuficiente: si faltan, el instalador descarga `uv` (→ Python 3.12) y ffmpeg/ffprobe estáticos (GPL, uso interno) a `tools/bin/` con SHA-256 fijado, sin Homebrew; sin firma de desarrollador ni notarización (ver opción B/C de empaquetado autónomo, no implementada).

## 20. Configuración de la instalación (T-041)
- Botón **Configuración** en la cabecera (modal). Campos: **nombre del local** (≤ 60 caracteres, se muestra junto a la marca), **servidor de eventos** (IP v4/v6 o nombre de host con puerto opcional; se rechazan esquemas, rutas, usuarios y espacios; vacío = no enviar) y **frecuencia de envío** (slider por pasos: 5, 10, 15, 30 min, 1, 2, 3, 6, 12, 24 h; el servidor acepta cualquier valor entero entre 5 y 1440 min).
- Almacenamiento: tabla `settings(key, value JSON)`; lógica y validación en `cameraai/settings.py`. API: `GET /api/settings` (con sesión) y `PUT /api/settings` (solo administrador; cambios parciales; cada cambio queda en la auditoría). El nombre del local también viaja en `/api/state`.
- El **Diagnóstico del equipo** (`GET /api/doctor`) ya no es un botón de la cabecera: se abre desde el botón «Ver diagnóstico» al pie de la ventana Configuración.
- El envío al servidor lo implementa T-043 (§22). Sin servidor y API Key configurados, los datos siguen únicamente en el equipo.

### Apertura automática del portal
- `python -m cameraai run` abre el portal en el navegador predeterminado cuando el servidor ya responde (espera hasta 60 s). Con `--reload` se abre **una sola vez** (desde el supervisor), no en cada reinicio por cambio de código.
- Se desactiva con `--no-browser` o `CAMERAAI_NO_BROWSER=1`. El lanzador `CameraAI.app` ya abre el navegador por su cuenta (también cuando el servidor ya estaba en marcha), por lo que inicia el servidor con esa variable para no duplicar pestañas. `reiniciar.sh` (desarrollo) usa `--no-browser`.

## 21. Edición de cámaras (T-042)
- En «Seleccionar cámara», el lápiz abre «Editar cámara» (mismo formulario del alta, precargado). Usuario y clave se muestran vacíos con «(sin cambios)»; vacío conserva los guardados (la clave nunca vuelve al navegador).
- `PUT /api/cameras/{id}`: cambios parciales. Si solo cambia el nombre se guarda sin tocar la cámara; si cambia IP, marca, tipo, puertos, credenciales o URL RTSP se vuelve a probar (mismas validaciones anti-SSRF y de duplicados que el alta, excluyendo la propia cámara), se actualizan sus datos y se rehacen sus streams en el gateway. Veredicto ROJO exige «Guardar aunque no responda». Cada edición queda en la auditoría (`camara_editada`, solo nombres de campos).
- El zonas, historial y ajustes de IA de la cámara se conservan (mismo `id`).

## 22. Envío de eventos al servidor (T-043)
- Contrato del equipo del servidor (`schema_version 1`, `POST /v1/ingest`, Bearer). Detalle, decisiones y límites en `docs/ENVIO_AL_SERVIDOR.md`.
- Configuración en la ventana Configuración: servidor, HTTPS, API Key (cifrada, solo escritura), frecuencia, palabras (opt-in con confirmación) y estado con «Probar conexión» y «Enviar ahora».
- Decisión: sin cola duplicada; cursores persistentes sobre las tablas existentes. Solo avanza un cursor con `accepted`/`duplicate`/rechazo de validación.
- Riesgo abierto: la interpretación del 400 en «Probar conexión» y los límites reales se verifican con el servidor real.

## 23. Franja horaria e instancia única (T-044, T-045)
- **Franja horaria:** ajuste `timezone` (vacío = la del equipo; si no, nombre IANA validado con `zoneinfo`). `GET /api/timezones` lista las zonas con su desplazamiento actual. Se aplica a la interfaz (`fmtClock`), a los CSV (`fecha_hora_local`) y a los nombres de captura. Todo lo almacenado y enviado sigue en UTC; la franja no se envía al servidor (el contrato rechaza campos extra).
- **Instancia única:** `cameraai/instance.py` toma un bloqueo del sistema operativo en `<datos>/locks/` (`server`, `worker-ai`, `worker-voz`). El sistema lo libera si el proceso muere, así que no quedan bloqueos viejos. El supervisor `--reload` posee el bloqueo y lo cede a su hijo (variable `CAMERAAI_INSTANCE_PARENT`). Los workers esperan hasta 15 s a que termine el anterior (reinicios). Distintas carpetas de datos (`CAMERAAI_DATA`) = instalaciones distintas, pueden convivir.

## 24. Fallos de envío y borrado tras enviar (T-046)
- Un fallo no dispara reintentos: se espera al siguiente intervalo (`backup_minutes`) y se envía lo acumulado. Se reemplazó el retroceso exponencial.
- `delete_after_send` (apagado por defecto): tras confirmar el servidor, `purge_sent` borra las filas hasta el cursor confirmado. Compromiso: las gráficas locales dejan de mostrar lo ya enviado.
- Los eventos se guardan como instante Unix UTC; la franja horaria (T-044) solo afecta la presentación.

## 25. Retención máxima de 16 horas (T-047)
- Constante única `RETENTION_HOURS = 16` (`cameraai/settings.py`): todos los datos locales se purgan a las 16 h, enviados o no. Sustituye a los plazos anteriores (24 h, 7 y 14 días) y a la excepción de 7 días de §24.
- La frecuencia de envío va de 5 min a 16 h (un valor guardado mayor se recorta) para no perder datos entre envíos. Periodos de gráficas, mapa de calor y CSV: máximo 16 h.
- Consecuencia: tras un corte de red de más de 16 h se pierde lo más antiguo.

## 26. Acumulación sin conexión: hasta 7 días (T-048)
- `Database._cutoff` decide la purga por fuente: 16 h normalmente; con envío configurado, lo posterior al cursor de envío se conserva hasta `UNSENT_HOURS` (7 d). Matiza §25: el límite de 16 h aplica a lo ya enviado y a las vistas; lo pendiente puede acumularse 7 días.
- Riesgo: si el servidor nunca responde, se acumulan hasta 7 días de datos (decenas de miles de filas por cámara), asumible en SQLite.
