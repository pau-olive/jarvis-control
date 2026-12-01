# Lanza el escucha de voz de Jarvis y su HUD, y los mantiene vivos.
# Debe correr en la sesion interactiva del usuario: el audio y la pantalla no
# existen en la sesion 0.
$ErrorActionPreference = "Continue"
$dir = "C:\Jarvis\voice"
Set-Location $dir

# El HUD tiene su propia tarea (Jarvis-Hud); aqui solo nos aseguramos de que vive
if (-not (Get-Process pythonw -EA SilentlyContinue)) { schtasks /run /tn Jarvis-Hud | Out-Null }

while ($true) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path "$dir\jarvis-voice.log" -Value "$ts [supervisor] arrancando jarvis_voice.py"
    & python "$dir\jarvis_voice.py" *>> "$dir\jarvis-voice-stdout.log"
    if (-not (Get-Process pythonw -EA SilentlyContinue)) { schtasks /run /tn Jarvis-Hud | Out-Null }
    Start-Sleep -Seconds 10
}
