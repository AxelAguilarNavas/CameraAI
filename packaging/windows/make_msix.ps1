# Arma y firma el MSIX con el contenido de out\dist\CameraAI.
#   -Version  x.y.z.0   -Name  identidad del paquete   -Publisher  "CN=..."   -PublisherDisplay  nombre visible
# Certificado de PRUEBA: si existen las variables MSIX_TEST_PFX_BASE64 y MSIX_TEST_PFX_PASSWORD se usa ese (el mismo en
# cada compilación: se importa una sola vez). Si no, se crea uno nuevo en cada ejecución (hay que importar su .cer cada vez).
# Con -Store no se firma: Microsoft firma el paquete al publicarlo (la identidad sale de Partner Center).
param(
    [Parameter(Mandatory)][string]$Version,
    [string]$Name = "Servitecsa.CameraAI",
    [string]$Publisher = "CN=Servitecsa CameraAI Test",
    [string]$PublisherDisplay = "Servitecsa",
    [string]$DisplayName = "CameraAI",
    [switch]$Store,          # para la Microsoft Store: sin firmar (Microsoft lo firma) y con la identidad de Partner Center
    [string]$Dist = (Join-Path $PSScriptRoot "out\dist\CameraAI"),
    [string]$OutDir = (Join-Path $PSScriptRoot "out\msix"),
    [string]$OutName = "CameraAI-$Version"
)
$ErrorActionPreference = "Stop"

# La versión más reciente del SDK que traiga makeappx.exe y signtool.exe (algunas carpetas antiguas no los tienen).
$sdk = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64" -Directory -ErrorAction SilentlyContinue |
    Where-Object { (Test-Path (Join-Path $_.FullName "makeappx.exe")) -and (Test-Path (Join-Path $_.FullName "signtool.exe")) } |
    Sort-Object { [version]($_.Parent.Name) } -Descending | Select-Object -First 1
if (-not $sdk) { throw "No se encontró el Windows SDK (makeappx.exe, signtool.exe)." }
Write-Host "Windows SDK: $($sdk.FullName)"
$makeappx = Join-Path $sdk.FullName "makeappx.exe"
$signtool = Join-Path $sdk.FullName "signtool.exe"

$layout = Join-Path $OutDir "layout"
if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
New-Item -ItemType Directory -Path $layout | Out-Null
Copy-Item -Recurse -Force (Join-Path $Dist "*") $layout
New-Item -ItemType Directory -Path (Join-Path $layout "Assets") | Out-Null
Copy-Item (Join-Path $PSScriptRoot "out\assets\*.png") (Join-Path $layout "Assets")

$xml = Get-Content (Join-Path $PSScriptRoot "AppxManifest.xml") -Raw -Encoding UTF8
$xml = $xml.Replace("@NAME@", $Name).Replace("@PUBLISHER@", $Publisher).Replace("@PUBLISHER_DISPLAY@", $PublisherDisplay).Replace("@DISPLAY_NAME@", $DisplayName).Replace("@VERSION@", $Version)
[IO.File]::WriteAllText((Join-Path $layout "AppxManifest.xml"), $xml, (New-Object Text.UTF8Encoding($false)))

$msix = Join-Path $OutDir "$OutName.msix"
& $makeappx pack /d $layout /p $msix /o
if ($LASTEXITCODE -ne 0) { throw "makeappx falló ($LASTEXITCODE)" }

if ($Store) {
    Remove-Item -Recurse -Force $layout
    Write-Host "Listo (modo tienda, sin firmar): $msix"
    return
}

# --- firma de prueba
$pfx = Join-Path $OutDir "test.pfx"
$cer = Join-Path $OutDir "CameraAI-test.cer"
if ($env:MSIX_TEST_PFX_BASE64 -and $env:MSIX_TEST_PFX_PASSWORD) {
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:MSIX_TEST_PFX_BASE64))
    $pwd = $env:MSIX_TEST_PFX_PASSWORD
    $cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2($pfx, $pwd)
    if ($cert.Subject -ne $Publisher) { throw "El certificado de prueba ($($cert.Subject)) no coincide con -Publisher ($Publisher)." }
    Write-Host "Certificado de prueba persistente: $($cert.Thumbprint)"
} else {
    $pwd = [guid]::NewGuid().ToString("N")
    $cert = New-SelfSignedCertificate -Type Custom -Subject $Publisher -KeyUsage DigitalSignature -FriendlyName "CameraAI test" `
        -CertStoreLocation "Cert:\CurrentUser\My" -KeyExportPolicy Exportable `
        -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
    Export-PfxCertificate -Cert $cert -FilePath $pfx -Password (ConvertTo-SecureString $pwd -AsPlainText -Force) | Out-Null
    Write-Host "Certificado de prueba NUEVO (distinto en cada compilación): $($cert.Thumbprint)"
}
Export-Certificate -Cert $cert -FilePath $cer | Out-Null

& $signtool sign /fd SHA256 /f $pfx /p $pwd $msix
if ($LASTEXITCODE -ne 0) { throw "signtool falló ($LASTEXITCODE)" }

Remove-Item -Force $pfx                                   # la clave privada nunca queda en la salida
Remove-Item -Recurse -Force $layout
$mb = [math]::Round((Get-Item $msix).Length / 1MB)
Write-Host "Listo: $msix ($mb MB) y $cer"
