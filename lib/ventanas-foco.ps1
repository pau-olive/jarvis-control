# Ventanas REALES del escritorio y foco que de verdad sube la ventana.
# Get-Process no vale: da ventanas fantasma (titulo de una ventana que ya no
# existe) y se deja las de la Store (MainWindowHandle = 0). Por eso `ventanas`
# listaba «Spotify» y `foco` decia que no la encontraba.
# Espera $accion ('listar' o 'foco') y, para foco, $buscado.
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class JarvisWin {
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetWindowTextLength(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr h, bool alt);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool c);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  public static List<string> Listar() {
    var res = new List<string>();
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      if (!IsWindowVisible(h)) return true;
      int n = GetWindowTextLength(h);
      if (n == 0) return true;
      StringBuilder sb = new StringBuilder(n + 2);
      GetWindowText(h, sb, sb.Capacity);
      string t = sb.ToString().Trim();
      if (t.Length == 0) return true;
      uint pid = 0; GetWindowThreadProcessId(h, out pid);
      res.Add(h.ToInt64() + "\t" + pid + "\t" + t);
      return true;
    }, IntPtr.Zero);
    return res;
  }
  public static bool Traer(IntPtr h) {
    if (IsIconic(h)) { ShowWindow(h, 9); System.Threading.Thread.Sleep(250); }
    IntPtr fg = GetForegroundWindow();
    uint pidFg; uint tidFg = GetWindowThreadProcessId(fg, out pidFg);
    uint tidMe = GetCurrentThreadId();
    bool att = (tidFg != 0 && tidFg != tidMe) && AttachThreadInput(tidMe, tidFg, true);
    BringWindowToTop(h); SetForegroundWindow(h); SwitchToThisWindow(h, true);
    if (att) AttachThreadInput(tidMe, tidFg, false);
    System.Threading.Thread.Sleep(400);
    return GetForegroundWindow() == h;
  }
}
"@ -ErrorAction Stop

$filas = @()
foreach ($linea in [JarvisWin]::Listar()) {
  $c = $linea -split "`t", 3
  $pn = (Get-Process -Id ([int]$c[1]) -EA SilentlyContinue).ProcessName
  $filas += [PSCustomObject]@{ Handle = [int64]$c[0]
                               ProcessName = $(if ($pn) { $pn } else { "?" })
                               Id = [int]$c[1]
                               MainWindowTitle = $c[2] }
}

if ($accion -eq 'listar') {
  $filas | Select-Object ProcessName, Id, MainWindowTitle | ConvertTo-Json -Compress
  exit
}

$q = $buscado.ToLower()
$m = $filas | Where-Object { $_.MainWindowTitle.ToLower().Contains($q) } | Select-Object -First 1
if (-not $m) { $m = $filas | Where-Object { $_.ProcessName.ToLower().Contains($q) } | Select-Object -First 1 }
if (-not $m) { "ERROR: no encuentro ninguna ventana que contenga: $buscado"; exit }
$ok = [JarvisWin]::Traer([IntPtr]$m.Handle)
if (-not $ok) { Start-Sleep -Milliseconds 200; $ok = [JarvisWin]::Traer([IntPtr]$m.Handle) }
if ($ok) { "foco en: " + $m.MainWindowTitle }
else {
  $fg = [JarvisWin]::GetForegroundWindow()
  $sb = New-Object System.Text.StringBuilder 512
  [JarvisWin]::GetWindowText($fg, $sb, 512) | Out-Null
  $quien = if ($fg -eq [IntPtr]::Zero) { "NADA (sesion sin escritorio activo)" } else { $sb.ToString() }
  "ERROR: no he podido traer al frente: " + $m.MainWindowTitle + " (delante sigue: $quien)"
}
