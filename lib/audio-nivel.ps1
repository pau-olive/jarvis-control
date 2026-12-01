# NIVEL del volumen maestro de Windows (0-100), leido del ENDPOINT de Core Audio.
# Hermano de audio-pico.ps1: aquel dice si SUENA algo, este dice a que volumen
# esta puesto el aparato.
#
# POR QUE NO waveOutGetVolume, que es la receta de dos lineas que sale por ahi:
# medido en el portatil el 25/09/2026, devuelve 0xFFFFFFFF (el maximo) y NO SE
# MUEVE aunque se suba o se baje el volumen: es el volumen de una sesion waveOut
# que no existe, no el del sistema. Servia para dar por buena cualquier prueba.
#
# Si se define $nivel (0-100) lo PONE; si no, solo lo lee. Imprime el nivel final.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
public class MMDeviceEnumeratorComObject2 { }
[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDeviceEnumerator2 {
  int NotImpl1();
  int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice2 ppDevice);
}
[ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDevice2 {
  int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
}
[ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioEndpointVolume {
  int NotImpl1(); int NotImpl2();
  int GetChannelCount(out int c);
  int SetMasterVolumeLevel(float level, ref Guid ctx);
  int SetMasterVolumeLevelScalar(float level, ref Guid ctx);
  int GetMasterVolumeLevel(out float level);
  int GetMasterVolumeLevelScalar(out float level);
}
public class JarvisVolumen {
  static IAudioEndpointVolume Ep() {
    IMMDeviceEnumerator2 en = (IMMDeviceEnumerator2)(new MMDeviceEnumeratorComObject2());
    IMMDevice2 dev; en.GetDefaultAudioEndpoint(0, 1, out dev);
    Guid iid = typeof(IAudioEndpointVolume).GUID;
    object o; dev.Activate(ref iid, 1, IntPtr.Zero, out o);
    return (IAudioEndpointVolume)o;
  }
  public static float Lee() { float v; Ep().GetMasterVolumeLevelScalar(out v); return v; }
  public static void Pon(float v) { Guid g = Guid.Empty; Ep().SetMasterVolumeLevelScalar(v, ref g); }
}
"@ -ErrorAction Stop
if ($null -ne $nivel -and "$nivel" -ne "") {
  [JarvisVolumen]::Pon([float]$nivel / 100.0)
  Start-Sleep -Milliseconds 150
}
[Math]::Round([JarvisVolumen]::Lee() * 100)
