# CameraAI en Windows — estado

**Última actualización:** 2026-12-26. Plan: [`PLAN_WINDOWS.md`](../PLAN_WINDOWS.md). Guía de pruebas: [`packaging/windows/PRUEBAS.md`](../packaging/windows/PRUEBAS.md).

## Qué existe
- Un solo código para macOS, Windows y Linux. Lo específico de Windows está en `packaging/windows/`, `cameraai/winproc.py`, `cameraai/tray.py` y `cameraai/paths.py`.
- GitHub Actions compila (`.github/workflows/windows.yml`) y publica en *Releases* un instalador `.exe` (Inno Setup) y un `.msix`, ambos con Python, ffmpeg, go2rtc y modelos dentro.
- El servidor lanza sus procesos internos con el propio ejecutable (`worker`, `audio-worker`), sin depender de `python -m`.

## Verificado
- En macOS: las 255 pruebas automáticas (incluye `tests/test_windows_support.py`) y la lógica común de rutas, subcomandos y PATH.
- Los hashes SHA-256 de go2rtc 1.11.0 (Windows) y de ffmpeg n8.1.3 (Windows) son los publicados por GitHub; el de go2rtc para macOS arm64 se comprobó descargándolo.

## Sin verificar (hay que probarlo en Windows)
Todo lo demás: compilación de PyInstaller y de Inno Setup, el MSIX y su firma, la bandeja, el *Job Object* que cierra los procesos hijos, `dshow` con webcam real, DirectML, `vosk` y los modelos dentro del paquete, el cierre y reinicio, la instalación y desinstalación. La prueba de humo de CI (`smoke_test.ps1`) cubrirá una parte automática; el resto es manual en la PC de pruebas.

## Fuera de alcance por ahora
Endurecimiento del PC (BitLocker/TPM, BIOS, ejecución como servicio sin inicio de sesión), firma de código del `.exe`, licenciamiento y ofuscación, datos de la Store (Partner Center, política de privacidad, ficha).

## Licencias
ffmpeg se incluye en su variante **GPL** (necesita `libx264` para las webcams); ver `packaging/windows/THIRD_PARTY.md`.
