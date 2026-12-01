# Abre en la PANTALLA de Pau lo que se le indique en C:\Jarvis\show.txt.
# Necesario porque SSH corre en la sesion 0: un Start-Process desde ahi se abre
# invisible. Esta tarea corre en la sesion interactiva, como Jarvis-Screenshot.
$ErrorActionPreference = "Continue"
$f = "C:\Jarvis\show.txt"
if (-not (Test-Path $f)) { exit }
$objetivo = (Get-Content $f -Raw -Encoding UTF8).Trim()
if (-not $objetivo) { exit }
Add-Content "C:\Jarvis\show.log" -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') -> $objetivo"
try {
    if ($objetivo -match '^(chrome|edge|about|view-source)://') {
        # las paginas internas del navegador solo las abre el propio Chrome
        $chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
                    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe") |
                  Where-Object { Test-Path $_ } | Select-Object -First 1
        Start-Process $chrome -ArgumentList "--new-window", $objetivo -ErrorAction Stop
    } elseif ($objetivo -match '^(https?://|www\.)') {
        Start-Process "chrome.exe" -ArgumentList "--new-window", $objetivo -ErrorAction Stop
    } elseif ($objetivo -match '^msg:') {
        $texto = $objetivo.Substring(4)
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($texto, "Jarvis") | Out-Null
    } else {
        Start-Process $objetivo -ErrorAction Stop
    }
} catch {
    Add-Content "C:\Jarvis\show.log" -Value "  ERROR: $_"
    # ultimo recurso: dejarselo al shell de Windows
    Start-Process "explorer.exe" -ArgumentList $objetivo
}
