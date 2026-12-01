# Despierta la pantalla y dice en que estado esta la sesion.
# Espera $accion = 'despertar' | 'estado'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class JarvisDesp {
  [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr wp, IntPtr lp, uint flags, uint ms, out IntPtr res);
  [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);
  [DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, uint f, IntPtr e);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@ -ErrorAction Stop

$bloqueada = [bool](Get-Process LogonUI -EA SilentlyContinue)
$scr = Get-CimInstance Win32_Process -EA SilentlyContinue | Where-Object { $_.Name -like "*.scr" }

if ($accion -eq 'estado') {
  $vs = [System.Windows.Forms.SystemInformation]::VirtualScreen
  $fg = [JarvisDesp]::GetForegroundWindow()
  "PANTALLA=" + $vs.X + "," + $vs.Y + "," + $vs.Width + "," + $vs.Height +
  " BLOQUEADA=" + $bloqueada + " SALVAPANTALLAS=" + [bool]$scr +
  " FOREGROUND=" + $(if ($fg -eq [IntPtr]::Zero) { "0" } else { "si" })
  exit
}

if ($bloqueada) {
  "BLOQUEADA: la sesion esta bloqueada; no puedo verla ni manejarla sin la contrasena de Pau"
  exit
}
$hecho = @()
if ($scr) {
  foreach ($p in $scr) { Stop-Process -Id $p.ProcessId -Force -EA SilentlyContinue }
  Start-Sleep -Milliseconds 700
  $hecho += "salvapantallas cerrado"
}
[JarvisDesp]::SetThreadExecutionState(0x80000002) | Out-Null
$res = [IntPtr]::Zero
[JarvisDesp]::SendMessageTimeout([IntPtr]0xFFFF, 0x0112, [IntPtr]0xF170, [IntPtr](-1), 2, 1000, [ref]$res) | Out-Null
Start-Sleep -Milliseconds 500
# Entrada minima e inocua: la tecla Control SOLA. No escribe nada, no cierra
# nada y no puede colarse en un documento abierto (a diferencia de un espacio o
# un Intro). Y no se mueve el raton, que le desplazaria el cursor a Pau.
[JarvisDesp]::keybd_event(0x11,0,0,[IntPtr]::Zero)
[JarvisDesp]::keybd_event(0x11,0,2,[IntPtr]::Zero)
Start-Sleep -Milliseconds 400
[JarvisDesp]::SetThreadExecutionState(0x80000000) | Out-Null
if ($hecho.Count -eq 0) { "DESPERTADA (ya estaba despierta)" } else { "DESPERTADA (" + ($hecho -join "; ") + ")" }
