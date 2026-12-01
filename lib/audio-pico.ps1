# Mide el PICO DE AUDIO real de la salida por defecto de Windows (Core Audio).
# Es la unica forma de saber si algo SUENA de verdad: que un reproductor este
# abierto no significa que este sonando. Lo lee del ENDPOINT, asi que recoge lo
# que suene en la maquina, venga de Spotify, del navegador o de un video.
# Espera $segs definido por quien lo invoca.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
public class MMDeviceEnumeratorComObject { }
[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDeviceEnumerator {
  int NotImpl1();
  int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppDevice);
}
[ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDevice {
  int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
}
[ComImport, Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioMeterInformation {
  int GetPeakValue(out float pfPeak);
}
public class JarvisAudio {
  public static float Peak() {
    IMMDeviceEnumerator en = (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
    IMMDevice dev; en.GetDefaultAudioEndpoint(0, 1, out dev);
    Guid iid = typeof(IAudioMeterInformation).GUID;
    object o; dev.Activate(ref iid, 1, IntPtr.Zero, out o);
    float p; ((IAudioMeterInformation)o).GetPeakValue(out p);
    return p;
  }
}
"@ -ErrorAction Stop
$max = 0.0
$fin = (Get-Date).AddSeconds([double]$segs)
while ((Get-Date) -lt $fin) {
  try { $v = [JarvisAudio]::Peak() } catch { "ERROR: no puedo leer el medidor de audio: $($_.Exception.Message)"; exit }
  if ($v -gt $max) { $max = $v }
  Start-Sleep -Milliseconds 100
}
$inv = [System.Globalization.CultureInfo]::InvariantCulture
[string]::Format($inv, "PICO_MAX={0:F4}", $max)
if ($max -gt 0.001) { "SUENA: si" } else { "SUENA: no (silencio absoluto durante $segs s)" }
