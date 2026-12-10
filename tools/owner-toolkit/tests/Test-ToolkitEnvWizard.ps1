#requires -Version 5.1
# ============================================================================
# اختبار مخرجات «الإعداد الأول» على ملف البيئة: يبدأ من .env.example الحقيقي
# في البرنامج، يكتب القيم كما يفعل المعالج، ويتحقق أن الملف صالح للاستخدام.
# لا يحتاج قاعدة بيانات ولا ويندوز:
#   powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitEnvWizard.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")

$appRoot = Get-AppRoot
$envPath = Join-Path ([System.IO.Path]::GetTempPath()) ("wizard-env-" + [guid]::NewGuid().ToString("N") + ".env")
$failures = 0
$checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:checks++
    try {
        if ((& $Condition) -eq $true) { Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green }
        else { $script:failures++; Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red }
    } catch {
        $script:failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

try {
    Copy-Item -LiteralPath (Join-Path $appRoot ".env.example") -Destination $envPath -Force
    $rolePassword = New-StrongPassword -Length 28
    $values = [ordered]@{
        POSTGRES_USER                  = "erp"
        POSTGRES_PASSWORD              = $rolePassword
        POSTGRES_DB                    = "erp_v3"
        POSTGRES_PORT                  = "5432"
        SECRET_KEY                     = (New-UrlSafeSecret -Bytes 50)
        FIELD_ENCRYPTION_KEY           = (New-FernetKey)
        BACKUP_ENCRYPTION_KEY          = (New-FernetKey)
        BACKUP_ENCRYPTION_KEY_PREVIOUS = ""
        BACKUP_SECONDARY_ROOT          = ""
        DEBUG                          = "true"
        DATABASE_URL                   = (New-DatabaseUrl -User "erp" -Password $rolePassword -Database "erp_v3")
        ALLOWED_HOSTS                  = "*"
        CORS_ALLOWED_ORIGINS           = "http://localhost:5173"
        EMAIL_HOST                     = "smtp.gmail.com"
        EMAIL_PORT                     = "587"
        EMAIL_HOST_USER                = ""
        EMAIL_HOST_PASSWORD            = ""
        EMAIL_USE_TLS                  = "true"
        EMAIL_USE_SSL                  = "false"
        DEFAULT_FROM_EMAIL             = "erp@example.com"
    }
    Set-EnvValues -Path $envPath -Values $values
    $parsed = Read-EnvFile -Path $envPath
    $raw = Get-Content -LiteralPath $envPath -Raw

    Check "تعليقات القالب محفوظة" { $raw -match "انسخ هذا الملف إلى" }
    Check "لا تكرار لمفتاح SECRET_KEY" { (([regex]::Matches($raw, "SECRET_KEY=")).Count -eq 1) }
    Check "DATABASE_URL صحيح" { $parsed["DATABASE_URL"] -match ":5432/erp_v3$" }
    Check "كلمة السر في الرابط بلا مسافات" { $parsed["DATABASE_URL"] -notmatch " " }
    Check "DEBUG=true للشبكة المحلية" { $parsed["DEBUG"] -eq "true" }
    Check "ALLOWED_HOSTS مضبوط" { $parsed["ALLOWED_HOSTS"] -eq "*" }
    Check "مفاتيح التشفير مختلفة عن بعضها" {
        ($parsed["FIELD_ENCRYPTION_KEY"] -ne $parsed["BACKUP_ENCRYPTION_KEY"]) -and
        ($parsed["BACKUP_ENCRYPTION_KEY"] -ne $parsed["SECRET_KEY"])
    }
    Check "مفتاح النسخ 32 بايت" { ([Convert]::FromBase64String($parsed["BACKUP_ENCRYPTION_KEY"].Replace('-', '+').Replace('_', '/'))).Length -eq 32 }
    Check "BACKUP_SECONDARY_ROOT موجود" { $raw -match "(?m)^BACKUP_SECONDARY_ROOT=" }
    Check "VITE_API_URL بقي من القالب (لا يؤثر على البناء)" { $parsed["VITE_API_URL"] -eq "http://localhost:8000/api" }
} finally {
    Remove-Item -LiteralPath $envPath -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($failures -eq 0) {
    Write-Host ("نجحت كل فحوص ملف الإعداد: " + $checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $failures + " من " + $checks) -ForegroundColor Red
exit 1
