# Ejecuta en la SESION INTERACTIVA de Pau la accion que le dejen en
# C:\Jarvis\action.json. Necesario porque SSH corre en la sesion 0: desde ahi no
# hay teclado, ni ventanas, ni audio de sesion.
$ErrorActionPreference = "Continue"
$f = "C:\Jarvis\action.json"
$log = "C:\Jarvis\action.log"
if (-not (Test-Path $f)) { exit }
$a = Get-Content $f -Raw -Encoding UTF8 | ConvertFrom-Json
$fecha = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content $log -Value "$fecha $($a.accion) $($a.arg)"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName Microsoft.VisualBasic

if (-not ("Win32Api" -as [type])) {
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class Win32Api {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int x, int y, uint d, UIntPtr e);
  // --- lo que hacia falta para que el foco funcione DE VERDAD ---
  [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr h, bool alt);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetWindowTextLength(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool c);
  [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr wp, IntPtr lp, uint flags, uint ms, out IntPtr res);
  [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  // --- 28/09/2026: QUIEN HAY ENCIMA DE UN PUNTO ---
  // La accion raton movia el cursor y hacia clic sin mirar. Medido ese dia: los 257
  // iconos del escritorio estaban TAPADOS por tres ventanas maximizadas, y el
  // punto -1873,389 (el centro del icono "Mods") era en realidad el area de
  // texto de un Bloc de notas de Pau CON TRABAJO SIN GUARDAR. El doble clic
  // caia dentro del documento. 0 de 5 pasadas abrieron nada y nadie lo dijo.
  // Ahora se pregunta a Windows quien cubre el punto ANTES de tocarlo.
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X; public int Y; }
  [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
  [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h, uint flags);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  // Devuelve "clase<TAB>pid<TAB>titulo" de la ventana RAIZ que cubre el punto.
  public static string EncimaDe(int x, int y) {
    POINT p; p.X = x; p.Y = y;
    IntPtr h = WindowFromPoint(p);
    if (h == IntPtr.Zero) return "";
    IntPtr raiz = GetAncestor(h, 2);   // GA_ROOT
    if (raiz == IntPtr.Zero) raiz = h;
    StringBuilder cls = new StringBuilder(256); GetClassName(raiz, cls, cls.Capacity);
    StringBuilder tit = new StringBuilder(512); GetWindowText(raiz, tit, tit.Capacity);
    uint pid = 0; GetWindowThreadProcessId(raiz, out pid);
    return cls.ToString() + "\t" + pid + "\t" + tit.ToString().Trim();
  }
  // Traer una ventana al frente en Windows no es llamar a SetForegroundWindow:
  // el sistema lo ignora si quien lo pide no tiene el foco. El camino que si
  // funciona es engancharse a la cola de entrada de la ventana que lo tiene
  // (AttachThreadInput), y ademas se COMPRUEBA el resultado.
  public static bool Traer(IntPtr h) {
    if (IsIconic(h)) { ShowWindow(h, 9); System.Threading.Thread.Sleep(250); }
    IntPtr fg = GetForegroundWindow();
    uint pidFg; uint tidFg = GetWindowThreadProcessId(fg, out pidFg);
    uint tidMe = GetCurrentThreadId();
    bool enganchado = (tidFg != 0 && tidFg != tidMe) && AttachThreadInput(tidMe, tidFg, true);
    BringWindowToTop(h);
    SetForegroundWindow(h);
    SwitchToThisWindow(h, true);
    if (enganchado) AttachThreadInput(tidMe, tidFg, false);
    System.Threading.Thread.Sleep(400);
    return GetForegroundWindow() == h;
  }
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  // Las ventanas DE VERDAD, recorriendo el escritorio. Get-Process no vale:
  // las apps de la Store (Calculadora) tienen MainWindowHandle = 0, salian en
  // la lista de `ventanas` pero `foco` no las encontraba nunca. Ahora las dos
  // cosas miran exactamente la misma lista, asi que lo que se lista se puede
  // enfocar. Cada linea: handle <TAB> pid <TAB> titulo
  public static System.Collections.Generic.List<string> Listar() {
    var res = new System.Collections.Generic.List<string>();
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
}
"@
}

function Pulsar([byte]$codigo) {
    [Win32Api]::keybd_event($codigo, 0, 0, [UIntPtr]::Zero)
    [Win32Api]::keybd_event($codigo, 0, 2, [UIntPtr]::Zero)
}

if (-not ("AudioApi" -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
  int _0(); int _1(); int _2(); int _3();
  int SetMasterVolumeLevelScalar(float level, Guid ctx);
  int _5();
  int GetMasterVolumeLevelScalar(out float level);
  int _7(); int _8(); int _9(); int _10(); int _11();
  int SetMute(bool mute, Guid ctx);
  int GetMute(out bool mute);
}
[StructLayout(LayoutKind.Sequential)] struct PropertyKey { public Guid fmtid; public int pid; }
[StructLayout(LayoutKind.Sequential)] struct PropVariant { public ushort vt; ushort r1, r2, r3; public IntPtr p; IntPtr p2; }
[Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IPropertyStore {
  int GetCount(out uint c); int GetAt(uint i, out PropertyKey k);
  int GetValue(ref PropertyKey k, out PropVariant v);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice {
  int Activate(ref Guid id, int ctx, IntPtr p, out IAudioEndpointVolume v);
  int OpenPropertyStore(int acceso, out IPropertyStore ps);
  int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
}
[Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceCollection { int GetCount(out uint n); int Item(uint i, out IMMDevice d); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator {
  int EnumAudioEndpoints(int flujo, int estado, out IMMDeviceCollection col);
  int GetDefaultAudioEndpoint(int flujo, int rol, out IMMDevice dev);
}
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
public class AudioApi {
  static IAudioEndpointVolume Mezclador() {
    var e = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
    IMMDevice d; e.GetDefaultAudioEndpoint(0, 1, out d);
    Guid iid = typeof(IAudioEndpointVolume).GUID;
    IAudioEndpointVolume v; d.Activate(ref iid, 23, IntPtr.Zero, out v);
    return v;
  }
  public static int Leer() { float f; Mezclador().GetMasterVolumeLevelScalar(out f); return (int)Math.Round(f*100); }
  public static void Poner(int p) { Mezclador().SetMasterVolumeLevelScalar(p/100f, Guid.Empty); }
  public static bool Mudo() { bool m; Mezclador().GetMute(out m); return m; }
  public static void Mute(bool m) { Mezclador().SetMute(m, Guid.Empty); }
  // --- TODAS las salidas, no solo la de por defecto ---------------------
  // Hace falta porque con Sunshine/Moonlight el PC tiene mas de una salida
  // (la fisica y la virtual del streaming) y "subir el volumen" a secas puede
  // estar subiendo la que Pau NO esta oyendo.
  static IAudioEndpointVolume VolDe(IMMDevice d) {
    Guid iid = typeof(IAudioEndpointVolume).GUID;
    IAudioEndpointVolume v; d.Activate(ref iid, 23, IntPtr.Zero, out v); return v;
  }
  static string NombreDe(IMMDevice d) {
    IPropertyStore ps; d.OpenPropertyStore(0, out ps);
    PropertyKey k = new PropertyKey();
    k.fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"); k.pid = 14;  // FriendlyName
    PropVariant pv; ps.GetValue(ref k, out pv);
    return pv.p != IntPtr.Zero ? Marshal.PtrToStringUni(pv.p) : "(sin nombre)";
  }
  public static string[] Listar() {
    var e = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
    IMMDeviceCollection col; e.EnumAudioEndpoints(0, 1, out col);   // render, activos
    IMMDevice def; e.GetDefaultAudioEndpoint(0, 1, out def);
    string idDef; def.GetId(out idDef);
    uint n; col.GetCount(out n);
    string[] salida = new string[n];
    for (uint i = 0; i < n; i++) {
      IMMDevice d; col.Item(i, out d);
      string id; d.GetId(out id);
      var v = VolDe(d); float f; v.GetMasterVolumeLevelScalar(out f); bool m; v.GetMute(out m);
      salida[i] = (id == idDef ? "* " : "  ") + NombreDe(d) + " -> " + ((int)Math.Round(f*100)) +
                  "%" + (m ? " SILENCIADO" : "") + "  [" + i + "]";
    }
    return salida;
  }
  public static string Arreglar(string trozo, int porcentaje) {
    var e = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
    IMMDeviceCollection col; e.EnumAudioEndpoints(0, 1, out col);
    uint n; col.GetCount(out n);
    string hechos = "";
    for (uint i = 0; i < n; i++) {
      IMMDevice d; col.Item(i, out d);
      string nom = NombreDe(d);
      if (trozo != "" && nom.ToLower().IndexOf(trozo.ToLower()) < 0) continue;
      // Una salida que no deja tocarse (pasa con las virtuales) no puede
      // llevarse por delante a las demas: se apunta y se sigue.
      try {
        var v = VolDe(d);
        v.SetMute(false, Guid.Empty);
        if (porcentaje >= 0) v.SetMasterVolumeLevelScalar(porcentaje/100f, Guid.Empty);
        float f; v.GetMasterVolumeLevelScalar(out f);
        bool m; v.GetMute(out m);
        hechos += nom + " -> " + ((int)Math.Round(f*100)) + "%" + (m ? " (sigue silenciada)" : " sin silencio") + "\n";
      } catch (Exception ex) {
        hechos += nom + " -> NO se ha dejado tocar: " + ex.Message + "\n";
      }
    }
    return hechos == "" ? "no hay ninguna salida que se llame asi" : hechos.Trim();
  }
}
"@
}

$salida = switch ($a.accion) {
    "escribir" {
        # Se escribe pegando desde el portapapeles, NO con SendKeys tecla a tecla:
        # SendKeys pierde caracteres cuando el texto es largo (una prueba real
        # escribio "ha erito" en vez de "ha escrito" y se comio un espacio).
        Start-Sleep -Milliseconds 150
        $previo = ""
        try { $previo = Get-Clipboard -Raw -EA SilentlyContinue } catch {}
        Set-Clipboard -Value $a.arg
        Start-Sleep -Milliseconds 250
        [System.Windows.Forms.SendKeys]::SendWait("^v")
        Start-Sleep -Milliseconds 400
        # se devuelve el portapapeles a como estaba, que es de Pau
        try { if ($previo) { Set-Clipboard -Value $previo } } catch {}
        "escrito: $($a.arg)"
    }
    "teclas"    { [System.Windows.Forms.SendKeys]::SendWait($a.arg); "teclas: $($a.arg)" }
    "volumen"   {
        # 11/09/2026. Antes esto solo entendia subir/bajar/silencio, PERO
        # contestaba "volumen: <lo que le pidieran>" pasara lo que pasara. Pau
        # pidio "subele el volumen que se escucha flojo", Jarvis mando
        # `volumen 100`, el switch no tenia rama para un numero -asi que no
        # pulso NADA- y la respuesta fue "volumen: 100". Jarvis se lo creyo y le
        # dijo a Pau "Volumen puesto al 100%" con el volumen igual que estaba.
        # Ahora se habla con el mezclador de Windows de verdad: se puede LEER el
        # nivel, PONERLO exacto, y lo que no se entienda se dice que no se
        # entiende en vez de fingir que se ha hecho.
        $arg = "$($a.arg)".Trim()
        if ($arg -match '^[0-9]+$') {
            $n = [int]$arg
            if ($n -lt 0) { $n = 0 }; if ($n -gt 100) { $n = 100 }
            [AudioApi]::Mute($false)
            [AudioApi]::Poner($n)
            Start-Sleep -Milliseconds 200
            "volumen: $([AudioApi]::Leer())%"
        } else {
            switch ($arg) {
                "subir"   { 1..5 | ForEach-Object { Pulsar 0xAF }; Start-Sleep -Milliseconds 200
                            "volumen: $([AudioApi]::Leer())%" }
                "bajar"   { 1..5 | ForEach-Object { Pulsar 0xAE }; Start-Sleep -Milliseconds 200
                            "volumen: $([AudioApi]::Leer())%" }
                "silencio"{ [AudioApi]::Mute($true); "volumen: silenciado" }
                "sonido"  { [AudioApi]::Mute($false); "volumen: $([AudioApi]::Leer())% (sin silencio)" }
                ""        { $m = if ([AudioApi]::Mudo()) { " (silenciado)" } else { "" }
                            "volumen: $([AudioApi]::Leer())%$m" }
                "ver"     { $m = if ([AudioApi]::Mudo()) { " (silenciado)" } else { "" }
                            "volumen: $([AudioApi]::Leer())%$m" }
                default   { "ERROR: no entiendo 'volumen $arg'. Se puede: un numero 0-100, subir, bajar, silencio, sonido, o nada para consultarlo." }
            }
        }
    }
    "audio"     {
        # `audio` a secas: que salidas hay, a que volumen y cual esta silenciada.
        # `audio <trozo del nombre>`: le quita el silencio y la pone al maximo
        # (o al porcentaje que se le diga: "audio steam 80").
        $partes = "$($a.arg)".Trim() -split '\s+', 2
        if ("$($a.arg)".Trim() -eq "") { [AudioApi]::Listar() -join "`n" }
        else {
            $pct = 100
            if ($partes.Count -gt 1 -and $partes[1] -match '^[0-9]+$') { $pct = [int]$partes[1] }
            [AudioApi]::Arreglar($partes[0], $pct)
        }
    }
    "media"     {
        switch ($a.arg) {
            "play"     { Pulsar 0xB3 }   # VK_MEDIA_PLAY_PAUSE
            "siguiente"{ Pulsar 0xB0 }
            "anterior" { Pulsar 0xB1 }
            "parar"    { Pulsar 0xB2 }
        }
        "media: $($a.arg)"
    }
    "foco"      {
        # ANTES: SetForegroundWindow a secas. Windows lo IGNORA cuando lo pide
        # un proceso que no tiene el foco (solo parpadea el boton de la barra de
        # tareas), asi que la ventana se quedaba detras. Pau pidio "abre la
        # calculadora", se abrio... y no la vio nunca. AHORA: restaurar si esta
        # minimizada + el truco del ALT (suelta el bloqueo de primer plano) +
        # SwitchToThisWindow, y se COMPRUEBA con GetForegroundWindow.
        $buscado = $a.arg
        $alias = @{ "bloc de notas" = "notepad"; "notepad" = "notepad";
                    "calculadora" = "calculadora"; "chrome" = "chrome";
                    "explorador" = "explorer" }
        $clave = $buscado.ToLower()
        if ($alias.ContainsKey($clave)) { $buscado = $alias[$clave] }

        $h = [IntPtr]::Zero; $titulo = ""; $proc = ""
        foreach ($linea in [Win32Api]::Listar()) {
            $c = $linea -split "`t", 3
            if ($c[2] -like "*$($a.arg)*" -or $c[2] -like "*$buscado*") {
                $h = [IntPtr][int64]$c[0]; $titulo = $c[2]
                $proc = (Get-Process -Id ([int]$c[1]) -EA SilentlyContinue).ProcessName
                break
            }
        }
        if ($h -eq [IntPtr]::Zero) {
            # segundo intento: por nombre de proceso
            foreach ($linea in [Win32Api]::Listar()) {
                $c = $linea -split "`t", 3
                $pn = (Get-Process -Id ([int]$c[1]) -EA SilentlyContinue).ProcessName
                if ($pn -and ($pn -like "*$buscado*" -or $pn -like "*$($a.arg)*")) {
                    $h = [IntPtr][int64]$c[0]; $titulo = $c[2]; $proc = $pn; break
                }
            }
        }
        if ($h -eq [IntPtr]::Zero) { "ERROR: no encontrada: $($a.arg)" }
        else {
            Pulsar 0x12                                  # ALT: suelta el bloqueo de primer plano
            $ok = [Win32Api]::Traer($h)
            if (-not $ok) { Start-Sleep -Milliseconds 200; $ok = [Win32Api]::Traer($h) }
            if ($ok) { "foco en: $proc $titulo" }
            else {
                # Decir POR QUE: si delante no hay nada (handle 0) es que la
                # sesion no tiene escritorio activo (monitores apagados), no un
                # fallo del comando.
                $fg = [Win32Api]::GetForegroundWindow()
                $sb = New-Object System.Text.StringBuilder 512
                [Win32Api]::GetWindowText($fg, $sb, 512) | Out-Null
                $quien = if ($fg -eq [IntPtr]::Zero) { "NADA (la sesion no tiene ventana en primer plano: monitores apagados o sesion sin escritorio activo)" } else { $sb.ToString() }
                "ERROR: no he podido traer al frente: $proc $titulo (delante sigue: $quien)"
            }
        }
    }
    "despertar" {
        # Enciende el monitor si esta dormido. Jarvis no puede depender de que
        # Pau tenga la pantalla encendida: con los monitores apagados las
        # capturas salen negras y GetForegroundWindow() devuelve 0, asi que no
        # se puede ni mirar ni traer nada al frente.
        # Si la sesion esta BLOQUEADA no hay nada que hacer por software: se
        # dice y punto, en vez de andar simulando cosas.
        if (Get-Process LogonUI -EA SilentlyContinue) {
            "BLOQUEADA: la sesion esta bloqueada; no puedo verla ni manejarla sin la contrasena de Pau"
        } else {
            $hecho = @()
            # EL CULPABLE REAL (31/8): scrnsave.scr, el salvapantallas NEGRO de
            # Windows, con espera de 60 s. Mientras corre, el escritorio activo
            # es "Winsta0\\Screen-saver": las capturas salen negras,
            # GetForegroundWindow() devuelve 0 y no se puede traer nada al
            # frente. Cerrarlo es exactamente lo que hace cualquier tecla; no
            # desbloquea nada ni toca el trabajo de Pau.
            $scr = Get-CimInstance Win32_Process -EA SilentlyContinue | Where-Object { $_.Name -like "*.scr" }
            if ($scr) {
                foreach ($p in $scr) { Stop-Process -Id $p.ProcessId -Force -EA SilentlyContinue }
                Start-Sleep -Milliseconds 700
                $hecho += "salvapantallas cerrado"
            }
            # ES_CONTINUOUS | ES_DISPLAY_REQUIRED: le dice a Windows que hace
            # falta la pantalla (a menudo basta con esto).
            [Win32Api]::SetThreadExecutionState(0x80000002) | Out-Null
            # WM_SYSCOMMAND / SC_MONITORPOWER con -1 = ENCENDER el monitor.
            $res = [IntPtr]::Zero
            [Win32Api]::SendMessageTimeout([IntPtr]0xFFFF, 0x0112, [IntPtr]0xF170, [IntPtr](-1), 2, 1000, [ref]$res) | Out-Null
            Start-Sleep -Milliseconds 500
            # Si aun asi no despierta, una entrada MINIMA e inocua: la tecla
            # Control sola. No escribe nada, no cierra nada y no puede colarse
            # en el documento que Pau tenga abierto (a diferencia de un espacio
            # o un Intro). Nada de mover el raton: eso le mueve el cursor.
            Pulsar 0x11
            Start-Sleep -Milliseconds 400
            [Win32Api]::SetThreadExecutionState(0x80000000) | Out-Null
            $fg = [Win32Api]::GetForegroundWindow()
            if ($fg -eq [IntPtr]::Zero) { $hecho += "OJO: sigue sin haber ventana en primer plano" }
            if ($hecho.Count -eq 0) { "DESPERTADA (ya estaba despierta)" }
            else { "DESPERTADA (" + ($hecho -join "; ") + ")" }
        }
    }
    "estado_sesion" {
        # Para saber si la maquina esta de verdad manejable.
        $bloqueada = [bool](Get-Process LogonUI -EA SilentlyContinue)
        $salva = [bool](Get-CimInstance Win32_Process -EA SilentlyContinue | Where-Object { $_.Name -like "*.scr" })
        $fg = [Win32Api]::GetForegroundWindow()
        $vs = [System.Windows.Forms.SystemInformation]::VirtualScreen
        "PANTALLA=" + $vs.X + "," + $vs.Y + "," + $vs.Width + "," + $vs.Height + " " +
        "BLOQUEADA=" + $bloqueada + " SALVAPANTALLAS=" + $salva + " FOREGROUND=" + $(if ($fg -eq [IntPtr]::Zero) { "0" } else { "si" })
    }
    "raton"     {
        $p = $a.arg -split ","
        $px = [int]$p[0]; $py = [int]$p[1]
        # 28/09/2026: SE MIRA QUIEN CUBRE EL PUNTO, Y SE DICE.
        # Antes esto hacia clic a ciegas y contestaba "raton en x,y dobleclick"
        # pasara lo que pasara. Ese dia el punto de un icono del escritorio caia
        # DENTRO del Bloc de notas de Pau (trabajo sin guardar) y el parte decia
        # que todo bien. El aviso no bloquea el clic -a veces se quiere hacer
        # clic dentro de una ventana- pero deja de mentir sobre donde cae.
        $aviso = ""
        $enc = ""
        try { $enc = [Win32Api]::EncimaDe($px, $py) } catch { $enc = "" }
        if ($enc) {
            $c = $enc -split "`t", 3
            $clase = $c[0]; $pidEnc = 0; [void][int]::TryParse($c[1], [ref]$pidEnc)
            $tit = $c[2]
            $pnEnc = ""
            if ($pidEnc -gt 0) { $pnEnc = (Get-Process -Id $pidEnc -EA SilentlyContinue).ProcessName }
            # El propio escritorio: Progman/WorkerW (+ su SysListView32 dentro).
            # Ahi el clic SI llega a los iconos y no hay nada que avisar.
            if ($clase -notin @("Progman", "WorkerW")) {
                $aviso = " — OJO: encima de ese punto hay la ventana '" + $tit + "' (" + $pnEnc + ", clase " + $clase + "): el clic cae DENTRO de ella, no en el escritorio. Para abrir un icono del escritorio usa la accion 'abrir_icono'."
            }
        } else {
            $aviso = " — OJO: Windows no devuelve ninguna ventana en ese punto (fuera de las pantallas?)"
        }
        [Win32Api]::SetCursorPos($px, $py) | Out-Null
        Start-Sleep -Milliseconds 80
        switch ($p[2]) {
            "click"      { [Win32Api]::mouse_event(0x02,0,0,0,[UIntPtr]::Zero); [Win32Api]::mouse_event(0x04,0,0,0,[UIntPtr]::Zero) }
            "dobleclick" { 1..2 | ForEach-Object { [Win32Api]::mouse_event(0x02,0,0,0,[UIntPtr]::Zero); [Win32Api]::mouse_event(0x04,0,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 60 } }
            "derecho"    { [Win32Api]::mouse_event(0x08,0,0,0,[UIntPtr]::Zero); [Win32Api]::mouse_event(0x10,0,0,0,[UIntPtr]::Zero) }
        }
        "raton en $px,$py $($p[2])" + $aviso
    }
    "abrir_icono" {
        # ABRIR DE VERDAD UN ICONO DEL ESCRITORIO (28/09/2026).
        #
        # Medido ese dia, con el efecto comprobado POR FUERA (exito = aparece una
        # ventana nueva en `pc-ctl.sh ventanas`, nunca el codigo de salida):
        #   ui invoca <ListItem del escritorio>   0/15  (solo SELECCIONA)
        #   raton <x> <y> dobleclick               0/5
        #   SendInput ABSOLUTE|VIRTUALDESK         0/3
        #   winapp ui click --double               0/3
        #   Shell.Application + InvokeVerb()      15/15  (361-466 ms)
        #
        # La causa de que TODO lo de raton falle: los 257 iconos del escritorio
        # estaban tapados por tres ventanas maximizadas; 0 de 257 clicables. El
        # punto del icono "Mods" era el area de texto de un Bloc de notas.
        #
        # Shell.Application gana porque no toca raton, ni foco, ni teclado: es
        # inmune a que haya ventanas encima. Va por NOMBRE -el mismo que ya se ve
        # en `ui inspeccion`-, NameSpace(0) es el escritorio VIRTUAL (Desktop del
        # usuario + Desktop publico + Papelera + Este equipo) e InvokeVerb() sin
        # argumento ejecuta el verbo por defecto ("Abrir").
        $nombre = ([string]$a.arg).Trim()
        if ($nombre.Length -eq 0) { "ERROR: falta el nombre del icono que hay que abrir" }
        else {
            $sh = New-Object -ComObject Shell.Application
            $items = @($sh.NameSpace(0).Items())
            $cand = @($items | Where-Object { $_.Name -eq $nombre })
            if ($cand.Count -eq 0) { $cand = @($items | Where-Object { $_.Name -like "*$nombre*" }) }
            if ($cand.Count -eq 0) {
                "ERROR: NO ESTA. En el escritorio no hay ningun icono llamado '$nombre' (mirados $($items.Count))"
            } elseif ($cand.Count -gt 1) {
                $l = ($cand | ForEach-Object { $_.Name }) -join " | "
                "ERROR: AMBIGUO. '$nombre' encaja con $($cand.Count) iconos del escritorio: $l. Dame el nombre exacto."
            } else {
                $it = $cand[0]
                # SE COMPRUEBA EL EFECTO, no el codigo de salida: InvokeVerb() no
                # devuelve nada y no lanza excepcion aunque no abra nada. Lo unico
                # que vale es que aparezca una VENTANA NUEVA.
                #
                # Y vale un TITULO QUE ANTES NO ESTABA, no un handle nuevo.
                # Medido el 28/09/2026: al salir el aviso de UAC de "CPUID CPU-Z",
                # Windows recreo ventanas de Pau que ya estaban -"Configuracion",
                # que es UWP y va y viene sola- con otro handle, y la respuesta
                # fue "abrir: CPUID CPU-Z -> ventana 'Configuracion'". Una mentira
                # nueva donde se estaba tapando una vieja. Pasa lo mismo contando
                # cuantas ventanas hay con cada titulo: el marco UWP suma una.
                # Lo unico inmune a ese trasiego es exigir un titulo que ANTES NO
                # EXISTIA. Se paga con un falso negativo: si ya hay una ventana
                # con ese mismo titulo (abrir dos veces la misma carpeta) se dice
                # que no se abrio nada. Se prefiere quedarse corto que mentir, y
                # cuando pasa se dice cual era la ventana que ya estaba.
                $ignorados = @("WindowsTerminal", "conhost", "OpenConsole")
                function Titulos {
                    $h = @{}
                    foreach ($l in [Win32Api]::Listar()) {
                        $c = $l -split "`t", 3
                        $t = $c[2]
                        if ($t -eq "PopupHost") { continue }   # globos del Bloc de notas: van y vienen solos
                        $pn = (Get-Process -Id ([int]$c[1]) -EA SilentlyContinue).ProcessName
                        if ($ignorados -contains $pn) { continue }
                        $h[$t] = $true
                    }
                    return $h
                }
                $antes = Titulos
                # INVOCAR SIN PODER COLGARSE (28/09/2026, las dos veces en vivo).
                # InvokeVerb() es SINCRONO: si el icono pide permisos de
                # administrador, Windows saca el aviso de Control de cuentas de
                # usuario y la llamada se queda esperando a que alguien conteste.
                # Pasado con "CPUID CPU-Z": la tarea Jarvis-Action se quedo en
                # Running y dejo MUDO todo el control del PC -ventanas, foco,
                # estado, todo- hasta matarla a mano. Probado tambien con un
                # runspace ([PowerShell]::Create()): no sirve, su hilo NO es de
                # fondo y el proceso tampoco se muere; y Stop()/Dispose() se
                # quedan esperando a la misma llamada COM. Lo unico que aisla de
                # verdad es OTRO PROCESO: si se cuelga, se cuelga el solo.
                $orden = '$sh = New-Object -ComObject Shell.Application
foreach ($x in @($sh.NameSpace(0).Items())) { if ($x.Name -eq "NOMBRE") { $x.InvokeVerb(); break } }'
                $orden = $orden.Replace("NOMBRE", $it.Name.Replace('"', '""'))
                $b64 = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($orden))
                Start-Process powershell -WindowStyle Hidden -ArgumentList @("-NoProfile", "-NonInteractive", "-EncodedCommand", $b64)
                $nueva = ""
                $fin = (Get-Date).AddSeconds(8)
                while ((Get-Date) -lt $fin -and -not $nueva) {
                    Start-Sleep -Milliseconds 150
                    foreach ($t in (Titulos).Keys) {
                        if (-not $antes.ContainsKey($t)) { $nueva = $t; break }
                    }
                }
                if ($nueva) { "abrir: $($it.Name) -> ventana '$nueva'" }
                elseif (Get-Process consent -EA SilentlyContinue) {
                    "ERROR: '$($it.Name)' PIDE PERMISOS DE ADMINISTRADOR y hay un aviso de Control de cuentas de usuario esperando en la pantalla de Pau. Jarvis no puede contestarlo: tiene que darle Pau, o cancelarlo."
                } else {
                    $ya = @($antes.Keys | Where-Object { $_ -like "*$($it.Name)*" })
                    if ($ya.Count -gt 0) {
                        "ERROR: he invocado '$($it.Name)' y NO ha aparecido ninguna ventana nueva en 8 s. Ojo: ya habia una ventana abierta con ese nombre ('" + ($ya -join "', '") + "'), asi que puede que solo la haya reutilizado."
                    } else {
                        "ERROR: he invocado '$($it.Name)' pero NO ha aparecido ninguna ventana nueva en 8 s: no se ha abierto nada."
                    }
                }
            }
        }
    }
    "chrome_jarvis_delante" {
        # 14/09/2026. Trae al frente la ventana del CHROME DE JARVIS (perfil
        # C:\Jarvis\chrome-jarvis), NUNCA la del Chrome personal de Pau: las dos
        # se titulan "... - Google Chrome", asi que se busca por el PID de los
        # procesos cuya linea de ordenes lleva la carpeta de ese perfil.
        $pids = @(Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" -EA SilentlyContinue |
                  Where-Object { $_.CommandLine -like '*C:\Jarvis\chrome-jarvis*' } | ForEach-Object { [int]$_.ProcessId })
        if ($pids.Count -eq 0) { "ERROR: el Chrome de Jarvis no esta abierto" }
        else {
            $h = [IntPtr]::Zero; $titulo = ""
            foreach ($linea in [Win32Api]::Listar()) {
                $c = $linea -split "`t", 3
                if ($pids -contains [int]$c[1] -and $c[2] -like '*Chrome*') { $h = [IntPtr][int64]$c[0]; $titulo = $c[2]; break }
            }
            if ($h -eq [IntPtr]::Zero) { "ERROR: el Chrome de Jarvis no tiene ventana visible" }
            else {
                [Win32Api]::ShowWindow($h, 3) | Out-Null     # SW_MAXIMIZE (sale de minimizado)
                Pulsar 0x12
                $ok = [Win32Api]::Traer($h)
                if (-not $ok) { Start-Sleep -Milliseconds 200; $ok = [Win32Api]::Traer($h) }
                if ($ok) { "delante: $titulo" } else { "ERROR: no he podido traer al frente el Chrome de Jarvis ($titulo)" }
            }
        }
    }
    "inactividad" {
        # 14/09/2026. `pc-ctl.sh idle` preguntaba GetLastInputInfo por SSH, que
        # corre en la sesion 0: devolvia ~6 dias de "inactividad" con Pau delante.
        # Aqui se pregunta DESDE la sesion de Pau, que es la unica que ve su
        # teclado y raton. Y ademas si hay algo a pantalla completa (video/juego).
        if (-not ("JarvisIdle" -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class JarvisIdle {
  [StructLayout(LayoutKind.Sequential)] public struct LII { public uint cbSize; public uint dwTime; }
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII p);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("shell32.dll")] public static extern int SHQueryUserNotificationState(out int s);
  public static uint Segundos() { LII l = new LII(); l.cbSize = (uint)Marshal.SizeOf(l); GetLastInputInfo(ref l); return ((uint)Environment.TickCount - l.dwTime) / 1000; }
}
"@
        }
        $q = 0; [JarvisIdle]::SHQueryUserNotificationState([ref]$q) | Out-Null
        # QUNS: 2 = BUSY (app/video a pantalla completa), 3 = juego D3D a pantalla completa,
        # 4 = modo presentacion, 5 = normal (acepta notificaciones), 6 = horas de silencio
        $full = ($q -eq 2 -or $q -eq 3 -or $q -eq 4)
        $fg = [JarvisIdle]::GetForegroundWindow(); $r = New-Object JarvisIdle+RECT
        $fgp = ""
        if ($fg -ne [IntPtr]::Zero) {
            [JarvisIdle]::GetWindowRect($fg, [ref]$r) | Out-Null
            [uint32]$pid0 = 0; [Win32Api]::GetWindowThreadProcessId($fg, [ref]$pid0) | Out-Null
            $fgp = (Get-Process -Id $pid0 -EA SilentlyContinue).ProcessName
            foreach ($m in [System.Windows.Forms.Screen]::AllScreens) {
                $b = $m.Bounds
                # EXACTO: una ventana maximizada se sale 8 px por cada lado; pantalla completa no.
                if ($r.L -eq $b.Left -and $r.T -eq $b.Top -and $r.R -eq $b.Right -and $r.B -eq $b.Bottom -and $fgp -notin @('explorer','ShellExperienceHost','SearchHost','StartMenuExperienceHost')) { $full = $true }
            }
        }
        "IDLE=" + [JarvisIdle]::Segundos() + " QUNS=" + $q + " PANTALLA_COMPLETA=" + $full + " DELANTE=" + $fgp
    }
    "ventanas"  {
        # La MISMA lista que usa `foco`: si algo sale aqui, se puede enfocar.
        $lista = foreach ($linea in [Win32Api]::Listar()) {
            $c = $linea -split "`t", 3
            $pn = (Get-Process -Id ([int]$c[1]) -EA SilentlyContinue).ProcessName
            [PSCustomObject]@{ ProcessName = $(if ($pn) { $pn } else { "?" })
                               Id = [int]$c[1]
                               MainWindowTitle = $c[2] }
        }
        $lista | ConvertTo-Json -Compress
    }
    default     { "accion desconocida: $($a.accion)" }
}
# el switch no se puede canalizar directamente: se recoge y se escribe aparte
Set-Content -Path "C:\Jarvis\action-out.txt" -Value ($salida | Out-String).Trim() -Encoding UTF8
Add-Content $log -Value "  -> $(($salida | Out-String).Trim() -replace "`r`n", ' ' | ForEach-Object { $_.Substring(0, [Math]::Min(200, $_.Length)) })"
