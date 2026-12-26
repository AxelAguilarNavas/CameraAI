# Plan de implementación — CameraAI en Windows (instalador y Microsoft Store)

**Objetivo (PO):** que CameraAI se instale y funcione en Windows 10/11 (x64) con el mismo código que macOS,
y dejar listos el instalador directo (`.exe`) y el paquete MSIX para la Microsoft Store.

**Estado:** plan, sin implementar. Las tareas `W-xx` son propuestas: el Planificador/PO las pasa a `TASKS.md`
con ID definitivo (la última hoy es T-076). Nada de esto está probado en Windows todavía.

## 0. Restricciones y supuestos

- **Decisión (usuario): se usa GitHub Actions** (`windows-latest`) para pruebas y empaquetado; flujo en `.github/workflows/windows.yml`.
- **No hay Windows en esta Mac.** Todo lo que diga «probado» exige una de estas dos cosas, que hay que decidir primero (W-01):
  una PC o VM con Windows 11 (x64) con webcam, o un runner `windows-latest` de GitHub Actions (sirve para pruebas
  automáticas, **no** para webcams, cámaras reales ni GPU).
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
| W-01 | Decidir dónde se prueba (PC/VM Windows 11 con webcam y/o GitHub Actions) y dejarlo disponible | PO | Entorno nombrado; el usuario confirma acceso |
| W-02 | Workflow de CI `windows-latest`: crea venv, instala `requirements.txt`, corre `python -m pytest tests -q` | Codificador | Ejecución verde (o lista de fallos clasificada) adjunta |

### Fase B — Compatibilidad del código (paso 5: pruebas)
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| W-03 | Correr las pruebas en Windows y clasificar fallos (rutas con `\`, `chmod`, permisos de archivo, codificación de consola, SQLite WAL) | QA → Codificador | Las 45+ pruebas (hoy ~240) pasan o cada fallo tiene causa y arreglo |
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
| W-18 | Congelar con PyInstaller (`packaging/windows/build_windows.ps1`): `.exe` con Python, dependencias, go2rtc, ffmpeg y modelos dentro | Codificador | `.exe` corre en un Windows sin Python ni Internet (los modelos viajan dentro) |
| W-19 | Instalador `.exe` con Inno Setup (`installer.iss`): instala por usuario sin admin, desinstala conservando datos, crea acceso directo | Codificador | Instalar, abrir, desinstalar y reinstalar sin perder datos (evidencia) |
| W-20 | Firma de código (certificado) del `.exe` para evitar SmartScreen | PO (compra) + Codificador | `signtool verify` correcto; sin advertencia roja en instalación |

### Fase F — Paquete MSIX y Microsoft Store
| ID | Tarea | Ejecutor | Criterio de aceptación |
|---|---|---|---|
| F-01 | Cuenta de Partner Center y reserva del nombre «CameraAI» (identidad y *Publisher*) | PO | Cuenta activa, nombre reservado, datos de identidad entregados |
| W-21 | `AppxManifest.xml` (identidad, `runFullTrust`, capacidades de red local y webcam, `startupTask` opcional) y logos en los tamaños de Windows | Codificador + UX/UI | `makeappx pack` genera el `.msix` sin errores |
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
| Sin equipo Windows | Ninguna prueba real posible | W-01 primero; CI cubre solo lo automático |
| ffmpeg GPL al redistribuir | Obligaciones de código fuente | Preferir build LGPL (W-09); si no, aviso y enlace al código |
| Licencia de modelos (edad/sexo, voz, YOLOX) | No se pueden empaquetar | Revisar en W-11 antes de W-18 |
| Antivirus/SmartScreen con `.exe` congelado | Falsos positivos | Firma (W-20); en Store la firma la pone Microsoft |
| Rechazo de la Store por biometría/privacidad | Retraso | W-24 + funciones sensibles apagadas por defecto; publicar primero sin ellas si T-005 sigue abierta |
| `runFullTrust` y servidor local | Preguntas en certificación | Explicarlo en notas de W-25 |
| Webcam `dshow` con nombres raros | No se detecta | W-13 con varias marcas |

## 4. Criterio de «listo para Windows»

1. Pruebas automáticas verdes en Windows (W-03).
2. Instalación limpia con el `.exe` y flujo completo: crear admin, agregar cámara, ver video, conteo con IA (W-15…W-19).
3. Webcam funcionando (W-13).
4. `.msix` pasa WACK (W-23) y la ficha está enviada (W-25).

## 5. Estimación de esfuerzo (orientativa)

A–D: unos 3–5 días de trabajo con el equipo Windows disponible. E: 3–4 días. F: 2–3 días de trabajo más
**tiempo de espera** de la certificación de Microsoft (suele tomar de 1 a 3 días hábiles por envío, no depende de nosotros).

## 6. Primera ronda recomendada

W-01 → W-02 → W-03 → W-04/W-05/W-06 (en ese orden, mismo archivo `__main__.py`) → W-09/W-10 en paralelo → W-13.
