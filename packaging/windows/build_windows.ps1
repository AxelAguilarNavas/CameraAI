# Compila CameraAI para Windows: descarga go2rtc, ffmpeg y modelos (con SHA-256) y congela todo con PyInstaller.
# Resultado: packaging\windows\out\dist\CameraAI\  (CameraAI.exe, CameraAI-cli.exe y _internal\)
# Lo ejecuta GitHub Actions (.github/workflows/windows.yml); también sirve en una PC con Windows, Python 3.12 y Git.
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $root

function Run($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Falló: $exe $($arguments -join ' ') (código $LASTEXITCODE)" }
}

Write-Host "== Dependencias de la app y de empaquetado"
Run python @("-m", "pip", "install", "-r", "requirements.txt", "pyinstaller>=6")

Write-Host "== go2rtc, ffmpeg y modelos (verificados con SHA-256)"
Run python @("tools\fetch_go2rtc.py")
Run python @("tools\fetch_ffmpeg.py")
Run python @("tools\fetch_models.py", "nano", "s", "demografia", "rostros", "voz")

Write-Host "== Iconos"
Run python @("tools\make_ico.py")

Write-Host "== PyInstaller"
$out = Join-Path $root "packaging\windows\out"
Run python @("-m", "PyInstaller", "--noconfirm", "--clean",
             "--distpath", (Join-Path $out "dist"), "--workpath", (Join-Path $out "build"),
             "packaging\windows\cameraai.spec")

$dist = Join-Path $out "dist\CameraAI"
if (-not (Test-Path (Join-Path $dist "CameraAI.exe"))) { throw "No se generó CameraAI.exe" }
$mb = [math]::Round(((Get-ChildItem $dist -Recurse | Measure-Object Length -Sum).Sum) / 1MB)
Write-Host "Listo: $dist ($mb MB)"
