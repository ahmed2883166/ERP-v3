# فحص نسخة ويندوز على قاعدة PostgreSQL فارغة مخصصة للاختبار فقط.
param(
    [Parameter(Mandatory=$true)] [string]$DatabaseUrl,
    [string]$Dist = "$PSScriptRoot\out\erp_entry.dist",
    [int]$Port = 8123
)
$ErrorActionPreference = 'Stop'
$Dist = (Resolve-Path -LiteralPath $Dist).Path
$bin = Join-Path $Dist 'erp-backend.exe'
if (-not (Test-Path -LiteralPath $bin -PathType Leaf)) { throw 'erp-backend.exe not found.' }
if (Get-ChildItem -LiteralPath $Dist -Recurse -File | Where-Object { $_.Extension -in '.py','.pyw','.pyi' }) { throw 'Readable Python files found in the output.' }

$keys = 'DATABASE_URL','DEBUG','SECRET_KEY','ENV_FILE'
$old = @{}
foreach ($key in $keys) { $old[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
$env:DATABASE_URL = $DatabaseUrl
$env:DEBUG = 'true'
$env:SECRET_KEY = [Guid]::NewGuid().ToString() + [Guid]::NewGuid().ToString()
$env:ENV_FILE = Join-Path ([System.IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString() + '.env')
$server = $null
try {
    & $bin check
    if ($LASTEXITCODE -ne 0) { throw 'Django check failed.' }
    & $bin migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw 'Migration failed.' }
    & $bin migrate --check
    if ($LASTEXITCODE -ne 0) { throw 'Unapplied migrations remain.' }
    & $bin collectstatic --noinput
    if ($LASTEXITCODE -ne 0) { throw 'Collectstatic failed.' }
    foreach ($mode in 'runserver', 'serve') {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        $listener.Stop()
        $argv = @('runserver', "127.0.0.1:$Port", '--noreload')
        if ($mode -eq 'serve') { $argv = @('serve', '--host', '127.0.0.1', '--port', "$Port") }
        $server = Start-Process -FilePath $bin -ArgumentList $argv -WorkingDirectory $Dist -PassThru -NoNewWindow
        $ready = $false
        for ($i = 0; $i -lt 25; $i++) {
            if ($server.HasExited) { throw "$mode stopped before responding." }
            try {
                $res = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/modules/activities/" -UseBasicParsing -TimeoutSec 2
                $ready = $res.StatusCode -eq 200 -and @(ConvertFrom-Json $res.Content).Count -gt 0
                if ($ready) { break }
            } catch { }
            Start-Sleep -Seconds 1
        }
        if (-not $ready) { throw "$mode did not return ERP activities." }
        $css = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/static/admin/css/base.css" -UseBasicParsing -TimeoutSec 3
        if ($css.StatusCode -ne 200 -or -not $css.Content) { throw "$mode did not serve admin CSS." }
        Stop-Process -Id $server.Id -Force
        $server.WaitForExit()
        $server = $null
        Write-Host "PASS $mode"
    }
    Write-Host 'PASS: compiled backend smoke test only, not a customer acceptance test.'
} finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue }
    foreach ($key in $keys) { [Environment]::SetEnvironmentVariable($key, $old[$key], 'Process') }
}
