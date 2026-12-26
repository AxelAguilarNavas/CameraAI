# CameraAI para Windows — empaquetado

Aquí vive **solo lo específico de Windows**. El código de la app (`cameraai/`), `tools/` y `tests/` son los mismos que en macOS.
Plan y tareas: [`PLAN_WINDOWS.md`](../../PLAN_WINDOWS.md). **Nada de esta carpeta está probado en Windows todavía.**

## Contenido previsto (se crea al ejecutar cada tarea)

| Archivo | Tarea | Para qué |
|---|---|---|
| `instalar_windows.ps1` (en la raíz) | W-15 | Instalación de pruebas, equivalente a `instalar.command` |
| `iniciar.ps1` / `detener.ps1` | W-16 | Arranque y parada sin consola, log en `%APPDATA%\CameraAI\logs` |
| `launcher.py` | W-17 | Ventana WebView2 o icono de bandeja |
| `build_windows.ps1` | W-18 | Congela con PyInstaller (`--onedir`, sin UPX) en `out/` |
| `installer.iss` | W-19 | Instalador `.exe` (Inno Setup), instala por usuario |
| `AppxManifest.xml` | W-21 | Identidad, capacidades y logos del MSIX |
| `Assets/` | W-21 | Logos en los tamaños de Windows (hoy vacía) |

## Reglas

- Salidas (`out/`, `*.msix`, `*.exe`, `*.pfx`) **no se versionan** (ver `.gitignore`). Los certificados y claves nunca van al repo.
- Scripts `.ps1`/`.iss` en CRLF y `.sh` en LF (`.gitattributes`).
- No se incluyen credenciales de cámaras ni claves en ningún paquete.
- Funciones sensibles (reconocimiento, edad/sexo, palabras en audio) siguen **apagadas por defecto**.
- Endurecimiento del PC (BitLocker, BIOS, cuenta de servicio) queda **fuera de esta etapa**.
