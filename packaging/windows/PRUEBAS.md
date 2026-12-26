# Probar CameraAI en Windows (guía para la PC de pruebas)

Los instaladores los compila GitHub; usted solo los descarga y prueba. **No hay que instalar Python, ffmpeg ni nada más.**

## 1. Descargar
Repositorio en GitHub → **Releases** → «Windows (última compilación)». Archivos:

| Archivo | Para qué |
|---|---|
| `CameraAI-<versión>-<commit>-setup.exe` | Instalador directo (lo más fácil) |
| `CameraAI-<versión>-<commit>.msix` | Paquete de la Store (firmado con certificado de prueba) |
| `CameraAI-test.cer` | Certificado de prueba, solo para el `.msix` |

## 2a. Instalar con el `.exe`
1. Doble clic. Windows mostrará «Windows protegió su PC» (el archivo no está firmado todavía): **Más información → Ejecutar de todas formas**.
2. Siguiente… Finalizar. Se instala solo para su usuario, sin administrador.
3. Se abre un icono en la bandeja del sistema y el navegador en `http://127.0.0.1:8080`.

## 2b. Instalar con el `.msix` (opcional)
1. Una sola vez, como administrador, en PowerShell, desde la carpeta de descargas:
   ```powershell
   Import-Certificate -FilePath .\CameraAI-test.cer -CertStoreLocation Cert:\LocalMachine\TrustedPeople
   ```
2. Doble clic en el `.msix` → Instalar.
3. Si el certificado cambia en cada compilación, hay que repetir el paso 1 con el `.cer` nuevo. Para que sea siempre el mismo, vea `crear_certificado_prueba.ps1`.
4. Al **desinstalar** un MSIX Windows borra también sus datos; con el `.exe` los datos se conservan.

## 3. Qué probar (en este orden)
1. Abre la app y aparece la pantalla para crear el administrador.
2. Crear el administrador y entrar.
3. Agregar la **webcam** (Configuración → Privacidad y seguridad → Cámara debe permitir «aplicaciones de escritorio»).
4. Agregar una **cámara IP** de la misma red (Windows preguntará por el Firewall: permitir en redes privadas).
5. Activar el conteo con IA y comprobar que cuenta personas.
6. «Salir» desde el icono de la bandeja y comprobar en el Administrador de tareas que no quedan `CameraAI`, `go2rtc` ni `ffmpeg`.
7. Reabrir, cerrar sesión de Windows, reiniciar el equipo y abrir otra vez.
8. Desinstalar y reinstalar (con el `.exe` deben conservarse usuarios y cámaras).

## 4. Qué enviarme en cada ronda
- Versión (el nombre del archivo) y si fue `.exe` o `.msix`.
- En qué paso falló o funcionó, con una **captura de pantalla**.
- La salida de `doctor` (solo con el `.exe`): abra PowerShell y ejecute
  ```powershell
  & "$env:LOCALAPPDATA\Programs\CameraAI\CameraAI-cli.exe" doctor
  ```
- El archivo de registro: menú del icono de bandeja → **Ver registros** (`%APPDATA%\CameraAI\logs\cameraai.log`).
- **Nunca** usuarios ni claves de cámaras.

## 5. Datos de la PC de pruebas (una sola vez)
Versión y edición de Windows (Home/Pro), GPU, RAM, si tiene webcam, si tiene Python instalado, si su usuario es administrador.
