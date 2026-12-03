<#
SubirPlanillas.ps1 - Sube solas a la app MANTENIMIENTO las planillas de produccion cada vez que cambian.

No es un programa: es un script de texto que trae Windows (PowerShell). No necesita permisos de administrador.

  * Clic derecho -> "Ejecutar con PowerShell":
      - la primera vez pide la contrasena de la app, busca las planillas y deja todo funcionando;
      - las veces siguientes muestra un menu (subir ahora, cambiar contrasena, ver registro, desinstalar).
  * Despues corre solo y escondido cada vez que se inicia sesion en Windows.

Sube el Excel TAL CUAL, con el usuario de la persona, a una carpeta privada de la app. La app lo procesa
(la Planificacion se publica para Ventas; en Productividad "el Excel manda").
Nunca usa la clave secreta. La contrasena queda cifrada con la cuenta de Windows de esta PC (DPAPI).

Opciones (para pruebas o soporte):
  -Vigilar              revisa cada minuto y medio, sin ventana (lo que arranca con Windows)
  -UnaVez [-Forzar]     revisa una sola vez y termina
  -CambiarContrasena    pide la contrasena de nuevo
  -Desinstalar          deja de arrancar con Windows y detiene el que esta corriendo
  -Carpeta <ruta>       donde guardar config, estado y registro (por defecto %LOCALAPPDATA%\SubirPlanillas)
#>
[CmdletBinding()]
param(
    [switch]$Vigilar,
    [switch]$UnaVez,
    [switch]$Forzar,
    [switch]$CambiarContrasena,
    [switch]$Desinstalar,
    [string]$Carpeta
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

if (-not $Carpeta) { $Carpeta = Join-Path $env:LOCALAPPDATA 'SubirPlanillas' }
$RutaConfig = Join-Path $Carpeta 'config.json'
$RutaEstado = Join-Path $Carpeta 'estado.json'
$RutaLog = Join-Path $Carpeta 'subir_planillas.log'
$RutaScript = Join-Path $Carpeta 'SubirPlanillas.ps1'
$Bucket = 'planillas-entrantes'
$NombreArranque = 'SubirPlanillas'
$ClaveRun = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

$Planillas = [ordered]@{
    planificacion = @{ Nombre = 'Planificacion de la Produccion'; Patron = @('Planilla de Planificaci*n de la Producci*n.xlsx', 'PROGRAMACION EXTRUSI*N VITOPEL PY*.xlsx'); Carpeta = $null }
    productividad = @{ Nombre = 'Productividad'; Patron = 'Productividad.xlsx'; Carpeta = 'PRODUCCION Y PLANIFICACION' }
}

# ------------------------------------------------------------------
# Registro, configuracion y estado
# ------------------------------------------------------------------
function Escribir-Log([string]$Texto) {
    if (-not (Test-Path $Carpeta)) { New-Item -ItemType Directory -Path $Carpeta -Force | Out-Null }
    if ((Test-Path $RutaLog) -and (Get-Item $RutaLog).Length -gt 1MB) { Move-Item $RutaLog "$RutaLog.anterior" -Force }
    $linea = '{0} {1}' -f (Get-Date -Format 'dd/MM/yyyy HH:mm:ss'), $Texto
    Add-Content -Path $RutaLog -Value $linea -Encoding UTF8
    if (-not $Vigilar) { Write-Host $linea }
}

function Leer-Json([string]$Ruta) {
    if (-not (Test-Path $Ruta)) { return $null }
    try { return (Get-Content -Path $Ruta -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}

function Guardar-Json($Objeto, [string]$Ruta) {
    if (-not (Test-Path $Carpeta)) { New-Item -ItemType Directory -Path $Carpeta -Force | Out-Null }
    $Objeto | ConvertTo-Json -Depth 6 | Set-Content -Path $Ruta -Encoding UTF8
}

function Valor($Objeto, [string]$Nombre, $PorDefecto) {
    if ($null -ne $Objeto -and $Objeto.PSObject.Properties.Name -contains $Nombre -and $null -ne $Objeto.$Nombre -and "$($Objeto.$Nombre)" -ne '') {
        return $Objeto.$Nombre
    }
    return $PorDefecto
}

function Leer-Config {
    $c = Leer-Json $RutaConfig
    $rutas = Valor $c 'rutas' $null
    return [ordered]@{
        email              = Valor $c 'email' 'lcaballero@vitopelparaguay.com'
        supabase_url       = (Valor $c 'supabase_url' 'https://jbblzefhxdjgbcauljoa.supabase.co').TrimEnd('/')
        clave_publica      = Valor $c 'clave_publica' 'sb_publishable_Ab8w32wtmzvVCiyO-lvOsg_8X4vmnds'
        intervalo_segundos = [int](Valor $c 'intervalo_segundos' 90)
        contrasena_cifrada = Valor $c 'contrasena_cifrada' ''
        rutas              = [ordered]@{
            planificacion = Valor $rutas 'planificacion' ''
            productividad = Valor $rutas 'productividad' ''
        }
    }
}

function Leer-Estado {
    $e = Leer-Json $RutaEstado
    $salida = [ordered]@{}
    foreach ($p in $Planillas.Keys) {
        $x = Valor $e $p $null
        $salida[$p] = [ordered]@{ firma = Valor $x 'firma' ''; hash = Valor $x 'hash' ''; ultima_carga = Valor $x 'ultima_carga' ''; ultimo_error = Valor $x 'ultimo_error' '' }
    }
    return $salida
}

# ------------------------------------------------------------------
# Contrasena (cifrada con la cuenta de Windows: solo sirve en esta PC y para este usuario)
# ------------------------------------------------------------------
function Contrasena-Plana($Config) {
    if (-not $Config.contrasena_cifrada) { return $null }
    try {
        $segura = ConvertTo-SecureString $Config.contrasena_cifrada
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura)
        try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    } catch { return $null }
}

function Pedir-Contrasena($Config) {
    Write-Host ''
    Write-Host ("Contrasena de la app MANTENIMIENTO para {0}" -f $Config.email) -ForegroundColor Cyan
    $segura = Read-Host -Prompt 'Contrasena' -AsSecureString
    if ($segura.Length -eq 0) { return $false }
    $Config.contrasena_cifrada = ConvertFrom-SecureString $segura
    return $true
}

# ------------------------------------------------------------------
# Supabase (usuario de la persona + clave publica)
# ------------------------------------------------------------------
$script:Token = $null
$script:Vence = [datetime]::MinValue

function Iniciar-Sesion($Config) {
    $contrasena = Contrasena-Plana $Config
    if (-not $contrasena) { throw 'CREDENCIALES: falta la contrasena.' }
    $cuerpo = @{ email = $Config.email; password = $contrasena } | ConvertTo-Json
    try {
        $r = Invoke-RestMethod -Method Post -Uri ($Config.supabase_url + '/auth/v1/token?grant_type=password') `
            -Headers @{ apikey = $Config.clave_publica } -ContentType 'application/json' -Body $cuerpo -TimeoutSec 60
    } catch {
        $codigo = $null
        if ($_.Exception.Response) { $codigo = [int]$_.Exception.Response.StatusCode }
        if ($codigo -eq 400 -or $codigo -eq 401) { throw 'CREDENCIALES: el email o la contrasena no son correctos.' }
        throw ('CONEXION: ' + $_.Exception.Message)
    }
    $script:Token = $r.access_token
    $script:Vence = (Get-Date).AddSeconds([int]$r.expires_in - 120)
}

function Sin-Acentos([string]$Texto) {
    $d = $Texto.Normalize([Text.NormalizationForm]::FormD)
    $sb = New-Object Text.StringBuilder
    foreach ($ch in $d.ToCharArray()) {
        if ([Globalization.CharUnicodeInfo]::GetUnicodeCategory($ch) -ne [Globalization.UnicodeCategory]::NonSpacingMark) { [void]$sb.Append($ch) }
    }
    return ($sb.ToString() -replace '[^A-Za-z0-9._-]+', '_').Trim('_')
}

function Subir-Archivo($Config, [string]$Planilla, [string]$Copia, [string]$NombreOriginal) {
    if (-not $script:Token -or (Get-Date) -ge $script:Vence) { Iniciar-Sesion $Config }
    $nombre = '{0}/{1}__{2}' -f $Planilla, (Get-Date -Format 'yyyyMMddTHHmmss'), (Sin-Acentos $NombreOriginal)
    $uri = '{0}/storage/v1/object/{1}/{2}' -f $Config.supabase_url, $Bucket, $nombre
    $cabeceras = @{ apikey = $Config.clave_publica; Authorization = ('Bearer ' + $script:Token); 'x-upsert' = 'false' }
    # Se manda el contenido en memoria: con -InFile, PowerShell 5.1 abre el archivo para escribir
    # y falla con "Acceso denegado" si la planilla es de solo lectura (compartida sin permiso de edicion).
    $contenido = [IO.File]::ReadAllBytes($Copia)
    try {
        Invoke-RestMethod -Method Post -Uri $uri -Headers $cabeceras -Body $contenido -TimeoutSec 120 `
            -ContentType 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' | Out-Null
    } catch {
        $codigo = $null
        if ($_.Exception.Response) { $codigo = [int]$_.Exception.Response.StatusCode }
        if ($codigo -eq 401) { $script:Token = $null; throw 'CONEXION: la sesion vencio, se reintenta.' }
        if ($codigo -eq 403) { throw 'PERMISO: tu usuario no tiene permiso para subir esta planilla (rol en la app).' }
        if ($codigo -ge 400 -and $codigo -lt 500) { throw ('RECHAZO: la app no acepto el archivo (' + $codigo + ').') }
        throw ('CONEXION: ' + $_.Exception.Message)
    }
    return $nombre
}

# ------------------------------------------------------------------
# Encontrar las planillas sincronizadas por OneDrive
# ------------------------------------------------------------------
function Buscar-Planilla([string]$Planilla, [switch]$Amplia) {
    $datos = $Planillas[$Planilla]
    # Carpetas de OneDrive: las que conoce Windows y las que estan en la carpeta del usuario
    $raices = @()
    foreach ($r in @($env:OneDriveCommercial, $env:OneDrive)) { if ($r -and (Test-Path $r)) { $raices += $r } }
    $raices += Get-ChildItem -Path $env:USERPROFILE -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like '*OneDrive*' -or $_.Name -like '*Vitopel*' -or $_.Name -like '*SharePoint*' } |
        ForEach-Object { $_.FullName }
    if ($Amplia) {
        # busqueda amplia (solo al instalar o a pedido): toda la carpeta del usuario menos AppData
        $raices += Get-ChildItem -Path $env:USERPROFILE -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ne 'AppData' -and $_.Name -notlike '.*' } | ForEach-Object { $_.FullName }
    }
    $encontrados = @()
    foreach ($raiz in ($raices | Select-Object -Unique)) {
        foreach ($patron in @($datos.Patron)) {
            $encontrados += Get-ChildItem -Path $raiz -Filter $patron -File -Recurse -Depth 9 -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -notlike '~$*' -and $_.Length -gt 2KB -and (-not $datos.Carpeta -or $_.DirectoryName -like ('*' + $datos.Carpeta + '*')) }
        }
    }
    if ($encontrados.Count -eq 0) { return $null }
    return ($encontrados | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
}

function Elegir-Archivo([string]$Titulo) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $dialogo = New-Object System.Windows.Forms.OpenFileDialog
        $dialogo.Title = $Titulo
        $dialogo.Filter = 'Planillas de Excel (*.xlsx;*.xlsm)|*.xlsx;*.xlsm'
        $dialogo.InitialDirectory = $env:USERPROFILE
        if ($dialogo.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialogo.FileName }
    } catch { }
    return $null
}

function Ruta-Planilla($Config, [string]$Planilla, [switch]$Interactivo) {
    $ruta = $Config.rutas[$Planilla]
    if ($ruta -and (Test-Path -LiteralPath $ruta)) { return $ruta }
    $ruta = Buscar-Planilla $Planilla -Amplia:$Interactivo
    if (-not $ruta -and $Interactivo) {
        Write-Host ('  No encuentro {0} en las carpetas de OneDrive. Elegila vos en la ventana que se abre...' -f $Planillas[$Planilla].Nombre) -ForegroundColor Yellow
        $ruta = Elegir-Archivo ('Elegi la planilla: ' + $Planillas[$Planilla].Nombre)
    }
    if ($ruta) {
        $Config.rutas[$Planilla] = $ruta
        Guardar-Json $Config $RutaConfig
        Escribir-Log ('Encontre {0} en {1}' -f $Planillas[$Planilla].Nombre, $ruta)
    }
    return $ruta
}

# ------------------------------------------------------------------
# Una vuelta
# ------------------------------------------------------------------
function Revisar-Planilla($Config, $Estado, [string]$Planilla, [bool]$Forzado) {
    $nombre = $Planillas[$Planilla].Nombre
    $ruta = Ruta-Planilla $Config $Planilla
    if (-not $ruta) {
        $Estado[$Planilla].ultimo_error = 'No se encuentra el archivo'
        Escribir-Log ('No encuentro la planilla {0}. Esta sincronizada la carpeta con OneDrive?' -f $nombre)
        return 'sin_archivo'
    }
    $info = Get-Item -LiteralPath $ruta
    $firma = '{0}|{1}' -f $info.LastWriteTimeUtc.Ticks, $info.Length
    if (-not $Forzado -and $Estado[$Planilla].firma -eq $firma) { return 'igual' }

    $copia = Join-Path ([IO.Path]::GetTempPath()) ('subir_planillas_{0}.xlsx' -f [guid]::NewGuid().ToString('N'))
    try {
        $copiado = $false
        for ($i = 1; $i -le 3 -and -not $copiado; $i++) {
            try { Copy-Item -LiteralPath $ruta -Destination $copia -Force; $copiado = $true } catch { Start-Sleep -Seconds 3 }
        }
        if (-not $copiado) { throw ('ARCHIVO: no se pudo leer ' + $ruta + ' (esta abierto o sincronizandose).') }
        [IO.File]::SetAttributes($copia, [IO.FileAttributes]::Normal)
        $inicio = New-Object byte[] 2
        $lector = [IO.File]::OpenRead($copia)
        try { [void]$lector.Read($inicio, 0, 2) } finally { $lector.Close() }
        if ([Text.Encoding]::ASCII.GetString($inicio) -ne 'PK') {
            throw ('ARCHIVO: ' + $ruta + ' no es la planilla, es un acceso directo. Sincroniza la carpeta donde esta la planilla y usa la opcion 4.')
        }
        $hash = (Get-FileHash -LiteralPath $copia -Algorithm SHA256).Hash.ToLower()
        if (-not $Forzado -and $Estado[$Planilla].hash -eq $hash) {
            $Estado[$Planilla].firma = $firma
            return 'igual'
        }
        $subido = Subir-Archivo $Config $Planilla $copia $info.Name
        $Estado[$Planilla].firma = $firma
        $Estado[$Planilla].hash = $hash
        $Estado[$Planilla].ultima_carga = (Get-Date -Format 's')
        $Estado[$Planilla].ultimo_error = ''
        Escribir-Log ('{0}: subida ({1}). La app la procesa en unos minutos.' -f $nombre, $subido)
        return 'subida'
    } finally {
        Remove-Item -LiteralPath $copia -Force -ErrorAction SilentlyContinue
    }
}

function Revisar-Todo($Config, [bool]$Forzado) {
    $estado = Leer-Estado
    $resultados = [ordered]@{}
    foreach ($p in $Planillas.Keys) {
        try {
            $resultados[$p] = Revisar-Planilla $Config $estado $p $Forzado
        } catch {
            $mensaje = "$($_.Exception.Message)"
            if ($mensaje -like 'CREDENCIALES*') { Guardar-Json $estado $RutaEstado; throw }
            $estado[$p].ultimo_error = $mensaje
            Escribir-Log ('{0}: {1}' -f $Planillas[$p].Nombre, $mensaje)
            $resultados[$p] = 'error'
        }
    }
    Guardar-Json $estado $RutaEstado
    return $resultados
}

# ------------------------------------------------------------------
# Instalar, arrancar con Windows, menu
# ------------------------------------------------------------------
function Comando-Vigilar { return ('powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Vigilar' -f $RutaScript) }

function Esta-Instalado {
    # instalado = arranca con Windows Y el script esta en su carpeta (si se pego en la ventana, no lo esta)
    return ([bool](Get-ItemProperty -Path $ClaveRun -Name $NombreArranque -ErrorAction SilentlyContinue)) -and (Test-Path -LiteralPath $RutaScript)
}

function Detener-Vigilancia {
    Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*SubirPlanillas.ps1*' -and $_.CommandLine -like '*-Vigilar*' -and $_.ProcessId -ne $PID } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Iniciar-Vigilancia {
    Detener-Vigilancia
    Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass', '-File', ('"{0}"' -f $RutaScript), '-Vigilar')
}

function Instalar($Config) {
    if (-not (Test-Path $Carpeta)) { New-Item -ItemType Directory -Path $Carpeta -Force | Out-Null }
    if ($PSCommandPath -and ($PSCommandPath -ne $RutaScript)) { Copy-Item -LiteralPath $PSCommandPath -Destination $RutaScript -Force }
    $pegado = -not (Test-Path -LiteralPath $RutaScript)
    if (-not $pegado) { Unblock-File -LiteralPath $RutaScript -ErrorAction SilentlyContinue }

    $yaGuardada = $false
    if ($Config.contrasena_cifrada) {
        try { Iniciar-Sesion $Config; $yaGuardada = $true; Write-Host 'Contrasena guardada: correcta.' -ForegroundColor Green } catch { }
    }
    while (-not $yaGuardada) {
        if (-not (Pedir-Contrasena $Config)) { Write-Host 'Cancelado.'; return }
        try { Iniciar-Sesion $Config; Write-Host 'Contrasena correcta.' -ForegroundColor Green; break }
        catch { Write-Host ("$($_.Exception.Message)" -replace '^[A-Z]+: ', '') -ForegroundColor Red }
    }
    Guardar-Json $Config $RutaConfig

    Write-Host ''
    Write-Host 'Buscando las planillas en las carpetas de OneDrive...' -ForegroundColor Cyan
    foreach ($p in $Planillas.Keys) {
        $ruta = Ruta-Planilla $Config $p -Interactivo
        if ($ruta) { Write-Host ('  OK  {0}: {1}' -f $Planillas[$p].Nombre, $ruta) -ForegroundColor Green }
        else { Write-Host ('  NO  {0}: no la encuentro. Sincroniza su carpeta con OneDrive (ver LEEME) y volve a ejecutar.' -f $Planillas[$p].Nombre) -ForegroundColor Yellow }
    }

    if ($pegado) {
        Write-Host ''
        Write-Host 'ATENCION: el script se pego en la ventana en lugar de ejecutar el archivo, asi que no puede quedar' -ForegroundColor Yellow
        Write-Host 'arrancando solo. La contrasena ya quedo guardada. Ejecuta el ARCHIVO con este comando:' -ForegroundColor Yellow
        Write-Host '  powershell -ExecutionPolicy Bypass -File "RUTA\SubirPlanillas.ps1"' -ForegroundColor Cyan
        Write-Host '(cambia RUTA por la carpeta donde lo descomprimiste, por ejemplo $HOME\Downloads\SubirPlanillas)'
        return
    }
    Set-ItemProperty -Path $ClaveRun -Name $NombreArranque -Value (Comando-Vigilar)
    Iniciar-Vigilancia
    Write-Host ''
    Write-Host 'Listo: las planillas se suben solas cada vez que cambian, y arranca solo con Windows.' -ForegroundColor Green
    Write-Host ('Registro: {0}' -f $RutaLog)
}

function Desinstalar {
    Detener-Vigilancia
    Remove-ItemProperty -Path $ClaveRun -Name $NombreArranque -ErrorAction SilentlyContinue
    Write-Host 'Desinstalado: ya no arranca con Windows. (Config y registro quedan en ' $Carpeta ')'
}

function Mostrar-Menu($Config) {
    $estado = Leer-Estado
    Write-Host ''
    Write-Host 'SubirPlanillas - estado' -ForegroundColor Cyan
    foreach ($p in $Planillas.Keys) {
        $e = $estado[$p]
        $cuando = 'todavia no'
        if ($e.ultima_carga) { $cuando = ([datetime]$e.ultima_carga).ToString('dd/MM/yyyy HH:mm') }
        $problema = ''
        if ($e.ultimo_error) { $problema = '  (ultimo problema: ' + $e.ultimo_error + ')' }
        Write-Host ('  {0}: ultima subida {1}{2}' -f $Planillas[$p].Nombre, $cuando, $problema)
    }
    Write-Host ''
    Write-Host '  1  Subir ahora'
    Write-Host '  2  Cambiar contrasena'
    Write-Host '  3  Ver registro'
    Write-Host '  4  Volver a buscar las planillas'
    Write-Host '  5  Desinstalar'
    Write-Host '  Enter  Salir'
    switch (Read-Host 'Elegi una opcion') {
        '1' { Revisar-Todo $Config $true | Out-Null; Iniciar-Vigilancia }
        '2' { if (Pedir-Contrasena $Config) { Iniciar-Sesion $Config; Guardar-Json $Config $RutaConfig; Write-Host 'Contrasena actualizada.' -ForegroundColor Green; Iniciar-Vigilancia } }
        '3' { if (Test-Path $RutaLog) { Start-Process notepad.exe $RutaLog } }
        '4' { $Config.rutas.planificacion = ''; $Config.rutas.productividad = ''; Guardar-Json $Config $RutaConfig
              foreach ($p in $Planillas.Keys) { $r = Ruta-Planilla $Config $p -Interactivo; Write-Host ('  {0}: {1}' -f $Planillas[$p].Nombre, $(if ($r) { $r } else { 'no encontrada' })) } }
        '5' { Desinstalar }
        default { }
    }
}

# ------------------------------------------------------------------
# Principal
# ------------------------------------------------------------------
$config = Leer-Config

if ($Desinstalar) { Desinstalar; return }

if ($UnaVez) {
    try {
        $r = Revisar-Todo $config ([bool]$Forzar)
    } catch {
        Write-Host ("$($_.Exception.Message)" -replace '^[A-Z]+: ', '')
        exit 1
    }
    $r.GetEnumerator() | ForEach-Object { Write-Host ('{0}: {1}' -f $_.Key, $_.Value) }
    return
}

if ($Vigilar) {
    $mutex = New-Object Threading.Mutex($false, 'Local\SubirPlanillas')
    if (-not $mutex.WaitOne(0)) { return }                  # ya hay uno corriendo
    Escribir-Log 'Vigilancia iniciada.'
    while ($true) {
        try {
            Revisar-Todo $config $false | Out-Null
        } catch {
            $mensaje = "$($_.Exception.Message)"
            Escribir-Log $mensaje
            if ($mensaje -like 'CREDENCIALES*') {
                Escribir-Log 'Se detiene hasta que se cambie la contrasena (clic derecho en SubirPlanillas.ps1 -> Ejecutar con PowerShell -> 2).'
                return
            }
        }
        Start-Sleep -Seconds ([Math]::Max(30, $config.intervalo_segundos))
    }
}

try {
    if ($CambiarContrasena) {
        if (Pedir-Contrasena $config) { Iniciar-Sesion $config; Guardar-Json $config $RutaConfig; Iniciar-Vigilancia; Write-Host 'Contrasena actualizada.' }
    } elseif (-not $config.contrasena_cifrada -or -not (Esta-Instalado)) {
        Instalar $config
    } else {
        Mostrar-Menu $config
    }
} catch {
    Write-Host ("$($_.Exception.Message)" -replace '^[A-Z]+: ', '') -ForegroundColor Red
}
Write-Host ''
Read-Host 'Presiona Enter para cerrar' | Out-Null
