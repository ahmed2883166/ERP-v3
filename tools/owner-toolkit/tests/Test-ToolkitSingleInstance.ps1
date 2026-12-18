#requires -Version 5.1
# ============================================================================
# قفل النسخة الواحدة ورمز الخروج الصادق للوضع بلا واجهة.
#   pwsh -File tests\Test-ToolkitSingleInstance.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")

$script:Failures = 0
$script:Checks = 0
function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        $result = & $Condition
        if ($result -eq $true) { Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green }
        else { $script:Failures++; Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red }
    } catch {
        $script:Failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

$state = Join-Path ([System.IO.Path]::GetTempPath()) ("single-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $state | Out-Null
function Get-ToolkitStateRoot { return $state }

try {
    Write-Host "1) القفل يمنع نسختين"
    $first = Enter-ToolkitSingleInstance -Name "owner-toolkit"
    Check "النسخة الأولى أخذت القفل" { $null -ne $first }
    $second = Enter-ToolkitSingleInstance -Name "owner-toolkit"
    Check "النسخة التانية مرفوضة" { $null -eq $second }
    Exit-ToolkitSingleInstance -Lock $first
    $third = Enter-ToolkitSingleInstance -Name "owner-toolkit"
    Check "بعد التحرير القفل متاح" { $null -ne $third }
    Exit-ToolkitSingleInstance -Lock $third
    Check "ملف القفل اتشال بعد التحرير" { -not (Test-Path -LiteralPath (Join-Path $state "owner-toolkit.lock")) }

    Write-Host "2) رمز الخروج صادق"
    Check "فشل => 1" { (Get-HeadlessExitCode -Failed $true) -eq 1 }
    Check "نجاح => 0" { (Get-HeadlessExitCode -Failed $false) -eq 0 }
} finally {
    Remove-Item -LiteralPath $state -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل الفحوص: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
