#requires -Version 5.1
# ============================================================================
# اختبارات ملاحظة مفتاح النسخ الاحتياطي.
# لا تحتاج ويندوز ولا قاعدة بيانات ولا إنترنت:
#   pwsh -File tests\Test-BackupKeyNote.ps1        (PowerShell 7 على أي نظام)
#   powershell -ExecutionPolicy Bypass -File tests\Test-BackupKeyNote.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-BackupKeyNote.ps1")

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

$root = Join-Path ([System.IO.Path]::GetTempPath()) ("backupkeynote-test-" + [guid]::NewGuid().ToString("N"))
$notes = Join-Path ([System.IO.Path]::GetTempPath()) ("backupkeynote-notes-" + [guid]::NewGuid().ToString("N"))
$key = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_key"
try {
    New-Item -ItemType Directory -Force -Path $root | Out-Null
    New-Item -ItemType Directory -Force -Path $notes | Out-Null
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $envPath = Join-Path $root ".env"
    [System.IO.File]::WriteAllLines($envPath, @(
        "# إعداد محلي",
        "DEBUG=true",
        ("BACKUP_ENCRYPTION_KEY=" + $key),
        "SECRET_KEY=other"
    ), $utf8)
    $script:AppRootCache = $root

    Write-Host "1) قراءة المفتاح من .env"
    Check "نفس المفتاح بلا توليد" { (Get-BackupKeyForNote -EnvPath $envPath) -eq $key }
    Check "المفتاح في .env ما اتغيّرش" { (Get-Content -LiteralPath $envPath -Encoding UTF8) -contains ("BACKUP_ENCRYPTION_KEY=" + $key) }

    Write-Host "2) كتابة الملاحظة"
    $notePath = Join-Path $notes "مفتاح النسخ الاحتياطي - Admrail.txt"
    $saved = Save-BackupKeyNoteFromEnv -Path $notePath -EnvPath $envPath
    Check "الملف اتعمل" { (Test-Path -LiteralPath $saved -PathType Leaf) }
    $text = [System.IO.File]::ReadAllText($saved)
    Check "مش فيه المفتاح الكامل (تصميم مقصود)" { -not $text.Contains($key) }
    Check "فيه تعريف المفتاح (أول ٤ وآخر ٤)" { $text.Contains($key.Substring(0, 4)) -and $text.Contains($key.Substring($key.Length - 4)) }
    Check "فيه مكان المفتاح الكامل" { $text.Contains("المفتاح الكامل") }
    Check "فيه تاريخ الإنشاء" { $text -match "تاريخ الإنشاء: \d{4}-\d{2}-\d{2} \d{2}:\d{2}" }
    Check "فيه تحذير عربي" { $text.Contains("بيفك كل النسخ الاحتياطية") -and $text.Contains("متبعتوش") }
    Check "فيه اسم الجهاز" { $text -match "الجهاز:" }
    Check "الملف خارج مجلد البرنامج" { -not (Test-BackupKeyNoteInsideApp -Path $saved -AppRoot $root) }

    Write-Host "3) الضغط تاني: نفس المفتاح، بلا توليد جديد"
    $before = [System.IO.File]::ReadAllText($saved)
    Start-Sleep -Milliseconds 1100
    $saved2 = Save-BackupKeyNoteFromEnv -Path $notePath -EnvPath $envPath
    $after = [System.IO.File]::ReadAllText($saved2)
    Check "نفس المسار" { $saved -eq $saved2 }
    Check "المفتاح ما اتغيّرش في .env" { (Get-BackupKeyForNote -EnvPath $envPath) -eq $key }
    Check "سطر تعريف المفتاح كما هو" {
        $masked = $key.Substring(0, 4) + "…" + $key.Substring($key.Length - 4)
        ($before.Contains($masked)) -and ($after.Contains($masked))
    }
    Check "بقية السطور كما هي" {
        $strip = { param($t) (($t -split "`r?`n") | Where-Object { $_ -notmatch "^تاريخ الإنشاء:" }) -join "`n" }
        (& $strip $before) -eq (& $strip $after)
    }

    Write-Host "4) اسم الملف ومكانه"
    $p = Get-BackupKeyNotePath -Directory $notes
    Check "الاسم عربي واضح" { (Split-Path -Leaf $p) -eq "مفتاح النسخ الاحتياطي - Admrail.txt" }
    Check "المسار جوّه المجلد المطلوب" { (Split-Path -Parent $p) -eq $notes }
    $inside = Join-Path $root "note.txt"
    Check "حارس مجلد البرنامج يرفض مسارًا جوّه البرنامج" { (Test-BackupKeyNoteInsideApp -Path $inside -AppRoot $root) -eq $true }

    Write-Host "5) الحالات الناقصة"
    $noKeyEnv = Join-Path $root "no-key.env"
    [System.IO.File]::WriteAllLines($noKeyEnv, @("DEBUG=true"), $utf8)
    $threw = $false
    try { $null = Get-BackupKeyForNote -EnvPath $noKeyEnv } catch { $threw = $_.Exception.Message -match "مفتاح النسخ الاحتياطي غير موجود" }
    Check "مفتاح غائب => رسالة عربية" { $threw }
    $threw2 = $false
    try { $null = Get-BackupKeyForNote -EnvPath (Join-Path $root "missing.env") } catch { $threw2 = $_.Exception.Message -match "غير موجود" }
    Check ".env غائب => رسالة عربية" { $threw2 }
    $threw3 = $false
    try { $null = Save-BackupKeyNoteFromEnv -Path (Join-Path $notes "x.txt") -EnvPath $noKeyEnv } catch { $threw3 = $true }
    Check "الزر لا يكتب ملاحظة بلا مفتاح" { $threw3 -and -not (Test-Path -LiteralPath (Join-Path $notes "x.txt")) }

    Write-Host "6) حفظ المفتاح في مسار يختاره المستخدم + التحقق قبل النسخة"
    # مجلد البرنامج الحقيقي مش موجود في بيئة الاختبار: جذر وهمي حتى يبقى حارس
    # «جوه مجلد البرنامج» محدد، ويظهر حارس «جوه مجلد النسخ» اللي بنختبره.
    function Get-AppRoot { return (Join-Path $root "app-root") }
    $fakeBackupDir = Join-Path $root "backups"
    New-Item -ItemType Directory -Force -Path $fakeBackupDir | Out-Null
    function Test-PathInsideBackupDir {
        param([string]$Path)
        if (-not $Path) { return $false }
        $target = [System.IO.Path]::GetFullPath($Path).ToLowerInvariant()
        $root2 = [System.IO.Path]::GetFullPath($fakeBackupDir).TrimEnd("\", "/").ToLowerInvariant()
        return ($target -eq $root2 -or $target.StartsWith($root2 + "\") -or $target.StartsWith($root2 + "/"))
    }
    $chosen = Join-Path (Join-Path $notes "key-file") "backup_encryption.key"
    $script:savedPath = ""
    Check "يحفظ المفتاح في مسار مختار" {
        $script:savedPath = Save-BackupKeyToUserPath -Path $chosen -Key $key
        (Test-Path -LiteralPath $script:savedPath -PathType Leaf) -and ((Get-Content -LiteralPath $script:savedPath -Raw -Encoding UTF8).Trim() -eq $key)
    }
    Check "التحقق يمرّ على ملف صحيح" { (Assert-BackupKeyCopyUsable -Path $script:savedPath -Key $key) -eq $script:savedPath }
    Check "يرفض الكتابة فوق ملف بمفتاح مختلف" {
        $other = Join-Path $notes "other-key.key"
        [System.IO.File]::WriteAllText($other, "DifferentKeyValue-0123456789", $utf8)
        $threw = $false
        try { $null = Save-BackupKeyToUserPath -Path $other -Key $key } catch { $threw = $_.Exception.Message -match "مفتاح مختلف" }
        $threw
    }
    Check "يرفض مسارًا نسبيًا" {
        $threw = $false
        try { $null = Assert-BackupKeySavePathAllowed -Path "relative/key.key" } catch { $threw = $_.Exception.Message -match "مسار كامل" }
        $threw
    }
    Check "يرفض مسارًا جوه مجلد النسخ" {
        $threw = $false
        try { $null = Save-BackupKeyToUserPath -Path (Join-Path $fakeBackupDir "key.key") -Key $key } catch { $threw = $_.Exception.Message -match "جوه مجلد النسخ" }
        $threw
    }
    Check "التحقق يرفض ملفًا محذوفًا" {
        $gone = Join-Path $notes "gone.key"
        [System.IO.File]::WriteAllText($gone, $key, $utf8)
        Remove-Item -LiteralPath $gone -Force
        $threw = $false
        try { $null = Assert-BackupKeyCopyUsable -Path $gone -Key $key } catch { $threw = $_.Exception.Message -match "مش موجود" }
        $threw
    }
    Check "التحقق يرفض ملفًا بمفتاح تاني" {
        $wrong = Join-Path $notes "wrong.key"
        [System.IO.File]::WriteAllText($wrong, "AnotherKeyValue-987654321", $utf8)
        $threw = $false
        try { $null = Assert-BackupKeyCopyUsable -Path $wrong -Key $key } catch { $threw = $_.Exception.Message -match "مفتاح مختلف" }
        $threw
    }
    Check "الملاحظة فيها مكان المفتاح وخطوات الاستعادة بلا قيمة المفتاح" {
        $text = New-BackupKeyNoteText -Key $key -KeyFilePath $script:savedPath
        (-not $text.Contains($key)) -and $text.Contains($script:savedPath) -and $text.Contains("خطوات الاستعادة")
    }
    # البوابة اللينة: المفتاح محفوظ في مكان تاني => تحذير وتكمّل؛ مفيش أي نسخة => رفض
    $script:__keyDir = Join-Path $root "keydir"
    New-Item -ItemType Directory -Force -Path $script:__keyDir | Out-Null
    function Get-KeyDirectory { return $script:__keyDir }
    Check "غياب المسار المختار مع نسخة في مجلد المفاتيح => تحذير وتكمّل" {
        $copy = Join-Path $script:__keyDir "backup_encryption.key"
        [System.IO.File]::WriteAllText($copy, $key, $utf8)
        $script:__warn = ""
        $used = Assert-BackupKeyCopyUsable -Path (Join-Path $root "missing-usb\key.key") -Key $key -OnLine { param($line) $script:__warn = [string]$line }
        ($used -eq $copy) -and ($script:__warn -match "هتكمّل")
    }
    Check "مفيش أي نسخة صالحة => رفض قاطع" {
        Remove-Item -LiteralPath (Join-Path $script:__keyDir "backup_encryption.key") -Force
        $threw = $false
        try { $null = Assert-BackupKeyCopyUsable -Path (Join-Path $root "missing-usb\key.key") -Key $key } catch { $threw = $_.Exception.Message -match "النسخة اتوقفت" }
        $threw
    }
    Check "المسار المقترح في الشاشة يعدّي حارس الحفظ" {
        $suggested = Get-BackupKeySuggestedPath
        if (-not $suggested) { return $false }
        try { $null = Assert-BackupKeySavePathAllowed -Path $suggested; return $true } catch { return $false }
    }
    Check "قراءة المسار المختار من .env" {
        $envFile = Join-Path $root "path.env"
        [System.IO.File]::WriteAllLines($envFile, @("BACKUP_ENCRYPTION_KEY_FILE=" + $script:savedPath), $utf8)
        (Get-BackupKeySavePath -EnvPath $envFile) -eq $script:savedPath
    }
} finally {
    foreach ($dir in @($root, $notes)) {
        if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("كل الاختبارات نجحت: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
