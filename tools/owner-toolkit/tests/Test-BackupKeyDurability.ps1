#requires -Version 5.1
# ============================================================================
# اختبارات متانة مفتاح النسخ: هل النسخة المشفرة قابلة للاستعادة أصلًا؟
# يغطي مسار ملف المفتاح (BACKUP_ENCRYPTION_KEY_FILE) — المسار اللي كان بيطلع
# نسخة مشفرة بلا ملاحظة مفتاح — ومسار الرفض لما الملف جوّه مجلد البرنامج.
# لا تحتاج ويندوز ولا قاعدة بيانات:
#   pwsh -File tests\Test-BackupKeyDurability.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-BackupKeyNote.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")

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

$temp = [System.IO.Path]::GetTempPath()
$appRoot = Join-Path $temp ("keydur-app-" + [guid]::NewGuid().ToString("N"))
$outside = Join-Path $temp ("keydur-out-" + [guid]::NewGuid().ToString("N"))
$backupDir = Join-Path $temp ("keydur-bak-" + [guid]::NewGuid().ToString("N"))
$stateRoot = Join-Path $temp ("keydur-state-" + [guid]::NewGuid().ToString("N"))
$key1 = "Key1111111111111111111111111111111111111111-_"
$key2 = "Key2222222222222222222222222222222222222222-_"

$script:AppRootCache = $appRoot
$script:KeyDurNotePath = Join-Path $outside "مفتاح النسخ الاحتياطي - Admrail.txt"
function Get-AppRoot { return $script:AppRootCache }
function Get-ToolkitStateRoot { return $stateRoot }
function Get-BackupDirectory { return $backupDir }
function Get-BackupKeyNotePath { param([string]$Directory) return $script:KeyDurNotePath }
function Get-KeyDirectory { return (Join-Path $outside "keys") }
function Find-BackupKeyFile { param([string]$Key, [string]$Directory) return $null }
function Get-EnvFilePath { return (Join-Path $appRoot ".env") }

foreach ($path in @($appRoot, $outside, $backupDir, $stateRoot)) { New-Item -ItemType Directory -Force -Path $path | Out-Null }
$utf8 = New-Object System.Text.UTF8Encoding($false)

try {
    Write-Host "1) المفتاح في .env => ملاحظة تُكتب تلقائيًا"
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=" + $key1), $utf8)
    $source = Resolve-BackupKeySource
    Check "المصدر .env" { $source -and $source.Source -eq "env" -and $source.Key -eq $key1 }
    $ok = $null
    try { $ok = Assert-BackupKeyStoredOutsideApp -Key $source.Key -Source $source.Source } catch { $ok = $null }
    Check "الملاحظة اتحفظت خارج مجلد البرنامج" { $null -ne $ok -and (Test-Path -LiteralPath $script:KeyDurNotePath) -and -not (Test-BackupKeyNoteInsideApp -Path $script:KeyDurNotePath) }
    Check "المفتاح الكامل في ملف مقفول خارج البرنامج" {
        $locked = Join-Path (Get-KeyDirectory) "backup_encryption.key"
        (Test-Path -LiteralPath $locked -PathType Leaf) -and (Get-Content -LiteralPath $locked -Raw -Encoding UTF8).Contains($key1)
    }
    Check "الملاحظة من غير المفتاح الكامل" { -not (Get-Content -LiteralPath $script:KeyDurNotePath -Raw -Encoding UTF8).Contains($key1) }
    Check "الملاحظة تذكر المصدر (.env)" { (Get-Content -LiteralPath $script:KeyDurNotePath -Raw -Encoding UTF8).Contains("BACKUP_ENCRYPTION_KEY") }

    Write-Host "2) المفتاح من ملف مفتاح (المسار اللي كان مكسور)"
    $keyFile = Join-Path $outside "backup_encryption.key"
    [System.IO.File]::WriteAllText($keyFile, $key2, $utf8)
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=", ("BACKUP_ENCRYPTION_KEY_FILE=" + $keyFile)), $utf8)
    $source2 = Resolve-BackupKeySource
    Check "المصدر ملف مفتاح" { $source2 -and $source2.Source -eq "file" -and $source2.Key -eq $key2 -and $source2.KeyFilePath -eq $keyFile }
    $note2 = $null
    try { $note2 = Assert-BackupKeyStoredOutsideApp -Key $source2.Key -Source $source2.Source -KeyFilePath $source2.KeyFilePath } catch { $note2 = $null }
    Check "مفتاح من ملف يطلع ملاحظة برضه" { $null -ne $note2 }
    $allNotes = @(Get-ChildItem -LiteralPath $outside -Filter "*.txt" -File -ErrorAction SilentlyContinue)
    $noteWithKey2 = $allNotes | Where-Object { (Get-Content -LiteralPath $_.FullName -Raw -Encoding UTF8).Contains($key2) } | Select-Object -First 1
    Check "المفتاح الجديد اتكتب في الملف المقفول" {
        $locked = Join-Path (Get-KeyDirectory) "backup_encryption.key"
        (Get-Content -LiteralPath $locked -Raw -Encoding UTF8).Contains($key2)
    }
    Check "الملاحظة تذكر مسار ملف المفتاح" {
        @(Get-ChildItem -LiteralPath $outside -Filter "*.txt" -File -ErrorAction SilentlyContinue |
            Where-Object { (Get-Content -LiteralPath $_.FullName -Raw -Encoding UTF8).Contains($keyFile) }).Count -ge 1
    }
    Check "ملاحظة المفتاح الأول باقية" { Test-Path -LiteralPath $script:KeyDurNotePath -PathType Leaf }

    Write-Host "3) ملف المفتاح جوّه مجلد البرنامج => النسخة تُرفض"
    $insideKey = Join-Path $appRoot "backup_encryption.key"
    [System.IO.File]::WriteAllText($insideKey, $key2, $utf8)
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=", ("BACKUP_ENCRYPTION_KEY_FILE=" + $insideKey)), $utf8)
    $refusal = ""
    try { $null = Resolve-BackupKeySource } catch { $refusal = $_.Exception.Message }
    Check "يرفض مفتاحًا داخل مجلد البرنامج" { -not [string]::IsNullOrWhiteSpace($refusal) }
    Check "الرسالة تقول أين تنقل الملف" { $refusal.Contains("انقل الملف") -and $refusal.Contains($insideKey) }

    Write-Host "3ب) المفتاح في backend\keys (الافتراضي الحقيقي للباك إند) => النسخة تُقبل"
    # BASE_DIR هو مجلد backend، و crypto.key_file_path بيبني عليه، و
    # record_key_file_in_env بيكتب المسار ده في .env — فهو المكان الافتراضي
    # اللي البرنامج نفسه بينتجه، ولازم الحارس يسمح بيه.
    $backendKeys = Join-Path (Join-Path $appRoot "backend") "keys"
    New-Item -ItemType Directory -Force -Path $backendKeys | Out-Null
    $backendKey = Join-Path $backendKeys "backup_encryption.key"
    [System.IO.File]::WriteAllText($backendKey, $key2, $utf8)
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=", ("BACKUP_ENCRYPTION_KEY_FILE=" + $backendKey)), $utf8)
    $backendRefusal = ""
    $backendSource = $null
    try { $backendSource = Resolve-BackupKeySource } catch { $backendRefusal = $_.Exception.Message }
    Check "يقبل المفتاح في backend\keys (الافتراضي)" {
        [string]::IsNullOrWhiteSpace($backendRefusal) -and $null -ne $backendSource -and
        $backendSource.Source -eq "file" -and $backendSource.Key -eq $key2
    }
    Check "رفض الافتراضي ما اشتغلتش" { [string]::IsNullOrWhiteSpace($backendRefusal) }

    Write-Host "3ج) مفتاح في backend بلا keys => يفضل مرفوض (الاستثناء ضيق)"
    $backendRootKey = Join-Path (Join-Path $appRoot "backend") "backup_encryption.key"
    [System.IO.File]::WriteAllText($backendRootKey, $key2, $utf8)
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=", ("BACKUP_ENCRYPTION_KEY_FILE=" + $backendRootKey)), $utf8)
    $narrowRefusal = ""
    try { $null = Resolve-BackupKeySource } catch { $narrowRefusal = $_.Exception.Message }
    Check "يفضل يرفض مفتاحًا في backend بلا keys" { -not [string]::IsNullOrWhiteSpace($narrowRefusal) }
    Check "رسالة الرفض تذكر المسار" { $narrowRefusal.Contains($backendRootKey) }

    Write-Host "4) ملف مفتاح مفقود => رسالة واضحة لا خطأ غامض"
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=", ("BACKUP_ENCRYPTION_KEY_FILE=" + (Join-Path $outside "ghost.key"))), $utf8)
    $missing = ""
    try { $null = Resolve-BackupKeySource } catch { $missing = $_.Exception.Message }
    Check "رسالة الملف المفقود تذكر المسار" { $missing.Contains("ghost.key") }
    Check "لا يوجد مفتاح => لا مصدر" {
        [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY="), $utf8)
        $null -eq (Resolve-BackupKeySource)
    }

    Write-Host "5) تعذّر كتابة الملاحظة => رفض النسخة برسالة تذكر المكان"
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=" + $key1), $utf8)
    $blocked = Join-Path $outside "blocked-note.txt"
    New-Item -ItemType Directory -Force -Path $blocked | Out-Null
    $script:KeyDurNotePath = $blocked
    # مفتاح جديد لم يُسجَّل بعد: الحارس بيمر بمسار كتابة الملاحظة
    $key3 = "Key3333333333333333333333333333333333333333-_"
    $message = ""
    try { $null = Assert-BackupKeyStoredOutsideApp -Key $key3 } catch { $message = $_.Exception.Message }
    Check "يرفض النسخة لما الملاحظة ما تتكتبش" { -not [string]::IsNullOrWhiteSpace($message) }
    Check "الرسالة تذكر المكان المطلوب" { $message.Contains($blocked) }
    Write-Host "6) كتابة ذرّية: فشل بين الكتابة والاستبدال لا يضيّع السجل القديم"
    [System.IO.File]::WriteAllLines((Join-Path $appRoot ".env"), @("BACKUP_ENCRYPTION_KEY=" + $key1), $utf8)
    $script:KeyDurNotePath = Join-Path $outside "atomic-note.txt"
    $firstNote = Save-BackupKeyNote -Key $key1 -Path $script:KeyDurNotePath
    $before = Get-Content -LiteralPath $firstNote -Raw -Encoding UTF8
    Check "الملاحظة الأولى اتكتبت" { $before.Contains("مفتاح النسخ الاحتياطي") -and -not $before.Contains($key1) }
    $null = Save-BackupKeyNote -Key $key1 -Path $firstNote
    Check "نسخة احتياطية .bak موجودة بعد الكتابة فوق موجود" { Test-Path -LiteralPath ($firstNote + ".bak") -PathType Leaf }

    $env:ERP_ATOMIC_FAIL_BEFORE_REPLACE = "1"
    $atomicError = ""
    try { $null = Save-BackupKeyNote -Key $key2 -Path $firstNote } catch { $atomicError = $_.Exception.Message }
    Remove-Item Env:\ERP_ATOMIC_FAIL_BEFORE_REPLACE -ErrorAction SilentlyContinue

    Check "العملية أبلغت عن الفشل" { -not [string]::IsNullOrWhiteSpace($atomicError) }
    Check "السجل القديم سليم بعد الفشل" { (Get-Content -LiteralPath $firstNote -Raw -Encoding UTF8).Contains("مفتاح النسخ الاحتياطي") }
    Check "السجل القديم لم يتحول للمفتاح الجديد" { -not (Get-Content -LiteralPath $firstNote -Raw -Encoding UTF8).Contains($key2) }
    Check "لا ملفات مؤقتة متروكة" {
        -not (Get-ChildItem -LiteralPath $outside -Filter "*.tmp" -Force -File -ErrorAction SilentlyContinue)
    }

    Write-Host "7) نفس الحماية لملف مفتاح الشركة"
    $companyKeyPath = Join-Path $backupDir "keyfile-company.txt"
    [System.IO.File]::WriteAllText($companyKeyPath, ("شركة قديمة`nالمفتاح: " + $key1), $utf8)
    $env:ERP_ATOMIC_FAIL_BEFORE_REPLACE = "1"
    $companyError = ""
    try {
        $null = Write-BackupKeyFile -Directory $backupDir -Company "شركة" -BackupFile (Join-Path $backupDir "x.dump") -Key $key1
    } catch { $companyError = $_.Exception.Message }
    Remove-Item Env:\ERP_ATOMIC_FAIL_BEFORE_REPLACE -ErrorAction SilentlyContinue
    Check "ملف المفتاح: فشل الاستبدال يُبلَّغ" { -not [string]::IsNullOrWhiteSpace($companyError) }

    Write-Host "7ب) ثلاث نسخ بثلاثة مفاتيح => ثلاثة سجلات (العيب الأصلي)"
    $threeDir = Join-Path $outside "keys-three"
    New-Item -ItemType Directory -Force -Path $threeDir | Out-Null
    foreach ($i in 1..3) {
        $dump = Join-Path $backupDir ("three-" + $i + ".dump")
        [System.IO.File]::WriteAllText($dump, "x", $utf8)
        $null = Write-BackupKeyFile -Directory $threeDir -Company "شركة" -BackupFile $dump -Key ("THREEKEY" + $i)
    }
    $threePath = Get-BackupKeyFilePath -Directory $threeDir -Company "شركة"
    $threeText = Get-Content -LiteralPath $threePath -Raw -Encoding UTF8
    Check "ثلاثة سجلات لثلاث نسخ" { ([regex]::Matches($threeText, "المفتاح: THREEKEY")).Count -eq 3 }
    Check "كل مفتاح من الثلاثة موجود" { $threeText.Contains("THREEKEY1") -and $threeText.Contains("THREEKEY2") -and $threeText.Contains("THREEKEY3") }
    Check "الملف مش سطر واحد" { @(Get-Content -LiteralPath $threePath -Encoding UTF8).Count -gt 5 }

    Write-Host "7ج) backup1.dump وbackup10.dump: تحديث سجل الأول لا يحذف سجل التاني"
    $similarDir = Join-Path $outside "keys-similar"
    New-Item -ItemType Directory -Force -Path $similarDir | Out-Null
    $dump1 = Join-Path $backupDir "backup1.dump"
    $dump10 = Join-Path $backupDir "backup10.dump"
    [System.IO.File]::WriteAllText($dump1, "1", $utf8)
    [System.IO.File]::WriteAllText($dump10, "10", $utf8)
    $null = Write-BackupKeyFile -Directory $similarDir -Company "شركة" -BackupFile $dump1 -Key "KEY-FIRST"
    $null = Write-BackupKeyFile -Directory $similarDir -Company "شركة" -BackupFile $dump10 -Key "KEY-TENTH"
    $null = Write-BackupKeyFile -Directory $similarDir -Company "شركة" -BackupFile $dump1 -Key "KEY-FIRST-AGAIN"
    $similarPath = Get-BackupKeyFilePath -Directory $similarDir -Company "شركة"
    $similarText = Get-Content -LiteralPath $similarPath -Raw -Encoding UTF8
    Check "سجل backup10.dump لسه موجود" { $similarText.Contains("KEY-TENTH") }
    Check "سجل backup1.dump اتحدّث لمفتاحه الجديد" { $similarText.Contains("KEY-FIRST-AGAIN") }
    $similarLines = @(Get-Content -LiteralPath $similarPath -Encoding UTF8)
    Check "سطر واحد بالظبط لـbackup1.dump" { @($similarLines | Where-Object { (Get-BackupRecordFileName $_) -eq "backup1.dump" }).Count -eq 1 }
    Check "سطر واحد بالظبط لـbackup10.dump" { @($similarLines | Where-Object { (Get-BackupRecordFileName $_) -eq "backup10.dump" }).Count -eq 1 }
    Check "سجل backup10 محتفظ بمفتاحه" {
        @($similarLines | Where-Object { (Get-BackupRecordFileName $_) -eq "backup10.dump" -and $_ -match "KEY-TENTH" }).Count -eq 1
    }

    Write-Host "8) تدوير المفتاح + تجاوز السقف: سجل المفتاح القديم لا يضيع"
    $keyDir = Join-Path $outside "keys"
    New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
    $oldDump = Join-Path $backupDir "erp-v3-db-20260101-010101.dump"
    [System.IO.File]::WriteAllText($oldDump, "OLD-BACKUP", $utf8)
    $null = Write-BackupKeyFile -Directory $keyDir -Company "شركة" -BackupFile $oldDump -Key $key1
    $keyFilePath = Get-BackupKeyFilePath -Directory $keyDir -Company "شركة"
    Check "سجل المفتاح القديم مكتوب" { (Get-Content -LiteralPath $keyFilePath -Raw -Encoding UTF8).Contains($key1) }

    for ($i = 1; $i -le 105; $i++) {
        $newDump = Join-Path $backupDir ("erp-v3-db-20260201-" + $i.ToString("000000") + ".dump")
        [System.IO.File]::WriteAllText($newDump, "NEW", $utf8)
        $null = Write-BackupKeyFile -Directory $keyDir -Company "شركة" -BackupFile $newDump -Key $key2
    }
    $keyText = Get-Content -LiteralPath $keyFilePath -Raw -Encoding UTF8
    Check "سجل المفتاح القديم باقٍ بعد ١٠٥ نسخة بمفتاح جديد" { $keyText.Contains($key1) }
    Check "سجل مفتاح النسخة القديمة لسه موجود وبيتلاقى" {
        $found = @(Get-BackupKeyRecordsForFile -File $oldDump)
        @($found | Where-Object { $_.Key -eq $key1 }).Count -ge 1
    }
    Check "تحذير التدوير مكتوب في السجل" { $keyText.Contains("المفتاح اتغيّر") }

    Write-Host "9) الأرشيف: البحث يشمل السجل والأرشيف ويقول لقى المفتاح فين"
    $archiveFile = $keyFilePath + ".archive.txt"
    [System.IO.File]::WriteAllText($archiveFile, ("2025-01-01 00:00 | " + (Split-Path -Leaf $oldDump) + " | المفتاح: " + $key1), $utf8)
    $records = @(Get-BackupKeyRecordsForFile -File $oldDump)
    Check "سجل المفتاح القديم موجود في الأرشيف" { $records.Count -ge 1 }
    Check "السجل يذكر ملف الأرشيف" { @($records | Where-Object { $_.Record -eq $archiveFile }).Count -ge 1 }
    Check "المفتاح نفسه صح" { @($records | Where-Object { $_.Key -eq $key1 }).Count -ge 1 }

    Write-Host "10) حالة النسخ: حديثة / قديمة / مفيش"
    $healthDir = Join-Path $outside "health"
    New-Item -ItemType Directory -Force -Path $healthDir | Out-Null
    Check "مجلد مفقود => رسالة واضحة" { (Get-ErpBackupHealth -Directory (Join-Path $outside "nope")).Message.Contains("غير موجود") }
    Check "مجلد فاضي => مفيش نسخ" { (Get-ErpBackupHealth -Directory $healthDir).Count -eq 0 }
    $fresh = Join-Path $healthDir "fresh.dump"
    [System.IO.File]::WriteAllText($fresh, "x", $utf8)
    Check "نسخة حديثة => مش قديمة" { -not (Get-ErpBackupHealth -Directory $healthDir).Stale }
    [System.IO.File]::SetLastWriteTimeUtc($fresh, (Get-Date).ToUniversalTime().AddHours(-40))
    $oldHealth = Get-ErpBackupHealth -Directory $healthDir
    Check "نسخة عمرها ٤٠ ساعة => قديمة" { $oldHealth.Stale }
    Check "الرسالة تقول العمر" { $oldHealth.Message.Contains("ساعة") }

    Write-Host "11) مفتاح تشفير الحقول: نسخة مع المفاتيح + تحذير لو غايب"
    $env:FIELD_ENCRYPTION_KEY = "FIELDKEY-0123456789abcdef"
    $savedField = Save-ErpFieldKeySnapshot
    Check "اتحفظ في مجلد المفاتيح" { $savedField.Saved }
    Check "المحتوى صح" {
        $f = Join-Path (Get-KeyDirectory) "field_encryption.key"
        (Test-Path -LiteralPath $f -PathType Leaf) -and ((Get-Content -LiteralPath $f -Raw -Encoding UTF8).Trim() -eq "FIELDKEY-0123456789abcdef")
    }
    Remove-Item Env:\FIELD_ENCRYPTION_KEY -ErrorAction SilentlyContinue
    $missingField = Save-ErpFieldKeySnapshot -KeyDirectory (Join-Path $outside "keys-nofield")
    Check "مفتاح غايب => تحذير صريح مش فشل صامت" { (-not $missingField.Saved) -and $missingField.Message.Contains("مفتاح تشفير الحقول") }

    Write-Host "12) فشل سجل المفتاح = فشل النسخة (مش تحذير)"
    $okRecord = Save-ErpBackupKeyRecord -Company "شركة" -BackupFile (Join-Path $backupDir "rec-ok.dump") -Key $key1
    Check "سجل ناجح يرجّع المسار" { $okRecord -and (Test-Path -LiteralPath $okRecord -PathType Leaf) }
    $insideKeys = Join-Path $appRoot "keys-inside"
    New-Item -ItemType Directory -Force -Path $insideKeys | Out-Null
    function Get-KeyDirectory { return $insideKeys }
    $threw = $false
    $msg = ""
    try { $null = Save-ErpBackupKeyRecord -Company "شركة" -BackupFile (Join-Path $backupDir "rec-bad.dump") -Key $key1 } catch { $threw = $true; $msg = $_.Exception.Message }
    Check "فشل السجل يرمي خطأ" { $threw }
    Check "الرسالة تقول النسخة مش معتمدة" { $msg.Contains("مش معتمدة") }
    function Get-KeyDirectory { return (Join-Path $outside "keys") }

    Write-Host "13) النسخة اليتيمة تتنقل لـquarantine مش تفضل في مجلد النسخ"
    $destDir = Join-Path $outside "dest"
    New-Item -ItemType Directory -Force -Path $destDir | Out-Null
    $orphanSource = Join-Path $destDir "erp-v3-db-20260101-000000.dump"
    [System.IO.File]::WriteAllText($orphanSource, "ENC", $utf8)
    $moved = Move-OrphanBackup -Path $orphanSource -Destination $destDir
    Check "الملف اتنقل" { -not (Test-Path -LiteralPath $orphanSource) }
    Check "بقى في quarantine باسم orphan-" { $moved -and (Split-Path -Leaf $moved).StartsWith("orphan-") -and (Split-Path -Parent $moved) -eq (Join-Path $destDir "quarantine") }
    Check "مفيش ملف .dump في مجلد النسخ نفسه" { @(Get-ChildItem -LiteralPath $destDir -Filter "*.dump" -File -ErrorAction SilentlyContinue).Count -eq 0 }

    Write-Host "14) مفتاح جوّه مجلد النسخ = مرفوض"
    $insideBackupNote = Join-Path $backupDir "note-inside.txt"
    Check "المساعد بيعرف مجلد النسخ" { Test-PathInsideBackupDir -Path $insideBackupNote }
    Check "مسار بره مجلد النسخ مقبول" { -not (Test-PathInsideBackupDir -Path (Join-Path $outside "n.txt")) }
    $script:KeyDurNotePath = $insideBackupNote
    $backupRefusal = ""
    $keyNew = "Key4444444444444444444444444444444444444444-_"
    try { $null = Assert-BackupKeyStoredOutsideApp -Key $keyNew } catch { $backupRefusal = $_.Exception.Message }
    Check "يرفض ملاحظة داخل مجلد النسخ" { -not [string]::IsNullOrWhiteSpace($backupRefusal) }
    Check "الرسالة تشرح السبب" { $backupRefusal.Contains("تشفير بلا معنى") }
    $script:KeyDurNotePath = Join-Path $outside "مفتاح النسخ الاحتياطي - Admrail.txt"

} finally {
    foreach ($path in @($appRoot, $outside, $backupDir, $stateRoot)) {
        Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue
    }
}


Write-Host "تثبيت المهمة المجدولة: التحقق"
if ($env:OS -eq "Windows_NT") {
    Write-Host "  [تخطي] على ويندوز — الفحص الحقيقي في رن التثبيت"
} else {
    Check "غير ويندوز => رسالة عربية بلا استثناء" {
        $r = Install-ErpBackupSchedule
        ($r -and $r.Ok -eq $false -and $r.Message -match "ويندوز")
    }
    Check "فحص التسجيل على غير ويندوز = false" { (Test-ErpBackupScheduleRegistered) -eq $false }
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل الفحوص: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
