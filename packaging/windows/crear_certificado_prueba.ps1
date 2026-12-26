# OPCIONAL, una sola vez, en su PC con Windows: crea un certificado de prueba PERMANENTE para firmar el MSIX.
# Así GitHub firma siempre con el mismo y usted importa el .cer una sola vez (si no, cambia en cada compilación).
# Genera en la carpeta actual:  CameraAI-test.cer (público, se importa)  y  secretos-github.txt (NO compartir ni subir).
# Luego cree dos «secrets» en GitHub (Settings > Secrets and variables > Actions):
#   MSIX_TEST_PFX_BASE64   y   MSIX_TEST_PFX_PASSWORD   (valores en secretos-github.txt)
# y borre secretos-github.txt.
$ErrorActionPreference = "Stop"
$publisher = "CN=Servitecsa CameraAI Test"
$pwd = [guid]::NewGuid().ToString("N")
$cert = New-SelfSignedCertificate -Type Custom -Subject $publisher -KeyUsage DigitalSignature -FriendlyName "CameraAI test" `
    -CertStoreLocation "Cert:\CurrentUser\My" -KeyExportPolicy Exportable -NotAfter (Get-Date).AddYears(3) `
    -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
$pfx = Join-Path (Get-Location) "test.pfx"
Export-PfxCertificate -Cert $cert -FilePath $pfx -Password (ConvertTo-SecureString $pwd -AsPlainText -Force) | Out-Null
Export-Certificate -Cert $cert -FilePath (Join-Path (Get-Location) "CameraAI-test.cer") | Out-Null
@("MSIX_TEST_PFX_BASE64=" + [Convert]::ToBase64String([IO.File]::ReadAllBytes($pfx)), "MSIX_TEST_PFX_PASSWORD=" + $pwd) |
    Set-Content (Join-Path (Get-Location) "secretos-github.txt")
Remove-Item $pfx
Remove-Item "Cert:\CurrentUser\My\$($cert.Thumbprint)"
Write-Host "Listo. Publisher del certificado: $publisher"
