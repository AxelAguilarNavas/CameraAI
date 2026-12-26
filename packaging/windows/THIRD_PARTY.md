# Componentes de terceros incluidos en CameraAI para Windows

| Componente | Licencia | Dónde |
|---|---|---|
| Python, FastAPI, Uvicorn, httpx, NumPy, OpenCV, ONNX Runtime (DirectML), cryptography, ifaddr, tzdata, pystray, Pillow, Vosk | Licencias permisivas (PSF, BSD, MIT, Apache-2.0, HPND) de cada proyecto | `_internal\` |
| go2rtc 1.11.0 | MIT, © Alexey Khit — https://github.com/AlexxIT/go2rtc | `tools\go2rtc\` |
| **FFmpeg** (ffmpeg.exe, ffprobe.exe), build n8.1.3-1018-g945159fc5b | **GPL v3** (incluye libx264) — https://ffmpeg.org | `tools\bin\` |
| Modelos de IA (YOLOX, YuNet, SFace, age-gender-recognition-retail-0013, vosk-model-small-es-0.42) | Apache-2.0 / MIT — ver `models\NOTICE.md` | `models\` |

## FFmpeg (GPL)

CameraAI ejecuta `ffmpeg.exe` y `ffprobe.exe` como **programas independientes** (no los enlaza ni los modifica).
Es la build estática «win64-gpl» de FFmpeg-Builds (https://github.com/BtbN/FFmpeg-Builds, etiqueta
`autobuild-2026-11-30-12-45`). El código fuente correspondiente y las instrucciones de compilación están en ese
repositorio y en https://ffmpeg.org/download.html. El texto de la licencia viaja en `tools\bin\FFMPEG_LICENSE.txt`.
Servitecsa entrega el código fuente de FFmpeg a quien lo solicite.
