# UI Automation para el PORTATIL, sin instalar nada. 25/09/2026.
#
# POR QUE NO winapp.exe (el que usa el PC de casa)
#   `winget install Microsoft.WinAppCli` falla en el portatil con
#   0x80073cff "you need either a Windows developer license or a
#   sideloading-enabled system": es un MSIX y el equipo no admite sideload.
#   Habilitarlo pide privilegios de administrador y tocar HKLM, asi que el
#   camino es este: UIAutomationClient, que YA viene en el Windows 11 del
#   portatil (.NET Framework), llamado desde el PowerShell 5.1 de siempre.
#
# LA SALIDA ES LA MISMA QUE LA DE winapp ui inspect --json, a proposito:
#   {"windows":[{"title":..,"process":..,"elements":[
#       {"selector","type","name","automationId","isEnabled","isOffscreen","isInvokable"}]}]}
#   Asi bin/reflejo.py lee el PC y el portatil con el MISMO codigo.
#
# EL SELECTOR ES "#n", corto A PROPOSITO. El reflejo ofrece cada control al
#   modelo como "[selector] nombre (tipo)" y el presupuesto de la cabeza del
#   checkpoint es finito (head_max_len 768): un selector que repitiera el nombre
#   duplicaria la etiqueta y las opciones se volverian indistinguibles.
#   `n` es el orden en el recorrido en profundidad de ESA ventana con ESA
#   profundidad. Para no clicar a ciegas si el arbol cambio entre la lectura y
#   la accion, `inspect` deja el recorrido en C:\Jarvis\uia-cache.json y
#   `invoke`/`set-value` comprueban que el elemento n sigue llamandose igual;
#   si no, lo buscan por nombre+tipo y si tampoco esta, fallan en vez de pulsar
#   otra cosa.
#
# VELOCIDAD: cada propiedad de UIA es una llamada entre procesos. Sin cache, un
#   arbol de 200 controles son ~1400 saltos. Con CacheRequest en TreeScope
#   Subtree se traen TODAS de una vez y el recorrido posterior no sale del
#   proceso de PowerShell.
#
# Variables que espera (las pone quien lo invoca):
#   $accion   inspect | windows | invoke | set-value | focus
#   $app      nombre del proceso (sin .exe) cuya ventana se mira
#   $titulo   (opcional) filtra la ventana por titulo
#   $selector "#n" o el nombre exacto del control
#   $valor    texto para set-value
#   $prof     profundidad del recorrido (por defecto 4)

$ErrorActionPreference = "Stop"
# Sin esto PowerShell 5.1 escribe en la pagina de codigos OEM de la consola y
# los nombres con acentos llegan aqui como bytes invalidos: el JSON se lee bien
# a simple vista y json.load revienta con UnicodeDecodeError (medido con el Bloc
# de notas del portatil, titulo "publicación").
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$AE  = [System.Windows.Automation.AutomationElement]
$TS  = [System.Windows.Automation.TreeScope]
$CND = [System.Windows.Automation.Condition]::TrueCondition
$CACHE = "C:\Jarvis\uia-cache.json"

if (-not $accion)   { $accion = "inspect" }
if (-not $prof)     { $prof = 4 }
if (-not $titulo)   { $titulo = "" }
if (-not $selector) { $selector = "" }
if (-not $valor)    { $valor = "" }

function Nuevo-Cache([bool]$conPatrones) {
    $cr = New-Object System.Windows.Automation.CacheRequest
    foreach ($p in @($AE::NameProperty, $AE::ControlTypeProperty, $AE::IsEnabledProperty,
                     $AE::IsOffscreenProperty, $AE::AutomationIdProperty,
                     $AE::IsKeyboardFocusableProperty)) { $cr.Add($p) | Out-Null }
    $cr.Add([System.Windows.Automation.InvokePattern]::Pattern)    | Out-Null
    $cr.Add([System.Windows.Automation.ValuePattern]::Pattern)     | Out-Null
    $cr.Add([System.Windows.Automation.SelectionItemPattern]::Pattern) | Out-Null
    $cr.Add([System.Windows.Automation.TogglePattern]::Pattern)    | Out-Null
    $cr.TreeScope = $TS::Element -bor $TS::Subtree
    # None = solo datos, no se puede accionar; es varias veces mas rapido.
    # Full = se puede accionar; solo se pide cuando hace falta pulsar.
    $cr.AutomationElementMode = if ($conPatrones) {
        [System.Windows.Automation.AutomationElementMode]::Full
    } else {
        [System.Windows.Automation.AutomationElementMode]::None
    }
    return $cr
}

function Ventanas-De($app) {
    $root = $AE::RootElement
    $hijas = $root.FindAll($TS::Children, $CND)
    $res = @()
    foreach ($w in $hijas) {
        try {
            $p = Get-Process -Id $w.Current.ProcessId -ErrorAction SilentlyContinue
            if (-not $p) { continue }
            if ($app -and $p.ProcessName -notlike "*$app*") { continue }
            $t = $w.Current.Name
            $res += [pscustomobject]@{ el = $w; title = $t; process = $p.ProcessName }
        } catch { }
    }
    return $res
}

# Recorrido en profundidad sobre el arbol YA cacheado: no sale del proceso.
function Recorre($el, $nivel, $max, $lista) {
    if ($nivel -gt $max) { return }
    $hijos = $null
    try { $hijos = $el.CachedChildren } catch { return }
    if (-not $hijos) { return }
    foreach ($h in $hijos) {
        $nombre = ""; $tipo = ""; $aid = ""; $act = $false; $ena = $true; $off = $false
        try { $nombre = [string]$h.Cached.Name } catch { }
        try { $tipo = $h.Cached.ControlType.ProgrammaticName -replace '^ControlType\.', '' } catch { }
        try { $aid = [string]$h.Cached.AutomationId } catch { }
        try { $ena = [bool]$h.Cached.IsEnabled } catch { }
        try { $off = [bool]$h.Cached.IsOffscreen } catch { }
        try {
            $null = $h.GetCachedPattern([System.Windows.Automation.InvokePattern]::Pattern)
            $act = $true
        } catch {
            try {
                $null = $h.GetCachedPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
                $act = $true
            } catch {
                try {
                    $null = $h.GetCachedPattern([System.Windows.Automation.TogglePattern]::Pattern)
                    $act = $true
                } catch { }
            }
        }
        $n = $lista.Count
        [void]$lista.Add([pscustomobject]@{
            selector     = "#$n"
            type         = $tipo
            name         = $nombre
            automationId = $aid
            isEnabled    = $ena
            isOffscreen  = $off
            isInvokable  = $act
        })
        Recorre $h ($nivel + 1) $max $lista
    }
}

function Lee-Ventana($w, $max, [bool]$conPatrones) {
    $cr = Nuevo-Cache $conPatrones
    $cr.Push()
    try {
        # Una sola llamada entre procesos trae todo el subarbol con sus propiedades.
        $cacheado = $w.el.FindFirst($TS::Element, $CND)
    } finally { $cr.Pop() }
    if (-not $cacheado) { return @() }
    $lista = New-Object System.Collections.ArrayList
    Recorre $cacheado 1 $max $lista
    return $lista
}

switch ($accion) {

  "windows" {
    $res = @()
    foreach ($w in (Ventanas-De "")) {
        if (-not $w.title) { continue }
        $res += [pscustomobject]@{ title = $w.title; process = $w.process }
    }
    @{ windows = $res } | ConvertTo-Json -Compress -Depth 6
  }

  "inspect" {
    $vs = Ventanas-De $app
    if ($titulo) {
        $f = @($vs | Where-Object { $_.title -like "*$titulo*" })
        if ($f.Count -gt 0) { $vs = $f }
    }
    $salida = @()
    foreach ($w in $vs) {
        $els = Lee-Ventana $w $prof $false
        $salida += [pscustomobject]@{
            title    = $w.title
            process  = $w.process
            elements = @($els)
        }
    }
    # La cache sirve para que invoke/set-value verifiquen que el arbol no cambio.
    $mejor = $salida | Sort-Object { $_.elements.Count } -Descending | Select-Object -First 1
    if ($mejor) {
        New-Item -ItemType Directory -Force -Path (Split-Path $CACHE) | Out-Null
        @{ app = $app; titulo = $mejor.title; prof = $prof
           elements = @($mejor.elements | ForEach-Object { @{ n = $_.selector; name = $_.name; type = $_.type } }) } |
          ConvertTo-Json -Compress -Depth 6 | Set-Content -Path $CACHE -Encoding UTF8
    }
    @{ windows = @($salida) } | ConvertTo-Json -Compress -Depth 8
  }

  { $_ -in @("invoke", "click", "set-value", "focus") } {
    $vs = Ventanas-De $app
    if ($titulo) {
        $f = @($vs | Where-Object { $_.title -like "*$titulo*" })
        if ($f.Count -gt 0) { $vs = $f }
    }
    if ($vs.Count -eq 0) { throw "no hay ninguna ventana de '$app'" }

    # EL NOMBRE ES EL SELECTOR DE VERDAD, no la posicion.
    # Primera version: para accionar se volvia a recorrer el arbol hasta $prof y
    # se cogia el elemento n-esimo. Fallaba siempre desde el reflejo, que llama
    # `ui invoca <app> <selector>` SIN profundidad: con la de por defecto (4) los
    # digitos de la Calculadora -- que cuelgan del nivel 6 -- no estaban, y la
    # respuesta era "el control #39 ya no esta en la ventana" despues de haberlo
    # leido perfectamente un segundo antes. Ahora el "#n" solo sirve para mirar
    # en la cache que dejo `inspect` COMO SE LLAMA ese control, y la busqueda
    # real es una consulta UIA por nombre sobre todo el subarbol: no depende de
    # la profundidad, no recorre nada y cuesta una sola llamada.
    $nombre = $selector
    $tipo = ""
    if ($selector -match '^#\d+$') {
        if (-not (Test-Path $CACHE)) { throw "no hay lectura previa: haz `ui inspeccion` antes de accionar con '#n'" }
        $c = Get-Content $CACHE -Raw -Encoding UTF8 | ConvertFrom-Json
        $esperado = $c.elements | Where-Object { $_.n -eq $selector } | Select-Object -First 1
        if (-not $esperado) { throw "el selector $selector no estaba en la ultima lectura" }
        $nombre = [string]$esperado.name
        $tipo = [string]$esperado.type
    }
    if (-not $nombre) { throw "el selector $selector corresponde a un control sin nombre" }

    $cond = New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $nombre)
    $vivo = $null
    foreach ($w in $vs) {
        $vivo = $w.el.FindFirst($TS::Descendants, $cond)
        if ($vivo) { break }
    }
    # Windows abre ventanas satelite vacias (PopupHost, TextInputHost): si
    # ninguna las tiene, el control simplemente ya no esta y hay que decirlo en
    # vez de pulsar otra cosa.
    if (-not $vivo) { throw "el control '$nombre' ya no esta en ninguna ventana de '$app' (el arbol ha cambiado)" }
    if ($tipo) {
        $t = ""
        try { $t = $vivo.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '' } catch { }
        if ($t -and $t -ne $tipo) { throw "'$nombre' ya no es un $tipo sino un $t" }
    }

    switch ($accion) {
      "focus"     { $vivo.SetFocus(); "foco en '$nombre'" }
      "set-value" {
          $vp = $vivo.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
          $vp.SetValue($valor)
          "escrito en '$nombre'"
      }
      default {
          $hecho = $false
          try {
              $ip = $vivo.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
              $ip.Invoke(); $hecho = $true
          } catch { }
          if (-not $hecho) {
              try {
                  $sp = $vivo.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
                  $sp.Select(); $hecho = $true
              } catch { }
          }
          if (-not $hecho) {
              try {
                  $tp = $vivo.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
                  $tp.Toggle(); $hecho = $true
              } catch { }
          }
          if (-not $hecho) { throw "'$nombre' no se puede pulsar (sin Invoke/Select/Toggle)" }
          "pulsado '$nombre'"
      }
    }
  }

  default { throw "accion UIA desconocida: $accion" }
}
