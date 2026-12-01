# Jarvis-CerrarChrome.ps1 - cierra Chrome LIMPIAMENTE desde la sesion de Pau.
#
# Por que una tarea programada y no `taskkill` por SSH: la sesion de SSH vive en
# otra sesion de Windows y NO ve las ventanas de Pau, asi que taskkill no cierra
# nada (probado el 12/09: "no se ha cerrado limpio" con 31 procesos vivos). Desde
# la sesion interactiva, CloseMainWindow() es exactamente darle a la X: Chrome
# guarda su tarro de cookies y sale en orden, que es justo lo que NO paso la
# madrugada del 12/09 y por lo que Pau perdio todas sus sesiones.
$ErrorActionPreference = 'Continue'
foreach ($vuelta in 1..3) {
    $ventanas = @(Get-Process chrome -EA SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })
    if ($ventanas.Count -eq 0) { break }
    foreach ($p in $ventanas) { $p.CloseMainWindow() | Out-Null }
    Start-Sleep -Seconds 4
}
Start-Sleep -Seconds 3
$quedan = @(Get-Process chrome -EA SilentlyContinue).Count
Set-Content -Path 'C:\Jarvis\cerrar-chrome.out' -Value "quedan=$quedan" -Encoding UTF8
