# Ejecuta Microsoft WinApp CLI dentro de la sesion interactiva de Pau.
# SSH entra en la sesion 0 y desde alli UI Automation no ve el escritorio real;
# por eso pc-ctl.sh deja una peticion JSON y dispara esta tarea programada.
$ErrorActionPreference = "Stop"
$requestPath = "C:\Jarvis\uia-request.json"
$outputPath = "C:\Jarvis\uia-out.json"
$logPath = "C:\Jarvis\uia.log"

function Finish-Request([bool]$ok, [int]$exitCode, [string]$text, [string]$requestId) {
    $response = [ordered]@{
        id = $requestId
        ok = $ok
        exitCode = $exitCode
        output = $text.Trim()
    }
    $response | ConvertTo-Json -Compress -Depth 8 |
        Set-Content -Path $outputPath -Encoding UTF8
}

try {
    if (-not (Test-Path $requestPath)) { throw "No existe $requestPath" }
    $request = Get-Content $requestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $requestId = [string]$request.id
    $allowed = @(
        "windows", "status", "inspect", "search", "get-property", "get-value",
        "invoke", "click", "set-value", "focus", "scroll-into-view", "scroll",
        "wait-for", "send-keys"
    )
    $operation = [string]$request.operation
    if ($allowed -notcontains $operation) { throw "Operacion UIA no permitida: $operation" }

    $winapp = (Get-Command winapp.exe -ErrorAction SilentlyContinue).Source
    if (-not $winapp) {
        $candidate = "$env:LOCALAPPDATA\Microsoft\WindowsApps\winapp.exe"
        if (Test-Path $candidate) { $winapp = $candidate }
    }
    if (-not $winapp) { throw "Microsoft WinApp CLI no esta instalado para $env:USERNAME" }

    $env:WINAPP_CLI_TELEMETRY_OPTOUT = "1"
    $arguments = @("ui")
    if ($operation -eq "windows") {
        $arguments += "list-windows"
    } else {
        $arguments += $operation
    }

    $selectorOptional = @("inspect", "search", "get-property", "get-value", "wait-for")
    $selectorRequired = @("invoke", "click", "set-value", "focus", "scroll-into-view", "scroll")
    if ($selectorRequired -contains $operation -and -not [string]$request.selector) {
        throw "Falta selector para $operation"
    }
    if (($selectorOptional + $selectorRequired) -contains $operation -and [string]$request.selector) {
        $arguments += [string]$request.selector
    }
    if ($operation -eq "set-value") {
        $arguments += [string]$request.value
    }
    if ($operation -eq "send-keys") {
        if (-not [string]$request.value) { throw "Faltan teclas para send-keys" }
        $arguments += [string]$request.value
    }

    if ([string]$request.app -and $operation -ne "windows") {
        $arguments += @("--app", [string]$request.app)
    }
    if ($operation -eq "inspect") {
        $depth = if ($null -eq $request.depth) { 4 } else { [Math]::Max(1, [Math]::Min(12, [int]$request.depth)) }
        $arguments += @("--depth", [string]$depth, "--interactive", "--hide-disabled", "--hide-offscreen")
    }
    if ($operation -eq "search") {
        $max = if ($null -eq $request.max) { 10 } else { [Math]::Max(1, [Math]::Min(50, [int]$request.max)) }
        $arguments += @("--max", [string]$max)
    }
    if ($operation -eq "get-property" -and [string]$request.property) {
        $arguments += @("--property", [string]$request.property)
    }
    if ($operation -eq "wait-for") {
        $timeout = if ($null -eq $request.timeout) { 5000 } else { [Math]::Max(100, [Math]::Min(30000, [int]$request.timeout)) }
        $arguments += @("--timeout", [string]$timeout)
        if ([bool]$request.gone) { $arguments += "--gone" }
        if ([string]$request.value) { $arguments += @("--value", [string]$request.value) }
        if ([string]$request.property) { $arguments += @("--property", [string]$request.property) }
    }
    if ($operation -eq "send-keys" -and [string]$request.transport) {
        $arguments += @("--via", [string]$request.transport)
    }
    # WinApp 0.6.1 rechaza --quiet junto con --json. JSON ya es la salida
    # estructurada y compacta que necesita Jarvis.
    $arguments += "--json"

    $started = Get-Date
    $raw = (& $winapp @arguments 2>&1 | Out-String).Trim()
    $exitCode = $LASTEXITCODE
    $elapsed = [Math]::Round(((Get-Date) - $started).TotalMilliseconds)
    Add-Content $logPath -Value "$(Get-Date -Format s) id=$requestId op=$operation exit=$exitCode ms=$elapsed"
    Finish-Request ($exitCode -eq 0) $exitCode $raw $requestId
} catch {
    $message = "ERROR: $($_.Exception.Message)"
    Add-Content $logPath -Value "$(Get-Date -Format s) id=$requestId $message"
    Finish-Request $false 1 $message $requestId
}
