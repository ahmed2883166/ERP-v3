#requires -Version 5.1
<#
  اختبار قفل أداة المالك (كلمة السر).

  يشتغل على PowerShell 5.1 وpwsh 6+، ولا يلمس تثبيتًا حقيقيًا: كل ملفاته في
  مجلد مؤقت. المفاتيح والرموز المستخدمة هنا تجريبية.

  الاستخدام:  powershell -NoProfile -File tests\Test-OwnerGate.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"

. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-OwnerGate.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        if ((& $Condition) -eq $true) {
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

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("owner-gate-" + [guid]::NewGuid().ToString("N"))
$stateRoot = Join-Path $tempRoot "state"
$recoveryDir = Join-Path $tempRoot "recovery"
New-Item -ItemType Directory -Force -Path $stateRoot | Out-Null
New-Item -ItemType Directory -Force -Path $recoveryDir | Out-Null

$password = "Admrail-2026-test"
$backupKey = "k7Qp2Vt9Rz4Lm8Xc3Nb6Ys1Hd5Gf0Ja2Ke7Wq9Tu4Io6Pz3Rt5Vb8Nc1"
$wrongKey = "wrong-key-0000000000000000000000000000000000000000000000000000"

try {
    Write-Host ""
    Write-Host "1) أول تشغيل: لا ملف قفل ولا ختم"
    Check "الحالة FirstRun قبل أي ضبط" { (Get-OwnerGateRecord -StateRoot $stateRoot).Mode -eq "FirstRun" }
    Check "لا يُعتبر مضبوطًا" { (Test-OwnerGateConfigured -StateRoot $stateRoot) -eq $false }

    Write-Host ""
    Write-Host "2) ضبط كلمة السر: الملفات والتخزين"
    $created = Set-OwnerGatePassword -Password $password -StateRoot $stateRoot -BackupKey $backupKey
    $paths = Get-OwnerGatePaths -StateRoot $stateRoot
    Check "ملف القفل اتكتب" { Test-Path -LiteralPath $paths.Gate -PathType Leaf }
    Check "ملف الختم اتكتب" { Test-Path -LiteralPath $paths.Seal -PathType Leaf }
    Check "الحالة Configured بعد الضبط" { (Get-OwnerGateRecord -StateRoot $stateRoot).Mode -eq "Configured" }
    Check "رمز الاسترجاع اتولد (٤ مجموعات)" { ($created.RecoveryCode -split "-").Count -eq 4 }
    $gateText = [System.IO.File]::ReadAllText($paths.Gate, [System.Text.Encoding]::UTF8)
    Check "ملف القفل لا يحتوي كلمة السر نصًا صريحًا" { -not $gateText.Contains($password) }
    Check "ملف القفل لا يحتوي رمز الاسترجاع نصًا صريحًا" { -not $gateText.Contains($created.RecoveryCode) }
    Check "ملف القفل لا يحتوي مفتاح النسخ نصًا صريحًا" { -not $gateText.Contains($backupKey) }
    $record = Get-OwnerGateRecord -StateRoot $stateRoot
    Check "الخوارزمية PBKDF2-HMAC-SHA256" { [string]$record.Record.password.algo -eq "PBKDF2-HMAC-SHA256" }
    Check "عدد الدورات ٢٦٠٠٠٠ على الأقل" { [int]$record.Record.password.iterations -ge 260000 }
    Check "الملح موجود وطوله ١٦ بايت" { ([System.Convert]::FromBase64String([string]$record.Record.password.salt)).Length -eq 16 }
    Check "المفتاح المسجَّل لمسار إعادة الضبط موجود" { $null -ne $record.Record.backupKey }
    Check "الملفان خارج مجلد البرنامج" {
        $full = [System.IO.Path]::GetFullPath($paths.Gate)
        -not $full.StartsWith([System.IO.Path]::GetFullPath($Root))
    }

    Write-Host ""
    Write-Host "3) التحقق من كلمة السر"
    $record = (Get-OwnerGateRecord -StateRoot $stateRoot).Record
    Check "كلمة السر الصحيحة تفتح" { Test-OwnerGateSecret -Secret $password -Entry $record.password }
    Check "كلمة سر غلط تُرفض" { -not (Test-OwnerGateSecret -Secret "Admrail-2026-tesT" -Entry $record.password) }
    Check "كلمة سر فارغة تُرفض" { -not (Test-OwnerGateSecret -Secret "" -Entry $record.password) }
    Check "ملح مختلف يعطي هاشًا مختلفًا" {
        $a = New-OwnerGateEntry -Secret $password
        $b = New-OwnerGateEntry -Secret $password
        $a.hash -ne $b.hash
    }
    Check "كلمة سر قصيرة تُرفض بالضبط" {
        $threw = $false
        try { $null = Set-OwnerGatePassword -Password "قصيرة" -StateRoot $stateRoot } catch { $threw = $true }
        $threw
    }

    Write-Host ""
    Write-Host "4) رمز الاسترجاع"
    Check "الرمز الصحيح يُقبل" { Test-OwnerGateSecret -Secret (ConvertTo-OwnerGateCode $created.RecoveryCode) -Entry $record.recovery }
    Check "الرمز بحروف صغيرة وبدون شرطات يُقبل" { Test-OwnerGateSecret -Secret (ConvertTo-OwnerGateCode ($created.RecoveryCode.ToLowerInvariant() -replace "-", "")) -Entry $record.recovery }
    Check "رمز غلط يُرفض" { -not (Test-OwnerGateSecret -Secret (ConvertTo-OwnerGateCode "AAAAA-BBBBB-CCCCC-DDDDD") -Entry $record.recovery) }
    Check "توحيد الرمز يصحّح O/I/L" { (ConvertTo-OwnerGateCode "oi0l-1") -eq "01011" }

    Write-Host ""
    Write-Host "5) مفتاح النسخ الاحتياطي كمسار إعادة ضبط"
    Check "المفتاح الصحيح يُقبل" { Test-OwnerGateSecret -Secret $backupKey -Entry $record.backupKey }
    Check "مفتاح غلط يُرفض" { -not (Test-OwnerGateSecret -Secret $wrongKey -Entry $record.backupKey) }

    Write-Host ""
    Write-Host "6) ملف رمز الاسترجاع عند المالك"
    $recoveryPath = Save-OwnerGateRecoveryFile -Code $created.RecoveryCode -Directory $recoveryDir
    Check "الملف اتكتب في المجلد المطلوب" { Test-Path -LiteralPath $recoveryPath -PathType Leaf }
    Check "الملف فيه الرمز" { ([System.IO.File]::ReadAllText($recoveryPath, [System.Text.Encoding]::UTF8)).Contains($created.RecoveryCode) }
    Check "الملف خارج مجلد حالة الأداة" { -not ([System.IO.Path]::GetFullPath($recoveryPath)).StartsWith([System.IO.Path]::GetFullPath($stateRoot)) }

    Write-Host ""
    Write-Host "6ب) مكان ملف الرمز: الأماكن المرفوضة والمقترحة"
    Check "مجلد حالة الأداة مرفوض (الرمز جنب الهاش = تجاوز)" { (Test-OwnerGateRecoveryFolder -Path $stateRoot -StateRoot $stateRoot) -ne "" }
    Check "مجلد البرنامج مرفوض" { (Test-OwnerGateRecoveryFolder -Path $Root -StateRoot $stateRoot) -ne "" }
    Check "أي مجلد جوه OneDrive مرفوض" {
        $oneDrive = Join-Path $tempRoot "OneDrive - Test\Keys"
        New-Item -ItemType Directory -Force -Path $oneDrive | Out-Null
        (Test-OwnerGateRecoveryFolder -Path $oneDrive -StateRoot $stateRoot) -ne ""
    }
    Check "المكان المقترح مقبول وبره OneDrive" {
        $suggestion = Get-OwnerGateRecoverySuggestion
        ($suggestion -notmatch "OneDrive") -and ((Test-OwnerGateRecoveryFolder -Path $suggestion -StateRoot $stateRoot) -eq "")
    }
    Check "الحفظ في مكان غير آمن يرمي برسالة عربية" {
        $threw = $false
        try { $null = Save-OwnerGateRecoveryFile -Code $created.RecoveryCode -Directory $stateRoot -StateRoot $stateRoot } catch { $threw = $true }
        $threw
    }

    Write-Host ""
    Write-Host "7) الحماية من المسح والتغيير"
    Remove-Item -LiteralPath $paths.Gate -Force
    $afterDelete = Get-OwnerGateRecord -StateRoot $stateRoot
    Check "مسح ملف القفل وحده لا يفتح الأداة" { $afterDelete.Mode -eq "Configured" }
    Check "وملف القفل رجع من الختم" { (Test-Path -LiteralPath $paths.Gate -PathType Leaf) }
    Check "وكلمة السر القديمة لسه شغالة" { Test-OwnerGateSecret -Secret $password -Entry (Get-OwnerGateRecord -StateRoot $stateRoot).Record.password }

    $forged = '{"version":1,"password":{"algo":"PBKDF2-HMAC-SHA256","iterations":260000,"salt":"AAAA","hash":"AAAA"},"recovery":null}'
    Write-OwnerGateFile -Path $paths.Gate -Text $forged
    $afterForge = Get-OwnerGateRecord -StateRoot $stateRoot
    Check "تغيير ملف القفل يُكتشف ويُرجَع الختم" { $afterForge.Tampered -eq $true }
    Check "والقفل الراجع هو الأصلي (كلمة السر الحقيقية تفتح)" { Test-OwnerGateSecret -Secret $password -Entry $afterForge.Record.password }

    Remove-Item -LiteralPath $paths.Gate -Force
    Remove-Item -LiteralPath $paths.Seal -Force
    Check "مسح الاثنين = أول تشغيل جديد" { (Get-OwnerGateRecord -StateRoot $stateRoot).Mode -eq "FirstRun" }

    Write-Host ""
    Write-Host "8) تغيير كلمة السر يُبطل القديمة"
    $second = Set-OwnerGatePassword -Password "Admrail-2026-new" -StateRoot $stateRoot -BackupKey $backupKey
    $record2 = (Get-OwnerGateRecord -StateRoot $stateRoot).Record
    Check "الجديدة تفتح" { Test-OwnerGateSecret -Secret "Admrail-2026-new" -Entry $record2.password }
    Check "القديمة مرفوضة" { -not (Test-OwnerGateSecret -Secret $password -Entry $record2.password) }
    Check "رمز الاسترجاع اتجدد" { $second.RecoveryCode -ne $created.RecoveryCode }
    Check "الرمز القديم مرفوض" { -not (Test-OwnerGateSecret -Secret (ConvertTo-OwnerGateCode $created.RecoveryCode) -Entry $record2.recovery) }

    Write-Host ""
    Write-Host "9) السجل لا يحتوي أسرارًا"
    $logText = ""
    try {
        $logPath = Join-Path (Split-Path -Parent (Get-ToolkitLogPath)) "*.log"
        foreach ($file in (Get-ChildItem -Path $logPath -File -ErrorAction SilentlyContinue)) { $logText += [System.IO.File]::ReadAllText($file.FullName, [System.Text.Encoding]::UTF8) }
    } catch { }
    Check "كلمة السر مش في السجل" { -not $logText.Contains($password) }
    Check "رمز الاسترجاع مش في السجل" { -not $logText.Contains($created.RecoveryCode) }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host ("فشل " + $script:Failures + " من " + $script:Checks + " فحصًا.") -ForegroundColor Red
    exit 1
}
Write-Host ("نجح كل الفحوص: " + $script:Checks + ".") -ForegroundColor Green
exit 0
