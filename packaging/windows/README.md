# CameraAI para Windows — empaquetado

Aquí vive **solo lo específico de Windows**. El código de la app (`cameraai/`), `tools/` y `tests/` son los mismos que en macOS.
Plan y tareas: [`PLAN_WINDOWS.md`](../../PLAN_WINDOWS.md). **Nada de esta carpeta está probado en Windows todavía** (se escribió desde macOS).

## Contenido

| Archivo | Tarea | Para qué |
|---|---|---|
| `entry.py` | W-04 | Punto de entrada del `.exe`: sin argumentos abre la bandeja; con argumentos actúa como `python -m cameraai` |
| `cameraai.spec` | W-18 | PyInstaller `--onedir`, sin UPX: `CameraAI.exe` (sin consola) y `CameraAI-cli.exe` (con consola) |
| `build_windows.ps1` | W-18 | Descarga go2rtc/ffmpeg/modelos con SHA-256, genera iconos y congela |
| `smoke_test.ps1` | W-05/W-18 | Prueba de humo del paquete: doctor, servidor y cierre sin procesos huérfanos |
| `installer.iss` | W-19 | Instalador `.exe` (Inno Setup), por usuario, conserva los datos al desinstalar |
| `AppxManifest.xml`, `make_msix.ps1` | W-21 | Paquete MSIX firmado con certificado de prueba |
| `crear_certificado_prueba.ps1` | W-21 | Opcional: certificado de prueba permanente (se importa una sola vez) |
| `PRUEBAS.md` | W-29 | Guía para la PC de pruebas y qué reportar |
| `THIRD_PARTY.md` | W-09 | Licencias incluidas (ffmpeg es GPL) |
| `out/` | — | Salidas (no se versionan) |

El flujo `.github/workflows/windows.yml` ejecuta todo esto en GitHub y publica los instaladores en **Releases**.

## Reglas

- Salidas (`out/`, `*.msix`, `*.exe`, `*.pfx`) **no se versionan** (ver `.gitignore`). Los certificados y claves nunca van al repo.
- Scripts `.ps1`/`.iss` en CRLF y `.sh` en LF (`.gitattributes`).
- No se incluyen credenciales de cámaras ni claves en ningún paquete.
- Funciones sensibles (reconocimiento, edad/sexo, palabras en audio) siguen **apagadas por defecto**.
- Endurecimiento del PC (BitLocker, BIOS, cuenta de servicio) queda **fuera de esta etapa**.
