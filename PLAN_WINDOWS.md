# Plan de implementación — CameraAI en Windows (instalador y Microsoft Store)

**Objetivo (PO):** que CameraAI se instale y funcione en Windows 10/11 (x64) con el mismo código que macOS,
y dejar listos el instalador directo (`.exe`) y el paquete MSIX para la Microsoft Store.

**Estado:** plan en ejecución (preparación y CI hechas). Pruebas reales en la PC con Windows del usuario. Las tareas `W-xx` son propuestas: el Planificador/PO las pasa a `TASKS.md`
con ID definitivo (la última hoy es T-076). Nada de esto está probado en Windows todavía.

## 0. Restricciones y supuestos

- **Decisión (usuario): todas las pruebas se hacen en local, en su PC con Windows (instalación limpia).** GitHub Actions (`windows-latest`)
  **solo compila y empaqueta**; el usuario **descarga los instaladores desde GitHub** y los prueba en esa PC. Flujo en `.github/workflows/windows.yml`
  (hoy todavía corre `pytest`; se cambia a solo compilación en W-02/W-28).
- **Decisión (usuario): GitHub genera los dos instaladores**, el `.exe` (Inno Setup) y el `.msix`, a partir del mismo empaquetado.
- **Requisito: paquetes autosuficientes.** En un Windows limpio no debe hacer falta instalar nada (ni Python, ni ffmpeg, ni modelos, ni runtimes).
  Todo va dentro del paquete y la app no descarga nada al abrirse. Única excepción inevitable: para el MSIX de prueba hay que confiar **una vez**
  en su certificado (ver §0.2).
- **No hay Windows en esta Mac ni en la sesión de Claude.** Claude no puede ejecutar ni ver la PC del usuario: todo lo que diga
  «probado en Windows» se apoya en lo que el usuario reporta (capturas, `doctor`, logs). Sin ese reporte, la tarea queda `done`, no `verified`.
- La CI no tiene webcam, cámaras reales ni GPU; esas pruebas solo ocurren en la PC del usuario.
- **Un solo código.** Lo específico de Windows va en `packaging/windows/` y `tools/`. El resto de `cameraai/` solo cambia
  donde haya una incompatibilidad real y siempre con una rama por plataforma (como ya hace `paths.py`).
- **Seguridad y legal (de CLAUDE.md, sin cambios):** el instalador no incluye credenciales de cámaras; reconocimiento facial,
  edad/género y palabras en audio siguen apagados por defecto; sin decisión legal T-005 no se publica una versión que
  los active con datos reales. La política de privacidad es requisito de la Store.
- **Arquitectura:** Windows x64 primero. ARM64 queda fuera de este plan (go2rtc lo soporta, pero onnxruntime-directml y vosk
  habría que validarlos aparte).

## 0.1 Preparación hecha (sin probar en Windows)

- Carpeta `packaging/windows/` con `README.md` y `Assets/` (esqueleto).
- `requirements.txt`: `onnxruntime-directml` en Windows y `onnxruntime` en el resto (marcadores de entorno; adelanta W-10, falta validarlo).
- `.gitattributes` (LF para `.sh`/`.command`/`.py`, CRLF para `.ps1`/`.iss`) y `.gitignore` con las salidas de empaquetado.
- **Fuera de alcance por ahora:** endurecimiento del PC (BitLocker/TPM, BIOS, cuenta de servicio, clave Fernet en TPM), licenciamiento y ofuscación.

## 0.2 Modelo de prueba (decidido)

```
Claude: cambia código ─► push a GitHub ─► Actions: pruebas + compila instalador ─► artefacto / Release
Usuario: descarga el instalador ─► lo prueba en su PC Windows ─► reporta (capturas, doctor, logs) ─► Claude corrige
```

- **Qué genera GitHub en cada compilación:** `CameraAI-<versión>-<commit>-setup.exe` (instalador directo, sin certificados; SmartScreen avisa porque no está firmado)
  y `CameraAI-<versión>-<commit>.msix` junto a `CameraAI-test.cer` (certificado público de prueba). La clave privada del certificado de prueba **no** se publica
  (queda como secreto del repositorio o se genera en cada ejecución). En la Store, Microsoft firma el paquete y el certificado de prueba no se usa.
- **Instalar el MSIX de prueba (una sola vez):** importar `CameraAI-test.cer` en «Personas de confianza» del equipo (requiere administrador); después el `.msix` se instala con doble clic.
  Si no se quiere tocar certificados, usar el `.exe`.
- **Dónde se descarga:** de la pestaña *Actions* (artefacto de cada ejecución, caduca a los 90 días por defecto) o, mejor, de una
  *Release* de GitHub creada con una etiqueta (`v0.x.y`), que no caduca. Si el repositorio es privado, hay que iniciar sesión en GitHub para descargar.
- **Datos de la PC de pruebas** (a registrar en W-01): versión y edición de Windows (Home/Pro), GPU, RAM, webcam, si tiene Python instalado
  y si el usuario de Windows es administrador.
- **Prueba de instalación limpia:** si la PC ya tiene Python, ffmpeg o Git, puede ocultar dependencias que faltan en el instalador.
  Probar con **Windows Sandbox** (Pro), una cuenta de Windows nueva o una VM, y dejar anotado cuál se usó.
- **Qué reporta el usuario en cada ronda:** versión instalada, paso donde falló o funcionó, captura de pantalla y la salida de
  `cameraai doctor`; el log está en `%APPDATA%\CameraAI\logs`. Sin credenciales de cámaras en ningún reporte.
- **Orden de prueba en la PC:** 1) instalar/abrir, 2) crear administrador, 3) webcam, 4) cámara IP si hay en esa red, 5) conteo con IA (CPU y GPU),
  6) cerrar, reabrir, reiniciar el equipo, 7) desinstalar y reinstalar sin perder datos.

## 0.3 Estado de ejecución (2026-12-26)

Hecho desde macOS, **sin probar en Windows** (se prueba en la PC del usuario con los instaladores de GitHub → Releases):

| Tarea | Estado | Notas |
|---|---|---|
| W-01 | Decidido | PC con Windows limpio del usuario; faltan sus datos (§0.2) |
| W-02, W-28 | Escrito | `windows.yml` compila `.exe` + `.msix` y publica en Releases (`windows-latest` o etiqueta `v*`); **sin `pytest`**. Falta la primera ejecución en GitHub |
| W-03 | Pendiente (usuario) | `pytest` en la PC; en macOS pasan 255 |
| W-04 | Hecho | Subcomandos `worker`/`audio-worker`, `paths.self_cmd`; prueba automática |
| W-05 | Escrito | `winproc.py` (Job Object) + `taskkill`; lo comprueba `smoke_test.ps1` en CI |
| W-06 | Hecho | `tools/bin` se antepone al PATH (también para go2rtc y los workers) |
| W-07 | Fuera de alcance | Endurecimiento (clave en TPM/permisos) |
| W-08 | Sin cambios | `instance.py` ya tiene la rama `msvcrt`; falta probarla en Windows |
| W-09 | Hecho | ffmpeg Windows x64 GPL (necesita libx264 para webcams) con SHA-256 de GitHub; go2rtc con SHA-256 |
| W-10 | Hecho | `onnxruntime-directml` por marcador de entorno; falta validar en una GPU real |
| W-11, W-12 | Pendiente (usuario) | vosk/modelos dentro del paquete (los comprueba `smoke_test.ps1`); benchmark en la PC |
| W-13 | Pendiente (usuario) | Webcam `dshow` real |
| W-14 | Hecho | Nota de permiso de cámara de Windows en `webcams.exclusive_note` |
| W-15 | Reemplazado | No se hace `instalar_windows.ps1`: el instalador autosuficiente cubre el caso |
| W-16, W-17 | Escrito | `cameraai/tray.py` (bandeja con pystray); sin consola, registro en `%APPDATA%\CameraAI\logs` |
| W-18, W-19 | Escrito | `cameraai.spec`, `build_windows.ps1`, `installer.iss` |
| W-20 | Fuera de alcance | Firma de código |
| W-21 | Escrito | `AppxManifest.xml`, `make_msix.ps1`, certificado de prueba (`crear_certificado_prueba.ps1` opcional) |
| W-22 | Parcial | Documentado: desinstalar un MSIX borra sus datos; falta probar actualización |
| W-23 | Pendiente | WACK requiere Windows (se puede añadir a CI más adelante) |
| F-01, W-24…W-26 | Pendiente (PO/usuario) | Partner Center, política de privacidad, ficha, envío |
| W-27, W-29 | Hecho (parcial) | `docs/WINDOWS.md` (con lo no verificado) y `packaging/windows/PRUEBAS.md` |

## 1. Fases y orden

```
A Entorno/CI ──► B Compatibilidad ──► C Dependencias ──► D Webcams ──┐
                                                                     ├─► E Instalador .exe ──► F MSIX + Store ──► G Docs
                       (B y C pueden avanzar en paralelo)      ──────┘
```

## 2. Tareas

### Fase A — Entorno de pruebas
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-01 | **Hecha (decisión):** se prueba en la PC con Windows del usuario; GitHub Actions compila. Falta registrar los datos de esa PC (ver §0.2) | PO | Datos de la PC anotados en este plan; el usuario confirma que puede descargar desde GitHub |
| W-02 | Workflow `windows-latest`. **Hecho** con `pytest` como paso inicial; **a cambiar** a solo compilación y empaquetado (las pruebas pasan a local) | Codificador | Primera versión ejecutada; versión final: la ejecución genera `.exe` y `.msix` sin correr pruebas |

### Fase B — Compatibilidad del código (paso 5: pruebas)
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-03 | Correr `pytest` **en la PC con Windows del usuario** (Python 3.12 y Git allí; Claude da los comandos) y clasificar fallos (rutas con `\`, `chmod`, permisos de archivo, codificación de consola, SQLite WAL) | Usuario ejecuta, QA → Codificador | Las pruebas (hoy 247) pasan o cada fallo tiene causa y arreglo; salida pegada por el usuario |
| W-04 | Arranque de procesos sin `sys.executable -m`: `__main__.py` líneas ~128/178/185 pasan a subcomandos del mismo ejecutable (p. ej. `cameraai worker`, `cameraai audio-worker`) para funcionar en un `.exe` congelado | Codificador | Funciona igual desde `python -m cameraai` y desde el `.exe`; prueba automática del subcomando |
| W-05 | Cierre limpio de procesos hijos en Windows (sin `killpg`: usar `CREATE_NEW_PROCESS_GROUP`/job object); `SIGTERM` y Ctrl+C | Codificador | Tras cerrar la app no quedan `python`, `go2rtc` ni `ffmpeg` huérfanos (evidencia con `tasklist`) |
| W-06 | Localizar ejecutables en Windows: `ffmpeg.exe`/`ffprobe.exe` en `tools/bin` además del PATH (`probe.py` y `webcams.py` usan `shutil.which`/`"ffmpeg"` a secas) | Codificador | Funciona sin ffmpeg en el PATH del sistema |
| W-07 | Revisar dónde queda la clave Fernet (`secrets_store.py`) en Windows y proteger permisos (ACL de la carpeta del usuario o DPAPI) | Arquitecto → Codificador | Veredicto del Arquitecto; clave no legible por otros usuarios del equipo |
| W-08 | Un solo servidor por equipo e instancia única (`instance.py`) y puerto 8080 ocupado: comprobar en Windows | Codificador | Segunda ejecución no abre otro servidor; mensaje claro |

### Fase C — Dependencias (pasos 3 y 4: ffmpeg y GPU)
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-09 | `tools/fetch_ffmpeg.py` para Windows x64: URL de versión fija + SHA-256 (hoy solo macOS arm64). Elegir build y **licencia** (LGPL preferible a GPL por redistribución) | Codificador (+ Arquitecto para licencia) | Descarga verificada por hash; `ffmpeg -version` corre; licencia y aviso documentados |
| W-10 | `requirements-windows.txt` (o marcadores de entorno): `onnxruntime-directml` en Windows; comprobar `pick_providers` | Codificador | En equipo con GPU se elige `DmlExecutionProvider`; sin GPU cae a CPU sin errores; `python -m cameraai doctor` lo informa |
| W-11 | Validar `vosk` (DLL nativas) y modelos de edad/sexo y voz en Windows; revisar la licencia de cada modelo para redistribuirlo | Codificador + Arquitecto | Detección de palabras y demografía funcionan en Windows; licencias anotadas en `docs/` |
| W-12 | Benchmark en Windows (`tools/benchmark.py`) con CPU y DirectML para fijar tope de cámaras | Codificador | Tabla medida, reemplaza supuestos de `PLAN_VISOR_WEB.md` §7 para Windows |

### Fase D — Webcams (paso 2)
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-13 | Validar `dshow` con una webcam real: listado (`parse_dshow`), nombres con espacios/acentos, fuente go2rtc `ffmpeg:device?...` | QA → Codificador | Webcam visible en el visor de Windows; capturas de pantalla como evidencia |
| W-14 | Permiso de cámara de Windows (Privacidad → Cámara) y mensaje guiado si está bloqueado | Codificador + UX/UI | Mensaje claro cuando falta el permiso |

### Fase E — Instalador directo (paso 1)
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-15 | `instalar_windows.ps1`: equivalente a `instalar.command` (Python, venv, dependencias, go2rtc, ffmpeg, modelos con SHA-256, acceso directo) para pruebas internas | Codificador | Instalación limpia en Windows 11 virgen; `doctor` sin errores; icono en el menú Inicio |
| W-16 | Iniciar/detener en Windows (equivalente a `packaging/iniciar.sh` y `detener.sh`): lanzador sin consola, log en `%APPDATA%\CameraAI\logs` | Codificador | Doble clic abre la app; cerrar la detiene |
| W-17 | Lanzador con ventana (WebView2) o icono de bandeja que abre el navegador | UX/UI + Codificador | Se ve como una app, no como un servidor; abre `http://127.0.0.1:8080` |
| W-18 | Congelar con PyInstaller `--onedir`, sin UPX (`packaging/windows/build_windows.ps1`), que GitHub ejecuta: Python, dependencias, go2rtc, ffmpeg/ffprobe (descargados con SHA-256 en la compilación) y modelos (~141 MB) dentro. Sin descargas al abrir la app | Codificador | El paquete corre en un Windows limpio, sin Python ni Internet; tamaño medido y anotado |
| W-19 | Instalador `.exe` con Inno Setup (`installer.iss`), generado por GitHub: instala por usuario sin admin, desinstala conservando datos, crea acceso directo | Codificador | Instalar, abrir, desinstalar y reinstalar sin perder datos (evidencia del usuario en su PC) |
| W-28 | Publicar en GitHub **ambos** (`.exe` y `.msix` + `.cer`): artefacto en cada ejecución y *Release* al empujar una etiqueta `v*`. Quitar `pytest` del flujo | Codificador | El usuario descarga ambos desde GitHub; los nombres incluyen versión y *commit*; la clave privada de prueba no se publica |
| W-29 | Guía corta de prueba para el usuario (`packaging/windows/PRUEBAS.md`) y plantilla de reporte (qué enviar, dónde están los logs, cómo ejecutar `doctor`) | Documentador | El usuario hace una ronda de pruebas solo con esa guía |
| W-20 | Firma de código (certificado) del `.exe` para evitar SmartScreen | PO (compra) + Codificador | `signtool verify` correcto; sin advertencia roja en instalación |

### Fase F — Paquete MSIX y Microsoft Store
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| F-01 | Cuenta de Partner Center y reserva del nombre «CameraAI» (identidad y *Publisher*) | PO | Cuenta activa, nombre reservado, datos de identidad entregados |
| W-21 | `AppxManifest.xml` (identidad, `runFullTrust`, capacidades de red local y webcam, `startupTask` opcional) y logos en los tamaños de Windows. GitHub arma el `.msix` con `makeappx` y lo firma con un **certificado de prueba** (`CameraAI-test.cer` público) | Codificador + UX/UI | El `.msix` se genera sin errores y se instala en la PC limpia tras importar el `.cer` una vez |
| W-22 | Datos del paquete: rutas de escritura (MSIX redirige `%APPDATA%`), primer arranque, actualización conserva datos | Codificador | Instalar versión N, crear usuario y cámara, actualizar a N+1: datos intactos |
| W-23 | Pasar el *Windows App Certification Kit (WACK)* | QA | Informe WACK sin fallos bloqueantes |
| W-24 | Política de privacidad pública (cámaras, biometría, audio, envío al servidor) y aviso en la ficha de la Store | PO + Documentador, con revisión legal (T-005) | URL publicada; coincide con lo que la app realmente hace |
| W-25 | Ficha de la Store: descripción en español, capturas, categoría, clasificación por edad, notas para certificación (qué es `runFullTrust`, por qué escucha en 127.0.0.1) | PO + Documentador | Envío completo en Partner Center |
| W-26 | Enviar a certificación y atender observaciones | PO | App publicada (o en «privada/enlace directo» primero) |

### Fase G — Documentación
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-27 | `docs/WINDOWS.md` (requisitos, instalación, solución de problemas, qué fue verificado), actualizar README, CLAUDE.md («Windows: probado/no probado») y `INSTALACION_AGENTE.md` | Documentador (solo tras QA) | Solo contiene lo verificado en W-03…W-23 |

## 3. Riesgos

| Riesgo | Efecto | Mitigación |
|---|---|---|
| Claude no puede ver la PC de pruebas | Errores solo visibles al usuario | Reportes con `doctor`, logs y capturas (W-29); nada pasa a `verified` sin ellos |
| PC de pruebas ya con Python/ffmpeg | Oculta dependencias faltantes | Probar con Windows Sandbox, cuenta nueva o VM (§0.2) |
| MSIX de prueba no se instala sin confiar en el certificado | Bloquea la prueba | Importar el `.cer` una vez (§0.2) o usar el `.exe` |
| Artefactos de Actions caducan (90 días) | Se pierde el instalador de una versión | Usar *Releases* con etiqueta (W-28) |
| ffmpeg GPL al redistribuir | Obligaciones de código fuente | Preferir build LGPL (W-09); si no, aviso y enlace al código |
| Licencia de modelos (edad/sexo, voz, YOLOX) | No se pueden empaquetar | Revisar en W-11 antes de W-18 |
| Antivirus/SmartScreen con `.exe` congelado | Falsos positivos | Firma (W-20); en Store la firma la pone Microsoft |
| Rechazo de la Store por biometría/privacidad | Retraso | W-24 + funciones sensibles apagadas por defecto; publicar primero sin ellas si T-005 sigue abierta |
| `runFullTrust` y servidor local | Preguntas en certificación | Explicarlo en notas de W-25 |
| Webcam `dshow` con nombres raros | No se detecta | W-13 con varias marcas |

## 4. Criterio de «listo para Windows»

1. Pruebas automáticas verdes en Windows (W-03, ejecutadas en local en la PC del usuario).
2. **En la PC con Windows (limpia) del usuario**: instalación sin instalar nada extra, con el `.exe` o el `.msix` descargados de GitHub y flujo completo: crear admin, agregar cámara, ver video, conteo con IA (W-15…W-19).
3. Webcam funcionando en esa PC (W-13), con evidencia aportada por el usuario.
4. `.msix` pasa WACK (W-23) y la ficha está enviada (W-25).

## 5. Estimación de esfuerzo (orientativa)

A–D: unos 3–5 días de trabajo con el equipo Windows disponible. E: 3–4 días. F: 2–3 días de trabajo más
**tiempo de espera** de la certificación de Microsoft (suele tomar de 1 a 3 días hábiles por envío, no depende de nosotros).

## 6. Primera ronda recomendada

~~W-01~~ → ~~W-02~~ → W-03 (resultado de la CI) → W-04/W-05/W-06 (en ese orden, mismo archivo `__main__.py`) → W-09/W-10 en paralelo → W-28 (para poder descargar) → W-15/W-16 → primera ronda de pruebas del usuario → W-13.

La primera descarga útil para el usuario llega con W-28 y un empaquetado mínimo (W-18); antes de eso no hay nada instalable que probar.
