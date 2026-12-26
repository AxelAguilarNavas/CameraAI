# Prueba de humo del paquete congelado (sin webcam ni cámaras): doctor, servidor y cierre sin procesos huérfanos.
# Uso: powershell -File packaging\windows\smoke_test.ps1 [-Dist <carpeta CameraAI>]
param([string]$Dist = (Join-Path $PSScriptRoot "out\dist\CameraAI"))
$ErrorActionPreference = "Stop"
$cli = Join-Path $Dist "CameraAI-cli.exe"
$data = Join-Path ([IO.Path]::GetTempPath()) ("cameraai-smoke-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $data | Out-Null
$env:CAMERAAI_DATA = $data
$env:CAMERAAI_NO_BROWSER = "1"
$fail = @()

Write-Host "== doctor"
$json = & $cli doctor | Out-String
if ($LASTEXITCODE -ne 0) { throw "doctor falló" }
$d = ($json | ConvertFrom-Json).checks
Write-Host $json
if (-not $d.ffmpeg)  { $fail += "ffmpeg no se encuentra dentro del paquete" }
if (-not $d.ffprobe) { $fail += "ffprobe no se encuentra dentro del paquete" }
if (-not $d.go2rtc)  { $fail += "go2rtc no se encuentra dentro del paquete" }
if (-not $d.modelos.yolox_nano) { $fail += "falta el modelo yolox_nano" }
if (-not $d.voz) { $fail += "vosk o su modelo no cargan" }

Write-Host "== servidor"
$port = 18080
$srv = Start-Process -FilePath $cli -ArgumentList @("run", "--no-browser", "--port", $port) -PassThru -WindowStyle Hidden
$ok = $false
for ($i = 0; $i -lt 60 -and -not $ok; $i++) {
    Start-Sleep -Seconds 1
    try { $ok = (Invoke-WebRequest "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch { }
}
if (-not $ok) { $fail += "el servidor no respondió en 60 s" }
$children = Get-Process -Name "go2rtc", "ffmpeg", "CameraAI-cli" -ErrorAction SilentlyContinue
Write-Host ("Procesos con el servidor en marcha: " + (($children | ForEach-Object { $_.ProcessName + ":" + $_.Id }) -join ", "))

Write-Host "== cierre brusco (debe llevarse a los hijos)"
Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 5
$left = Get-Process -Name "go2rtc", "ffmpeg", "CameraAI-cli" -ErrorAction SilentlyContinue
if ($left) {
    $fail += ("quedaron procesos huérfanos: " + (($left | ForEach-Object { $_.ProcessName + ":" + $_.Id }) -join ", "))
    $left | Stop-Process -Force -ErrorAction SilentlyContinue
}

Remove-Item -Recurse -Force $data -ErrorAction SilentlyContinue
if ($fail.Count) { Write-Host ("FALLO: " + ($fail -join "; ")); exit 1 }
Write-Host "Prueba de humo correcta."
