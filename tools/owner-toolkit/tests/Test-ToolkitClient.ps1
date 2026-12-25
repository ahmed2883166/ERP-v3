#requires -Version 5.1
# ============================================================================
# اختبارات وضع العميل والحزمة: ما لا يحتاج ويندوز ولا قاعدة بيانات.
# التشغيل:  powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitClient.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Package.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Client.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        $result = & $Condition
        if ($result -eq $true) {
            Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green
        } else {
            $script:Failures++
            Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red
        }
    } catch {
        $script:Failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

function New-TempRoot {
    $path = Join-Path ([System.IO.Path]::GetTempPath()) ("client-test-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $path | Out-Null
    return $path
}

$tempRoot = New-TempRoot
$packageRoot = New-TempRoot

try {
    Write-Host "1) إعدادات الحزمة (client.json)"
    $root = Join-Path $tempRoot "system"
    New-Item -ItemType Directory -Force -Path $root | Out-Null
    Check "القيم الافتراضية بلا ملف" {
        $config = Get-ClientConfig -Root $root
        ($config.exe -eq "erp-backend.exe") -and ([int]$config.port -eq 8000) -and ($config.license_check -eq $true)
    }
    Check "أوامر التشغيل الافتراضية serve" {
        $config = Get-ClientConfig -Root $root
        (($config.serve_args -join " ") -like "serve --host 0.0.0.0 --port {port}") -and
            (($config.migrate_args -join " ") -eq "migrate --noinput")
    }
    Check "قراءة client.json تكتب فوق الافتراضي" {
        $payload = [ordered]@{ exe = "erp-backend.exe"; port = 8100; db_name = "erp_client"; customer = "شركة تجريبية للعرض" }
        ($payload | ConvertTo-Json) | Set-Content -LiteralPath (Get-ClientConfigPath -Root $root) -Encoding UTF8
        $config = Get-ClientConfig -Root $root
        ([int]$config.port -eq 8100) -and ($config.db_name -eq "erp_client") -and ($config.customer -eq "شركة تجريبية للعرض")
    }

    Write-Host "2) كتابة .env لأول تشغيل"
    $envPath = Get-ClientEnvPath -Root $root
    Check "مسار .env داخل مجلد system" { $envPath -eq (Join-Path $root ".env") }
    Check "كتابة الملف بالقيم الآمنة لوضع العميل" {
        $config = Get-ClientConfig -Root $root
        $config.db_password = "Passw0rdTest"
        $null = New-ClientEnvironment -Root $root -Config $config
        $values = Read-EnvFile -Path $envPath
        ($values["DEBUG"] -eq "false") -and ($values["SECURE_COOKIES"] -eq "false") -and
            ($values["DATABASE_URL"] -like "postgres://erp:Passw0rdTest@*") -and
            ($values["SECRET_KEY"].Length -ge 40) -and ($values["BACKUP_ENCRYPTION_KEY"].Length -ge 40)
    }
    Check "لا يكتب فوق .env موجود" {
        $before = Get-Content -LiteralPath $envPath -Raw
        $null = New-ClientEnvironment -Root $root -Config (Get-ClientConfig -Root $root)
        $after = Get-Content -LiteralPath $envPath -Raw
        $before -eq $after
    }

    Write-Host "3) فحص الترخيص"
    $licenseDir = Join-Path $root "license"
    New-Item -ItemType Directory -Force -Path $licenseDir | Out-Null
    Check "ملف ناقص يرفض التشغيل" {
        try { $null = Test-ClientLicense -Root $root -Config (Get-ClientConfig -Root $root); $false } catch { $true }
    }
    Check "ترخيص منتهي يرفض التشغيل" {
        '{"expires_at":"2020-01-01"}' | Set-Content -LiteralPath (Join-Path $licenseDir "customer.lic") -Encoding UTF8
        try { $null = Test-ClientLicense -Root $root -Config (Get-ClientConfig -Root $root); $false } catch { $true }
    }
    Check "ترخيص ساري يمر" {
        '{"expires_at":"2999-12-31"}' | Set-Content -LiteralPath (Join-Path $licenseDir "customer.lic") -Encoding UTF8
        $null = Test-ClientLicense -Root $root -Config (Get-ClientConfig -Root $root)
        $true
    }
    Check "تاريخ Unix يُقرأ" {
        '{"exp":4102444800}' | Set-Content -LiteralPath (Join-Path $licenseDir "customer.lic") -Encoding UTF8
        $null = Test-ClientLicense -Root $root -Config (Get-ClientConfig -Root $root)
        $true
    }
    Check "license_check=false يتخطى الفحص" {
        $config = Get-ClientConfig -Root $root
        $config.license_check = $false
        Remove-Item -LiteralPath (Join-Path $licenseDir "customer.lic") -Force
        $null = Test-ClientLicense -Root $root -Config $config
        $true
    }

    Write-Host "4) تطهير الحزمة وفحصها"
    $systemDir = Join-Path $packageRoot "system"
    foreach ($folder in @("lib", "web\assets", "license", "logs", "data\media")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $systemDir $folder) | Out-Null
    }
    "x" | Set-Content -LiteralPath (Join-Path $systemDir "erp-backend.exe") -Encoding ASCII
    "<html></html>" | Set-Content -LiteralPath (Join-Path $systemDir "web\index.html") -Encoding UTF8
    "lib" | Set-Content -LiteralPath (Join-Path $systemDir "lib\Admrail-Client.ps1") -Encoding UTF8
    '{"exe":"erp-backend.exe"}' | Set-Content -LiteralPath (Join-Path $systemDir "client.json") -Encoding UTF8
    Get-ClientEntryCmdText | Set-Content -LiteralPath (Join-Path $packageRoot "تشغيل البرنامج.cmd") -Encoding ASCII
    "leak" | Set-Content -LiteralPath (Join-Path $systemDir "settings.py") -Encoding UTF8
    "SECRET_KEY=realsecretvalue1234567890abcd" | Set-Content -LiteralPath (Join-Path $systemDir ".env") -Encoding UTF8

    Check "الفحص يلتقط السورس و.env قبل التطهير" {
        $problems = @(Test-ClientPackageTree -Path $packageRoot -ExeName "erp-backend.exe")
        ($problems.Count -ge 2)
    }
    Check "التطهير يحذف الملفين" {
        $null = Remove-PackageForbidden -Path $packageRoot
        (-not (Test-Path -LiteralPath (Join-Path $systemDir "settings.py"))) -and
            (-not (Test-Path -LiteralPath (Join-Path $systemDir ".env")))
    }
    Check "الحزمة النظيفة تعدّي بلا مشاكل" {
        $problems = @(Test-ClientPackageTree -Path $packageRoot -ExeName "erp-backend.exe")
        if ($problems.Count -gt 0) { Write-Host ("    مشاكل: " + ($problems -join " | ")) -ForegroundColor DarkGray }
        ($problems.Count -eq 0)
    }
    Check "مجلد فيه بيانات يرفض" {
        "data" | Set-Content -LiteralPath (Join-Path $systemDir "logs\old.log") -Encoding ASCII
        $problems = @(Test-ClientPackageTree -Path $packageRoot -ExeName "erp-backend.exe")
        ($problems.Count -ge 1)
    }

    Write-Host "5) ملف تشغيل العميل"
    Check "الملف الوحيد يستدعي المشغّل داخل system" {
        (Get-ClientEntryCmdText) -like "*system\lib\Admrail-Client.ps1*"
    }
    Check "ملف العميل يحمل نقطة دخول عند التنفيذ المباشر" {
        $text = Get-Content -LiteralPath (Join-Path $ToolkitRoot "lib\Admrail-Client.ps1") -Raw
        $text -like "*InvocationName -ne `".`"*"
    }
    Write-Host "6) الشبكة المحلية وأكواد الخروج"
    Check "المضيفون يشملون المحلي واسم الجهاز وعناوين الشبكة" {
        $values = Get-ClientHostValues -Addresses @("192.168.1.5", "10.0.0.7") -Port 8000 -ComputerName "PC-ERP"
        ($values.Hosts -like "*127.0.0.1*") -and ($values.Hosts -like "*pc-erp*") -and
            ($values.Hosts -like "*192.168.1.5*") -and ($values.Hosts -like "*10.0.0.7*")
    }
    Check "الأصول تحمل المنفذ الفعلي" {
        $values = Get-ClientHostValues -Addresses @("192.168.1.5") -Port 8100 -ComputerName "PC-ERP"
        ($values.Origins -like "*http://192.168.1.5:8100*") -and ($values.Origins -like "*http://127.0.0.1:8100*")
    }
    Check "لا تكرار في المضيفين" {
        $values = Get-ClientHostValues -Addresses @("192.168.1.5", "192.168.1.5") -Port 8000 -ComputerName "PC"
        (($values.Hosts -split ",").Count -eq ($values.Hosts -split "," | Select-Object -Unique).Count)
    }
    Check "بلا عناوين: المحلي فقط" {
        $values = Get-ClientHostValues -Addresses @() -Port 8000 -ComputerName ""
        ($values.Hosts -eq "127.0.0.1,localhost") -and ($values.Origins -eq "http://127.0.0.1:8000")
    }
    Check "اسم قاعدة الجدار يحمل المنفذ" { (Get-ClientFirewallRuleName -Port 8000) -eq "ERP-v3 (TCP 8000)" }
    Check "أكواد الخروج موحّدة" {
        $codes = @(
            (Get-ClientExitCode -ErrorRecord ([pscustomobject]@{ Exception = (New-ClientError "Config" "x") })),
            (Get-ClientExitCode -ErrorRecord ([pscustomobject]@{ Exception = (New-ClientError "License" "x") })),
            (Get-ClientExitCode -ErrorRecord ([pscustomobject]@{ Exception = (New-ClientError "Database" "x") })),
            (Get-ClientExitCode -ErrorRecord ([pscustomobject]@{ Exception = (New-ClientError "Migrate" "x") })),
            (Get-ClientExitCode -ErrorRecord ([pscustomobject]@{ Exception = (New-ClientError "Server" "x") })),
            (Get-ClientExitCode -ErrorRecord ([pscustomobject]@{ Exception = (New-ClientError "Other" "x") }))
        )
        ($codes -join ",") -eq "1,2,3,4,5,9"
    }
    Check "ملف التشغيل يدعم الوضع الصامت بلا نافذة" {
        $text = Get-ClientEntryCmdText
        ($text -like "*/silent*") -and ($text -like "*-WindowStyle Hidden*")
    }

    Write-Host "حارس مجلد الحزمة (المسح)"
    Check "جذر قرص مرفوض" {
        $threw = $false
        try { $null = Assert-ClientPackageOutputPath -Path ([System.IO.Path]::GetPathRoot($tempRoot)) } catch { $threw = $true }
        $threw
    }
    Check "مجلد فيه backend مرفوض" {
        $dangerous = Join-Path $tempRoot "program"
        New-Item -ItemType Directory -Force -Path (Join-Path $dangerous "backend") | Out-Null
        $threw = $false
        try { $null = Assert-ClientPackageOutputPath -Path $dangerous } catch { $threw = $true }
        $threw -and (Test-Path -LiteralPath (Join-Path $dangerous "backend"))
    }
    Check "مجلد فيه data مرفوض ولا يُمسح" {
        $dangerous = Join-Path $tempRoot "with-data"
        New-Item -ItemType Directory -Force -Path (Join-Path $dangerous "data") | Out-Null
        Set-Content -LiteralPath (Join-Path $dangerous "data\invoice.pdf") -Value "x" -Encoding UTF8
        $threw = $false
        try { $null = Assert-ClientPackageOutputPath -Path $dangerous } catch { $threw = $true }
        $threw -and (Test-Path -LiteralPath (Join-Path $dangerous "data\invoice.pdf"))
    }
    Check "مجلد فيه .env مرفوض" {
        $dangerous = Join-Path $tempRoot "with-env"
        New-Item -ItemType Directory -Force -Path $dangerous | Out-Null
        Set-Content -LiteralPath (Join-Path $dangerous ".env") -Value "SECRET_KEY=x" -Encoding UTF8
        $threw = $false
        try { $null = Assert-ClientPackageOutputPath -Path $dangerous } catch { $threw = $true }
        $threw
    }
    Check "مجلد غير معروف فيه ملفات مرفوض" {
        $unknown = Join-Path $tempRoot "photos"
        New-Item -ItemType Directory -Force -Path $unknown | Out-Null
        Set-Content -LiteralPath (Join-Path $unknown "a.jpg") -Value "x" -Encoding UTF8
        $threw = $false
        try { $null = Assert-ClientPackageOutputPath -Path $unknown } catch { $threw = $true }
        $threw
    }
    Check "مجلد جديد نظيف يعدي" {
        $clean = Join-Path $tempRoot "new-package"
        $result = Assert-ClientPackageOutputPath -Path $clean
        $result -eq ([System.IO.Path]::GetFullPath($clean))
    }
    Check "داخل المستودع: dist-package/ERP-v3 فقط مسموح" {
        $appRoot = Get-AppRoot
        $expected = [System.IO.Path]::GetFullPath((Join-Path (Join-Path $appRoot "dist-package") "ERP-v3"))
        $allowed = Assert-ClientPackageOutputPath -Path $expected
        $threwDocs = $false
        try { $null = Assert-ClientPackageOutputPath -Path (Join-Path $appRoot "docs") } catch { $threwDocs = $true }
        $threwOther = $false
        try { $null = Assert-ClientPackageOutputPath -Path (Join-Path (Join-Path $appRoot "dist-package") "other") } catch { $threwOther = $true }
        $separator = [System.IO.Path]::DirectorySeparatorChar
        $threwTrailing = $false
        try { $null = Assert-ClientPackageOutputPath -Path ((Join-Path $appRoot "docs") + $separator) } catch { $threwTrailing = $true }
        ($allowed -eq $expected) -and $threwDocs -and $threwOther -and $threwTrailing
    }
    Check "حزمة سابقة تعدي (إعادة بناء)" {
        $previous = Join-Path $tempRoot "ERP-v3"
        New-Item -ItemType Directory -Force -Path (Join-Path $previous "system") | Out-Null
        Set-Content -LiteralPath (Join-Path $previous "system\client.json") -Value "{}" -Encoding UTF8
        Set-Content -LiteralPath (Join-Path $previous "VERSION.txt") -Value "ERP-v3" -Encoding UTF8
        $result = Assert-ClientPackageOutputPath -Path $previous
        $result -eq ([System.IO.Path]::GetFullPath($previous))
    }
    Check "اسم مجلد الحزمة من اسم العميل" {
        ((Get-PackageFolderName -Customer "بدون") -eq "ERP-v3") -and ((Get-PackageFolderName -Customer "شركة النور") -eq "ERP-v3-شركة النور")
    }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $packageRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("كل الاختبارات نجحت: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
