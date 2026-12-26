#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : النسخ الاحتياطي والاستعادة
# pg_dump -Fc ثم تشفير بمفتاح البرنامج نفسه (BACKUP_ENCRYPTION_KEY) عبر
# py/erp_backup.py — أي نسخة تأخذها الأداة تُستعاد من داخل البرنامج أيضًا.
# لا تُكتب أي نسخة غير مشفرة على القرص.
#
# حدود معلنة (حزمة ٥٤): نسخة الأداة قاعدة بيانات فقط — بلا مرفقات وبلا
# ترخيص داخل الملف (مفتاح تشفير الحقول يُحفظ snapshot منفصلًا بجانب
# المفاتيح). الحزمة الكاملة (قاعدة + مرفقات + مفاتيح + ترخيص) هي نسخة
# البرنامج نفسه من شاشة «النسخ الاحتياطي» أو backup_now. الأداة تعلن
# ذلك صراحة عند كل نسخة حتى لا يُكتشف غياب المرفقات وقت الرجوع.
# بناء حزمة كاملة من الأداة مؤجل: يحتاج اكتشاف MEDIA_ROOT/الترخيص من
# إعدادات العميل وبناء بيان الحزمة نفسه، ويُختبر على ويندوز حقيقي.
# ============================================================================

function Get-OtherDriveRoots {
    <#
      جذور الأقراص الأخرى الجاهزة على الجهاز (غير قرص البرنامج).
      الثابتة أولًا ثم الأكبر مساحة، وبعدها القابلة للإزالة، ثم أقراص الشبكة.
    #>
    param([string]$ExcludeRoot)
    $excluded = ""
    if (-not [string]::IsNullOrWhiteSpace($ExcludeRoot)) {
        $excluded = $ExcludeRoot.TrimEnd("\").ToLowerInvariant()
    }
    $fixed = @()
    $removable = @()
    $network = @()
    try {
        foreach ($drive in [System.IO.DriveInfo]::GetDrives()) {
            try {
                if (-not $drive.IsReady) { continue }
                $root = $drive.RootDirectory.FullName.TrimEnd("\").ToLowerInvariant()
                if ($excluded -and $root -eq $excluded) { continue }
                switch ($drive.DriveType) {
                    "Fixed" { $fixed += $drive }
                    "Removable" { $removable += $drive }
                    "Network" { $network += $drive }
                }
            } catch { }
        }
    } catch { }
    $result = @()
    foreach ($group in @($fixed, $removable, $network)) {
        foreach ($drive in ($group | Sort-Object -Property @{ Expression = { $_.AvailableFreeSpace } } -Descending)) {
            $result += $drive.RootDirectory.FullName.TrimEnd("\")
        }
    }
    return $result
}

function Get-AppDriveRoot {
    param([string]$AppRoot)
    if (-not $AppRoot) { $AppRoot = Get-AppRoot }
    $full = Normalize-BackupPath $AppRoot
    if (-not $full) { return "" }
    return ([System.IO.Path]::GetPathRoot($full)).TrimEnd("\")
}

function Get-DefaultBackupDirectory {
    <#
      الافتراضي: على درايف مختلف عن درايف البرنامج لو موجود، وإلا مسار
      يسمح للمستخدم العادي بالكتابة (%ProgramData%\Admrail\Backups).
      جذر C:\ يطلب صلاحية مدير، فلا نستخدمه.
    #>
    $appDrive = Get-AppDriveRoot
    $others = @(Get-OtherDriveRoots -ExcludeRoot $appDrive)
    if ($others.Count -gt 0) { return (Join-Path $others[0] "Admrail-Backups") }
    $base = $env:ProgramData
    if ([string]::IsNullOrWhiteSpace($base)) {
        $drive = $env:SystemDrive
        if ([string]::IsNullOrWhiteSpace($drive)) { $drive = "C:" }
        $base = Join-Path $drive "ProgramData"
    }
    return (Join-Path (Join-Path $base "Admrail") "Backups")
}

function Assert-BackupDriveAllowed {
    <#
      قاعدة أحمد: النسخ على درايف مختلف عن درايف البرنامج.
      لو فيه درايف تاني والمسار على درايف البرنامج: رفض.
      لو الجهاز كله درايف واحد: تأكيد صريح (عبر -Confirm)، وإلا تحذير في اللوج فقط.
    #>
    param([string]$Path, [string]$AppRoot, [scriptblock]$Confirm)
    $target = Normalize-BackupPath $Path
    if (-not $target) { return }
    $appDrive = Get-AppDriveRoot -AppRoot $AppRoot
    $targetDrive = ([System.IO.Path]::GetPathRoot($target)).TrimEnd("\")
    if ($appDrive -and $targetDrive -and ($targetDrive -ine $appDrive)) { return }
    $others = @(Get-OtherDriveRoots -ExcludeRoot $appDrive)
    if ($others.Count -gt 0) {
        throw "النسخ على نفس الهارد بتاع البرنامج. لو الهارد باظ، الاتنين يروحوا. اختار درايف تاني."
    }
    $message = "الجهاز ده مفيهوش غير درايف واحد، فالنسخة هتبقى على نفس هارد البرنامج. متابعة؟"
    if ($Confirm) {
        $agreed = & $Confirm $message
        if (-not $agreed) {
            throw "لازم هارد خارجي أو مجلد شبكة لمجلد النسخ. النسخة على نفس الهارد مش حماية حقيقية."
        }
        Write-ToolkitLog ("نسخة على نفس درايف البرنامج (لا يوجد درايف آخر) بموافقة المستخدم: " + $target) "WARN"
        return
    }
    Write-ToolkitLog ("نسخة على نفس درايف البرنامج (لا يوجد درايف آخر على الجهاز): " + $target) "WARN"
}

function Normalize-BackupPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return "" }
    $clean = $Path.Trim().Trim('"').Trim()
    if (-not $clean) { return "" }
    try { $full = [System.IO.Path]::GetFullPath($clean) } catch { throw ("مسار غير صالح: " + $Path) }
    return $full.TrimEnd("\")
}

function Test-PathInsideAppRoot {
    <# هل المسار جوه مجلد البرنامج (أو هو نفسه)؟ المقارنة على المسار الكامل لا النص. #>
    param([string]$Path, [string]$AppRoot)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    if (-not $AppRoot) { $AppRoot = Get-AppRoot }
    $target = ([System.IO.Path]::GetFullPath((Normalize-BackupPath $Path))).ToLowerInvariant()
    $root = ([System.IO.Path]::GetFullPath($AppRoot)).TrimEnd("\", "/").ToLowerInvariant()
    if ($target -eq $root) { return $true }
    # الفاصل يختلف بين ويندوز (\\) ولينكس (/)، والاختبارات بتشتغل على الاتنين
    foreach ($separator in @("\", "/")) {
        if ($target.StartsWith($root + $separator)) { return $true }
    }
    return $false
}

function Assert-BackupPathAllowed {
    <#
      القاعدة الإجبارية: مجلد النسخ ممنوع يكون جوه مجلد البرنامج.
      لو البرنامج اتمسح أو اتعاد تنصيبه، النسخ تضيع معاه.
    #>
    param([string]$Path, [string]$AppRoot)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw ("مجلد النسخ الاحتياطي مطلوب. اختار مكان بره مجلد البرنامج، مثل " + (Get-DefaultBackupDirectory) + ".")
    }
    if (Test-PathInsideAppRoot -Path $Path -AppRoot $AppRoot) {
        throw "مجلد النسخ ممنوع يكون جوه مجلد البرنامج — لو البرنامج اتمسح أو اتعاد تنصيبه، النسخ هتضيع معاه. اختار مكان تاني."
    }
    return (Normalize-BackupPath $Path)
}

function Initialize-BackupDirectory {
    <#
      ينشئ مجلد النسخ ويتأكد إن الكتابة فيه شغالة فعلًا (لا مجرد وجوده).
      القاعدة: ممنوع جوه مجلد البرنامج. ولو على نفس درايف البرنامج يُسأل المستخدم مرة واحدة.
    #>
    param([string]$Path, [scriptblock]$Confirm)
    $appRoot = ""
    try { $appRoot = Get-AppRoot } catch { }
    $full = Assert-BackupPathAllowed -Path $Path -AppRoot $appRoot
    if ($Confirm) {
        $appDrive = ""
        try { $appDrive = Get-AppDriveRoot } catch { }
        $backupDrive = ""
        try { $backupDrive = Get-AppDriveRoot -AppRoot $full } catch { }
        if ($appDrive -and $backupDrive -and ($appDrive -eq $backupDrive)) {
            $question = "مجلد النسخ على نفس درايف البرنامج (" + $full + "). لو الدرايف ده اتلف، النسخ هتضيع مع البرنامج. أكمل كده؟"
            if (-not (& $Confirm $question)) {
                throw "تم إلغاء اختيار مجلد النسخ. اختار مجلدًا على درايف آخر، أو أعد المحاولة وأكّد."
            }
        }
    }
    $message = "معرفتش أعمل مجلد النسخ في " + $full + ". اختار مجلد تاني تقدر تكتب فيه."
    if (-not (Test-Path -LiteralPath $full -PathType Container)) {
        try { New-Item -ItemType Directory -Force -Path $full | Out-Null } catch { throw $message }
    }
    if (-not (Test-Path -LiteralPath $full -PathType Container)) { throw $message }
    $probe = Join-Path $full (".write-test-" + [guid]::NewGuid().ToString("N"))
    try {
        Set-Content -LiteralPath $probe -Value "x" -Encoding ASCII -ErrorAction Stop
        Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
    } catch {
        throw $message
    }
    Write-ToolkitLog ("مجلد النسخ جاهز: " + $full)
    return $full
}

function Set-BackupDirectory {
    <# يحفظ مجلد النسخ في إعدادات الأداة بعد التحقق من القاعدة. #>
    param([string]$Path, [scriptblock]$Confirm)
    $full = Initialize-BackupDirectory -Path $Path -Confirm $Confirm
    $config = Get-ToolkitConfig
    $config.BackupDir = $full
    Save-ToolkitConfig -Config $config
    Write-ToolkitLog ("مجلد النسخ الاحتياطي: " + $full)
    return $full
}

function Get-BackupDirectory {
    <#
      مجلد النسخ المحفوظ. لا رجوع أبدًا إلى مجلد البرنامج: أي قيمة محفوظة
      جوه مجلد البرنامج تُتجاهل ويُستخدم الافتراضي خارجه.
    #>
    $config = Get-ToolkitConfig
    $configured = $config.BackupDir
    if (-not [string]::IsNullOrWhiteSpace($configured)) {
        if (Test-PathInsideAppRoot -Path $configured) {
            Write-ToolkitLog ("مجلد نسخ محفوظ داخل مجلد البرنامج رُفض واستُبدل بالافتراضي: " + $configured) "WARN"
        } else {
            return (Normalize-BackupPath $configured)
        }
    }
    return (Get-DefaultBackupDirectory)
}

function Get-ErpBackupScript {
    return (Join-Path $script:ToolkitRoot "py\erp_backup.py")
}

function Get-ErpPythonEnvironment {
    <# متغيرات البيئة التي يحتاجها مساعد التشفير (من .env) #>
    $envPath = Get-EnvFilePath
    $values = Read-EnvFile -Path $envPath
    $env = @{ PYTHONIOENCODING = "utf-8"; PYTHONUTF8 = "1" }
    foreach ($key in @("BACKUP_ENCRYPTION_KEY", "BACKUP_ENCRYPTION_KEY_PREVIOUS", "BACKUP_ENCRYPTION_KEY_FILE", "SECRET_KEY", "FIELD_ENCRYPTION_KEY")) {
        if ($values.Contains($key) -and -not [string]::IsNullOrWhiteSpace($values[$key])) { $env[$key] = $values[$key] }
    }
    return $env
}

function Invoke-ErpBackupHelper {
    <# تشغيل مساعد التشفير وإرجاع خرجه. -BackupKey يستبدل مفتاح .env بمفتاح المستخدم. #>
    param([string[]]$Arguments, [int]$TimeoutSec = 600, [string]$BackupKey)
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» لمعرفة ما ينقص." }
    $script = Get-ErpBackupScript
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "ملف مساعد التشفير مفقود: $script" }
    $helperEnv = Get-ErpPythonEnvironment
    if (-not [string]::IsNullOrWhiteSpace($BackupKey)) {
        # مفتاح المستخدم هو المرجع: لا نترك مفتاحًا قديمًا يخدع المحاولة
        $helperEnv["BACKUP_ENCRYPTION_KEY"] = $BackupKey.Trim()
        $helperEnv.Remove("BACKUP_ENCRYPTION_KEY_PREVIOUS")
    }
    $result = Invoke-Process -FilePath $python -Arguments (@($script) + $Arguments) -Environment $helperEnv -TimeoutSec $TimeoutSec
    if ($result.ExitCode -ne 0) {
        throw (($result.Error + " " + $result.Output).Trim())
    }
    return $result.Output
}

function Test-BackupEncryptionKey {
    <# فحص أن المفتاح موجود وصالح وأن التشفير/الفك يعملان فعليًا #>
    try {
        $output = Invoke-ErpBackupHelper -Arguments @("selftest") -TimeoutSec 120
        return [pscustomobject]@{ Ok = $true; Detail = $output.Trim() }
    } catch {
        return [pscustomobject]@{ Ok = $false; Detail = $_.Exception.Message }
    }
}

function Get-BackupCompanyName {
    <# اسم الشركة لملف المفتاح: من الإعداد، وإلا اسم قاعدة البيانات. #>
    param([string]$Company, [string]$Database)
    if (-not [string]::IsNullOrWhiteSpace($Company)) { return $Company.Trim() }
    try {
        $config = Get-ToolkitConfig
        if ($config -and -not [string]::IsNullOrWhiteSpace($config.CompanyName)) { return ([string]$config.CompanyName).Trim() }
    } catch { }
    if (-not [string]::IsNullOrWhiteSpace($Database)) { return $Database.Trim() }
    return "شركة"
}

function ConvertTo-BackupFileSafeName {
    <# اسم صالح لملف ويندوز: بلا رموز ممنوعة ولا مسافات زايدة. #>
    param([string]$Name)
    if ([string]::IsNullOrWhiteSpace($Name)) { return "شركة" }
    $safe = $Name.Trim()
    foreach ($bad in @('\', '/', ':', '*', '?', '"', '<', '>', '|')) { $safe = $safe.Replace($bad, "-") }
    $safe = ($safe -replace '\s+', ' ').Trim().TrimEnd('.')
    if ($safe.Length -gt 80) { $safe = $safe.Substring(0, 80).Trim() }
    if ([string]::IsNullOrWhiteSpace($safe)) { return "شركة" }
    return $safe
}

function Get-DefaultKeyDirectory {
    <# مفاتيح النسخ في مجلد مستقل عن مجلد النسخ: %USERPROFILE%\Documents\Admrail-Keys #>
    $profileDir = $env:USERPROFILE
    if ([string]::IsNullOrWhiteSpace($profileDir)) { $profileDir = [Environment]::GetFolderPath("UserProfile") }
    if ([string]::IsNullOrWhiteSpace($profileDir)) { $profileDir = $env:LOCALAPPDATA }
    if ([string]::IsNullOrWhiteSpace($profileDir)) { $profileDir = [System.IO.Path]::GetTempPath() }
    return (Join-Path (Join-Path $profileDir "Documents") "Admrail-Keys")
}

function Test-PathOverlap {
    <# هل أحد المسارين جوه الآخر (أو هما نفس المسار)؟ #>
    param([string]$A, [string]$B)
    if ([string]::IsNullOrWhiteSpace($A) -or [string]::IsNullOrWhiteSpace($B)) { return $false }
    $x = (Normalize-BackupPath $A).ToLowerInvariant()
    $y = (Normalize-BackupPath $B).ToLowerInvariant()
    if (-not $x -or -not $y) { return $false }
    if ($x -eq $y) { return $true }
    return ($x.StartsWith($y + "\") -or $y.StartsWith($x + "\"))
}

function Assert-KeyPathAllowed {
    <#
      مجلد المفاتيح: ممنوع جوه مجلد البرنامج، وممنوع يتقاطع مع مجلد النسخ
      في أي اتجاه. المفتاح جنب النسخة المشفرة يلغي فايدة التشفير.
    #>
    param([string]$Path, [string]$AppRoot, [string]$BackupDir)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw ("مجلد المفاتيح مطلوب. اختار مكان بره مجلد البرنامج وبره مجلد النسخ، مثل " + (Get-DefaultKeyDirectory) + ".")
    }
    if (Test-PathInsideAppRoot -Path $Path -AppRoot $AppRoot) {
        throw "مجلد المفاتيح ممنوع يكون جوه مجلد البرنامج — لو البرنامج اتمسح أو اتعاد تنصيبه، المفاتيح هتضيع معاه. اختار مكان تاني."
    }
    if (-not $BackupDir) { $BackupDir = Get-BackupDirectory }
    if (Test-PathOverlap -A $Path -B $BackupDir) {
        throw "مجلد المفاتيح ممنوع يكون جوه مجلد النسخ، ومجلد النسخ ممنوع يكون جوه مجلد المفاتيح — المفتاح جنب النسخة يلغي فايدة التشفير. اختار مكان تاني."
    }
    return (Normalize-BackupPath $Path)
}

function Initialize-KeyDirectory {
    <# ينشئ مجلد المفاتيح ويتأكد من الكتابة، بنفس أسلوب مجلد النسخ. #>
    param([string]$Path, [string]$BackupDir)
    $full = Assert-KeyPathAllowed -Path $Path -BackupDir $BackupDir
    $message = "معرفتش أعمل مجلد المفاتيح في " + $full + ". اختار مجلد تاني تقدر تكتب فيه."
    if (-not (Test-Path -LiteralPath $full -PathType Container)) {
        try { New-Item -ItemType Directory -Force -Path $full | Out-Null } catch { throw $message }
    }
    if (-not (Test-Path -LiteralPath $full -PathType Container)) { throw $message }
    $probe = Join-Path $full (".write-test-" + [guid]::NewGuid().ToString("N"))
    try {
        Set-Content -LiteralPath $probe -Value "x" -Encoding ASCII -ErrorAction Stop
        Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
    } catch {
        throw $message
    }
    return $full
}

function Set-KeyDirectory {
    <# يحفظ مجلد المفاتيح في إعدادات الأداة بعد التحقق. #>
    param([string]$Path, [string]$BackupDir)
    $full = Initialize-KeyDirectory -Path $Path -BackupDir $BackupDir
    $config = Get-ToolkitConfig
    $config.KeyDir = $full
    Save-ToolkitConfig -Config $config
    Write-ToolkitLog ("مجلد مفاتيح النسخ: " + $full)
    return $full
}

function Get-KeyDirectory {
    <#
      مجلد المفاتيح المحفوظ. أي قيمة محفوظة جوه مجلد البرنامج أو متقاطعة مع
      مجلد النسخ تُتجاهل ويُستخدم الافتراضي المستقل.
    #>
    $config = Get-ToolkitConfig
    $configured = $config.KeyDir
    if (-not [string]::IsNullOrWhiteSpace($configured)) {
        $backupDir = Get-BackupDirectory
        $bad = (Test-PathInsideAppRoot -Path $configured) -or (Test-PathOverlap -A $configured -B $backupDir)
        if ($bad) {
            Write-ToolkitLog ("مجلد مفاتيح محفوظ غير صالح (داخل البرنامج أو متقاطع مع النسخ) رُفض واستُبدل بالافتراضي: " + $configured) "WARN"
        } else {
            return (Normalize-BackupPath $configured)
        }
    }
    return (Get-DefaultKeyDirectory)
}

function Get-BackupKeyFilePath {
    <# ملف مفتاح واحد لكل شركة، جنب النسخ. #>
    param([Parameter(Mandatory = $true)][string]$Directory, [Parameter(Mandatory = $true)][string]$Company)
    $safe = ConvertTo-BackupFileSafeName -Name $Company
    return (Join-Path $Directory ("مفتاح-" + $safe + ".txt"))
}

function Get-BackupRecordFileName {
    <#
      اسم ملف النسخة من سطر سجل: "التاريخ | الملف | المفتاح: ...".
      المقارنة على الاسم المستخرج بالتساوي التام، لا مطابقة جزئية: مع
      backup1.dump وbackup10.dump المطابقة الجزئية تحذف سجل النسخة التانية.
    #>
    param([string]$Line)
    if ([string]::IsNullOrWhiteSpace($Line)) { return "" }
    $parts = $Line.Split("|")
    if ($parts.Count -lt 3) { return "" }
    return $parts[1].Trim()
}

function Write-BackupKeyFile {
    <#
      يكتب (أو يحدّث) ملف مفتاح الشركة في مجلد المفاتيح المستقل:
      اسم الشركة، تاريخ النسخة، اسم الملف، المفتاح، وتحذير الحفظ.
      ملف واحد لكل شركة، وسجل النسخ جواه بيتحدّث بدل ما يتعمل ملف تاني.
      لو المفتاح اتغيّر، المفتاح القديم يفضل في السجل فتفتح النسخ القديمة.
      لا يُكتب المفتاح في أي لوج.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Directory,
        [Parameter(Mandatory = $true)][string]$Company,
        [Parameter(Mandatory = $true)][string]$BackupFile,
        [Parameter(Mandatory = $true)][string]$Key
    )
    $full = Initialize-KeyDirectory -Path $Directory
    $path = Get-BackupKeyFilePath -Directory $full -Company $Company
    $stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm")
    $fileName = Split-Path -Leaf $BackupFile

    $history = @()
    $hadRotationNotice = $false
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        try { $hadRotationNotice = ((Get-Content -LiteralPath $path -Raw -Encoding UTF8) -match 'المفتاح اتغيّر') } catch { }
        $inside = $false
        foreach ($line in (Get-Content -LiteralPath $path -Encoding UTF8)) {
            if ($line -match '^سجل النسخ') { $inside = $true; continue }
            if ($inside) {
                if ([string]::IsNullOrWhiteSpace($line)) { break }
                $history += $line.Trim()
            }
        }
    }
    # تحذير التدوير: مفتاح جديد فوق سجل فيه مفتاح قديم
    $previousKeys = @()
    foreach ($entry in $history) {
        if ($entry -match 'المفتاح:\s*(.+)$') { $previousKeys += $Matches[1].Trim() }
    }
    $previousKeys = @($previousKeys | Select-Object -Unique)
    $rotated = ($previousKeys.Count -gt 0) -and -not ($previousKeys -contains $Key)
    $record = $stamp + " | " + $fileName + " | المفتاح: " + $Key
    # مقارنة تامة على اسم الملف المستخرج، لا مطابقة جزئية
    $history = @($record) + @($history | Where-Object { (Get-BackupRecordFileName $_) -ne $fileName })

    # لا يُحذف سجل مفتاح أبدًا: نسخة على فلاشة أو قرص مفصول لا تظهر في مجلد
    # النسخ، وحذف سجلها يجعلها غير قابلة للاستعادة إلى الأبد. السجل يكبر
    # بسطر لكل نسخة (~٦٠ بايت) — رخيص جدًا مقابل نسخة ما تتفتحش.
    $archivePath = $path + ".archive.txt"
    # كل سطر مدمج داخل أقواس: في PowerShell الفاصلة تربط أضعف من +،
    # فـ"نص" + $x, "" تُنتج سطرًا واحدًا بدل مصفوفة أسطر.
    $lines = @(
        ("اسم الشركة: " + $Company),
        "",
        "النسخة الأحدث:",
        ("تاريخ النسخة: " + $stamp),
        ("ملف النسخة: " + $fileName),
        ("مفتاح التشفير: " + $Key),
        "",
        "سجل النسخ:"
    ) + $history + @(
        "",
        "من غير المفتاح ده، النسخة دي مش بتتفتح. احفظه بره الجهاز."
    )
    if (Test-Path -LiteralPath $archivePath -PathType Leaf) {
        $lines += @("", "سجلات قديمة مؤرشفة (مفاتيح نسخ قديمة): " + $archivePath)
    }
    if ($rotated -or $hadRotationNotice) {
        $lines += @("", "تنبيه: المفتاح اتغيّر — النسخ القديمة لسه محتاجة المفتاح القديم، وهو محفوظ في السجل فوق.")
        Write-ToolkitLog "المفتاح اتغيّر — النسخ القديمة لسه محتاجة المفتاح القديم." "WARN"
    }
    # ملف المفتاح: كتابة ذرّية + قراءة تحقق (فقدانه = فقدان كل النسخ)
    $null = Write-FileAtomic -Path $path -Text ($lines -join "`r`n") -Verify {
        param($text)
        $text.Contains($Key) -and $text.Contains($Company)
    }
    Write-ToolkitLog ("ملف مفتاح الشركة: " + $path)
    return $path
}

function Get-BackupKeyRecordsForFile {
    <#
      كل سجلات المفتاح التي تخص ملف نسخة معيّن — من ملف المفتاح الحالي
      ومن الأرشيف معًا، مع اسم الملف اللي لقينا فيه السجل.
    #>
    param([Parameter(Mandatory = $true)][string]$File)
    $name = Split-Path -Leaf $File
    if ([string]::IsNullOrWhiteSpace($name)) { return @() }
    $records = @()
    # نقرأ المجلدات مباشرة بدل الاعتماد على فلترة أسماء: اسم الملف العربي
    # قد يختلف تطبيعه بين أنظمة الملفات، والفلترة بالاسم داخل PowerShell
    # تعطي نفس النتيجة على كل الأنظمة.
    $candidates = @()
    foreach ($dir in @((Split-Path -Parent $File), (Get-KeyDirectory))) {
        if (-not $dir) { continue }
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
        try {
            $candidates += @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "*.txt" } | ForEach-Object { $_.FullName })
        } catch { }
    }
    foreach ($candidate in @($candidates)) {
        if (Test-Path -LiteralPath ($candidate + ".archive.txt") -PathType Leaf) { $candidates += ($candidate + ".archive.txt") }
    }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    foreach ($recordPath in @($candidates | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $recordPath -PathType Leaf)) { continue }
        try {
            $lines = [System.IO.File]::ReadAllLines($recordPath, $utf8)
        } catch { continue }
        foreach ($line in $lines) {
            if ((Get-BackupRecordFileName $line) -ne $name) { continue }
            if ($line -match 'المفتاح:\s*(.+)$') {
                $records += [pscustomobject]@{ Key = $Matches[1].Trim(); Record = $recordPath }
            }
        }
    }
    return $records
}

function Find-BackupKeyFile {
    <#
      ملفات المفتاح الخاصة بنسخة: في مجلد المفاتيح أولًا، وكمان جنب النسخة
      (نسخ قديمة اتعملت قبل ما نفصل المجلدين).
    #>
    param([Parameter(Mandatory = $true)][string]$File)
    $found = @()
    try {
        $keyDir = Get-KeyDirectory
        if (Test-Path -LiteralPath $keyDir -PathType Container) {
            # فلترة بالاسم لا بفلتر نظام الملفات: الفلتر بمقارنة Unicode قد لا
            # يطابق الاسم العربي على لينكس ويطابق على ويندوز — فيختفي السلوك
            # على جهاز ويبان على آخر.
            $found += @(Get-ChildItem -LiteralPath $keyDir -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "مفتاح-*.txt" } | ForEach-Object { $_.FullName })
        }
    } catch { }
    $dir = Split-Path -Parent $File
    if ($dir -and (Test-Path -LiteralPath $dir -PathType Container)) {
        $found += @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like "مفتاح-*.txt" } | ForEach-Object { $_.FullName })
    }
    return @($found | Select-Object -Unique)
}

function Get-BackupKeyRecordPath {
    <# مسار ملاحظة المفتاح خارج مجلد البرنامج (سطح المكتب أو المستندات) #>
    if (-not (Get-Command Get-BackupKeyNotePath -ErrorAction SilentlyContinue)) { return "" }
    try { return (Get-BackupKeyNotePath) } catch { return "" }
}

function Resolve-BackupKeySource {
    <#
      من أين يأتي مفتاح النسخ؟ نفس ترتيب crypto.load_keys: مفتاح في .env،
      وإلا ملف مفتاح عبر BACKUP_ENCRYPTION_KEY_FILE. القارئ الوحيد للمفتاح
      في بايثون يعرف المصدرين، فلازم مسار PowerShell يعرفهما كذلك.
    #>
    $values = @{}
    try { $values = Read-EnvFile -Path (Get-EnvFilePath) } catch { }
    $key = ""
    if ($values.Contains("BACKUP_ENCRYPTION_KEY")) { $key = [string]$values["BACKUP_ENCRYPTION_KEY"] }
    if (-not [string]::IsNullOrWhiteSpace($key)) {
        return [pscustomobject]@{ Key = $key.Trim(); Source = "env"; KeyFilePath = "" }
    }
    $keyFile = ""
    if ($values.Contains("BACKUP_ENCRYPTION_KEY_FILE")) { $keyFile = [string]$values["BACKUP_ENCRYPTION_KEY_FILE"] }
    if ([string]::IsNullOrWhiteSpace($keyFile)) { return $null }
    $keyFile = $keyFile.Trim()
    if (-not [System.IO.Path]::IsPathRooted($keyFile)) {
        $keyFile = Join-Path (Get-AppRoot) $keyFile
    }
    $keyFile = [System.IO.Path]::GetFullPath($keyFile)
    # ملف المفتاح داخل مجلد البرنامج: النسخة تُرفض قبل أخذها، برسالة تقول أين تنقله.
    # استثناء: مكانه الافتراضي — وهو مكانان:
    #   keys\backup_encryption.key         (ما كانت الأداة تفترضه، وحزمة العميل
    #                                       تُسلَّم بمفتاحها هناك)
    #   backend\keys\backup_encryption.key (الافتراضي الحقيقي للباك إند: BASE_DIR
    #                                       هو مجلد backend، و crypto.key_file_path
    #                                       بيبني عليه، و record_key_file_in_env
    #                                       بيكتب المسار ده في .env)
    # بدون المكان التاني، أي تثبيت مفتاحه جاي من ملف في مكانه الافتراضي كان
    # بيترفض ظلم، والنسخة ما كانتش تتعمل أصلًا.
    $defaultKeyDirs = @(
        [System.IO.Path]::GetFullPath((Join-Path (Get-AppRoot) "keys")),
        [System.IO.Path]::GetFullPath((Join-Path (Join-Path (Get-AppRoot) "backend") "keys"))
    )
    $isDefaultKeyLocation = $false
    try {
        $fullKeyFile = [System.IO.Path]::GetFullPath($keyFile)
        foreach ($defaultKeyDir in $defaultKeyDirs) {
            $prefix = $defaultKeyDir + [System.IO.Path]::DirectorySeparatorChar
            if ($fullKeyFile.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                $isDefaultKeyLocation = $true
                break
            }
        }
    } catch { $isDefaultKeyLocation = $false }
    if ((Test-PathInsideAppRoot -Path $keyFile) -and -not $isDefaultKeyLocation) {
        throw ("ملف مفتاح النسخ داخل مجلد البرنامج: " + $keyFile + " — انقل الملف إلى مكان خارج مجلد البرنامج (مثل المستندات أو فلاشة) واضبط BACKUP_ENCRYPTION_KEY_FILE على المسار الجديد، ثم أعد المحاولة. النسخة المشفرة بمفتاح داخل مجلد البرنامج تُفقد مع إعادة تثبيت البرنامج.")
    }
    if (-not (Test-Path -LiteralPath $keyFile -PathType Leaf)) {
        throw ("ملف مفتاح النسخ غير موجود: " + $keyFile + " — اضبط BACKUP_ENCRYPTION_KEY_FILE على المسار الصحيح، أو ضع المفتاح في .env.")
    }
    try {
        $key = (Get-Content -LiteralPath $keyFile -Raw -Encoding UTF8).Trim()
    } catch {
        throw ("تعذّرت قراءة ملف مفتاح النسخ: " + $keyFile + " — راجع صلاحيات الملف أو ضع المفتاح في .env.")
    }
    if ([string]::IsNullOrWhiteSpace($key)) {
        throw ("ملف مفتاح النسخ فارغ: " + $keyFile + " — ضع فيه المفتاح أو استخدم BACKUP_ENCRYPTION_KEY في .env.")
    }
    return [pscustomobject]@{ Key = $key; Source = "file"; KeyFilePath = $keyFile }
}

function Test-PathInsideBackupDir {
    <# هل المسار جوه مجلد النسخ؟ مفتاح ونسخ في مكان واحد = تشفير بلا معنى #>
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    try {
        $backupDir = Get-BackupDirectory
        if ([string]::IsNullOrWhiteSpace($backupDir)) { return $false }
        $target = ([System.IO.Path]::GetFullPath($Path)).ToLowerInvariant()
        $root = ([System.IO.Path]::GetFullPath($backupDir)).TrimEnd("\", "/").ToLowerInvariant()
        if ($target -eq $root) { return $true }
        foreach ($separator in @("\", "/")) {
            if ($target.StartsWith($root + $separator)) { return $true }
        }
    } catch { }
    return $false
}

function Test-BackupKeyRecordedOutsideApp {
    <#
      هل المفتاح محفوظ في مكان خارج مجلد البرنامج؟
      السجل المعتمد هو ملف المفاتيح المقفول، لا ملاحظة سطح المكتب.
    #>
    param([Parameter(Mandatory = $true)][string]$Key)
    try {
        $keyDir = Get-KeyDirectory
        if ($keyDir -and (Test-Path -LiteralPath $keyDir -PathType Container) -and -not (Test-PathInsideAppRoot -Path $keyDir)) {
            foreach ($candidate in @(Get-ChildItem -LiteralPath $keyDir -File -ErrorAction SilentlyContinue)) {
                try {
                    if ((Get-Content -LiteralPath $candidate.FullName -Raw -Encoding UTF8).Contains($Key)) { return $true }
                } catch { }
            }
        }
    } catch { }
    $notePath = Get-BackupKeyRecordPath
    if ($notePath -and (Test-Path -LiteralPath $notePath -PathType Leaf) -and -not (Test-BackupKeyNoteInsideApp -Path $notePath) -and -not (Test-PathInsideBackupDir -Path $notePath)) {
        try {
            if ((Get-Content -LiteralPath $notePath -Raw -Encoding UTF8).Contains($Key)) { return $true }
        } catch { }
    }
    return $false
}

function Save-BackupKeyToLockedFile {
    <# يكتب المفتاح في ملف مقفول داخل مجلد المفاتيح المستقل #>
    param([Parameter(Mandatory = $true)][string]$Key, [string]$Path)
    if (-not $Path) {
        $keyDir = Get-KeyDirectory
        $null = Initialize-KeyDirectory -Path $keyDir
        $Path = Join-Path $keyDir "backup_encryption.key"
    }
    $null = Write-FileAtomic -Path $Path -Text $Key -Verify {
        param($text)
        $text.Trim().Length -ge 16
    }
    try { Protect-SecretFile -Path $Path } catch { }
    return $Path
}

function Assert-BackupKeyStoredOutsideApp {
    <#
      أول نسخة مشفرة تكتب ملاحظة المفتاح بنفسها — أيًّا كان مصدر المفتاح
      (.env أو ملف مفتاح)، والملاحظة تذكر المصدر ومسار الملف.
      ولو مفيش مكان آمن تُكتب فيه، النسخة تُرفض.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Key,
        [string]$Source = "env",
        [string]$KeyFilePath = "",
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if (Test-BackupKeyRecordedOutsideApp -Key $Key) { return $true }
    $notePath = Get-BackupKeyRecordPath
    if (-not $notePath) {
        throw "مفتاح النسخ مش محفوظ خارج مجلد البرنامج، ومفيش مسار ملاحظة معروف. احفظ المفتاح في ملف نصي في المستندات أو على سطح المكتب (أو على فلاشة) قبل أخذ النسخة، ثم أعد المحاولة."
    }
    # المفتاح الكامل في ملف مقفول، والملاحظة تذكير من غيره
    $lockedKeyPath = ""
    try { $lockedKeyPath = Save-BackupKeyToLockedFile -Key $Key } catch { $lockedKeyPath = "" }
    if (Test-PathInsideBackupDir -Path $notePath) {
        throw ("مسار ملاحظة المفتاح جوه مجلد النسخ: " + $notePath + " — المفتاح والنسخ في مكان واحد معناها تشفير بلا معنى. انقل مجلد المفاتيح أو الملاحظة بره مجلد النسخ، ثم أعد المحاولة.")
    }
    if (-not (Get-Command Save-BackupKeyNote -ErrorAction SilentlyContinue)) {
        throw ("مفتاح النسخ مش محفوظ خارج مجلد البرنامج. احفظ المفتاح يدويًا في ملف نصي على سطح المكتب أو المستندات، ثم أعد المحاولة: " + $notePath)
    }
    # ملاحظة قديمة بمفتاح تاني (إعادة تثبيت بمفتاح جديد): لا نكتب فوقها
    if (Test-Path -LiteralPath $notePath -PathType Leaf) {
        $existing = ""
        try { $existing = Get-Content -LiteralPath $notePath -Raw -Encoding UTF8 } catch { }
        if ($existing -and -not $existing.Contains($Key)) {
            $suffix = $Key.Substring(0, [math]::Min(6, $Key.Length))
            $notePath = [System.IO.Path]::Combine([System.IO.Path]::GetDirectoryName($notePath), ("مفتاح النسخ الاحتياطي - Admrail (" + $suffix + ").txt"))
        }
    }
    try {
        $saved = Save-BackupKeyNote -Key $Key -Path $notePath -KeyFilePath $lockedKeyPath
    } catch {
        throw ("تعذّر حفظ ملاحظة مفتاح النسخ في: " + $notePath + " — احفظ المفتاح يدويًا في ملف نصي في هذا المكان (أو على فلاشة) قبل أخذ النسخة. السبب: " + $_.Exception.Message)
    }
    if (-not $saved -or -not (Test-Path -LiteralPath $saved -PathType Leaf) -or (Test-BackupKeyNoteInsideApp -Path $saved)) {
        throw ("ملاحظة المفتاح لم تُحفظ خارج مجلد البرنامج. احفظ المفتاح يدويًا في: " + $notePath)
    }
    # المصدر مكتوب في الملاحظة: مفتاح من ملف = مسار الملف مذكور صراحةً
    try {
        $sourceLine = if ($Source -eq "file") {
            "مصدر المفتاح: ملف مفتاح النسخ — " + $KeyFilePath
        } else {
            "مصدر المفتاح: BACKUP_ENCRYPTION_KEY في ملف الإعداد .env"
        }
        $noteLines = @(Get-Content -LiteralPath $saved -Encoding UTF8)
        $noteLines += $sourceLine
        if ($Source -eq "file") {
            $noteLines += "لو الملف ده على نفس الجهاز، خد نسخة منه على فلاشة أو مكان تاني."
        }
        $null = Write-FileAtomic -Path $saved -Text ($noteLines -join "`r`n") -Verify {
            param($text)
            $text.Contains($sourceLine)
        }
        Protect-SecretFile -Path $saved
    } catch { }
    Say ("حُفظت ملاحظة مفتاح النسخ في: " + $saved)
    if ($Source -eq "file") { Say ("المفتاح جاي من ملف: " + $KeyFilePath) }
    Say "خُد نسخة من الملف ده على فلاشة أو مكان تاني — بدونه النسخ المشفرة ما تتفتحش لو ضاع الجهاز."
    return $true
}

function Save-ErpFieldKeySnapshot {
    <#
      نسخة من مفتاح تشفير الحقول (الرقم القومي والحساب البنكي) مع المفاتيح
      التانية: بلا المفتاح ده البيانات ترجع والأرقام المشفرة تبقى غير قابلة للفك.
      المصادر بنفس ترتيب backend/core/encryption_key.py: متغيّر البيئة، ثم
      FIELD_ENCRYPTION_KEY_FILE، ثم field_encryption.key في مجلد النسخ.
    #>
    param([string]$KeyDirectory, [scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if (-not $KeyDirectory) { $KeyDirectory = Get-KeyDirectory }
    $result = [pscustomobject]@{ Saved = $false; Source = ""; Path = ""; Message = "" }

    $inline = ([string]$env:FIELD_ENCRYPTION_KEY).Trim()
    $keyFile = ([string]$env:FIELD_ENCRYPTION_KEY_FILE).Trim()
    $content = ""
    $source = ""
    if ($inline) {
        $content = $inline
        $source = "FIELD_ENCRYPTION_KEY"
    } elseif ($keyFile -and (Test-Path -LiteralPath $keyFile -PathType Leaf)) {
        $content = (Get-Content -LiteralPath $keyFile -Raw -Encoding UTF8).Trim()
        $source = ("ملف: " + $keyFile)
    } else {
        $candidate = Join-Path (Get-BackupDirectory) "field_encryption.key"
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $content = (Get-Content -LiteralPath $candidate -Raw -Encoding UTF8).Trim()
            $source = ("ملف: " + $candidate)
        }
    }
    if ([string]::IsNullOrWhiteSpace($content)) {
        $result.Message = "مفتاح تشفير الحقول غير موجود — النسخة دي لو استُعيدت على جهاز تاني، الأرقام القومية والحسابات البنكية مش هتتفك. اضبط FIELD_ENCRYPTION_KEY قبل النسخ الجاي."
        Write-ToolkitLog $result.Message "WARN"
        Say ("تنبيه: " + $result.Message)
        return $result
    }
    try {
        $null = Initialize-KeyDirectory -Path $KeyDirectory
        $target = Join-Path $KeyDirectory "field_encryption.key"
        $null = Write-FileAtomic -Path $target -Text $content -Verify {
            param($text)
            $text.Trim().Length -ge 16
        }
        try { Protect-SecretFile -Path $target } catch { }
        $result.Saved = $true
        $result.Source = $source
        $result.Path = $target
        $result.Message = ("نسخة من مفتاح الحقول محفوظة مع المفاتيح: " + $target)
        Say $result.Message
    } catch {
        $result.Message = ("تعذّر حفظ نسخة من مفتاح الحقول: " + $_.Exception.Message)
        Write-ToolkitLog $result.Message "WARN"
        Say ("تنبيه: " + $result.Message)
    }
    return $result
}

function Save-ErpBackupKeyRecord {
    <#
      سجل مفتاح النسخة في مجلد المفاتيح. الفشل هنا فشل النسخة لا تحذير:
      نسخة مش مسجّل مفتاحها بتبان ناجحة وتفشل يوم الاستعادة.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Company,
        [Parameter(Mandatory = $true)][string]$BackupFile,
        [Parameter(Mandatory = $true)][string]$Key,
        [scriptblock]$OnLine
    )
    try {
        $keyDir = Get-KeyDirectory
        return (Write-BackupKeyFile -Directory $keyDir -Company $Company -BackupFile $BackupFile -Key $Key)
    } catch {
        $message = ("النسخة اتعملت لكن سجل مفتاحها ما اتكتبش — النسخة دي مش معتمدة. " + $_.Exception.Message)
        Write-ToolkitLog $message "ERROR"
        if ($OnLine) { & $OnLine $message }
        throw $message
    }
}

function Move-OrphanBackup {
    <#
      نسخة مشفرة بلا سجل مفتاح = نسخة يتيمة: تتحرك لمجلد quarantine باسم
      واضح بدل ما تفضل في مجلد النسخ وتتحسب نسخة سليمة.
    #>
    param([Parameter(Mandatory = $true)][string]$Path, [string]$Destination)
    if (-not $Destination) { $Destination = Split-Path -Parent $Path }
    $quarantine = Join-Path $Destination "quarantine"
    if (-not (Test-Path -LiteralPath $quarantine -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $quarantine | Out-Null
    }
    $name = "orphan-" + (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + (Split-Path -Leaf $Path)
    $target = Join-Path $quarantine $name
    Move-Item -LiteralPath $Path -Destination $target -Force
    Write-ToolkitLog ("نسخة يتيمة اتنقلت إلى: " + $target) "WARN"
    return $target
}

function Get-ErpBackupHealth {
    <#
      حالة النسخ: آخر نسخة، عمرها بالساعات، وهل بقالها مدة طويلة.
      الحساب من الملفات نفسها لا من سجل، فأي نسخة قديمة تبان فورًا.
    #>
    param([string]$Directory, [int]$MaxAgeHours = 26)
    if (-not $Directory) { $Directory = Get-BackupDirectory }
    $result = [pscustomobject]@{
        Directory  = $Directory
        Count      = 0
        LastBackup = $null
        AgeHours   = $null
        Stale      = $true
        Message    = ""
    }
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
        $result.Message = ("مجلد النسخ غير موجود: " + $Directory)
        return $result
    }
    $files = @(Get-ChildItem -LiteralPath $Directory -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like "*.dump" -or $_.Name -like "*.zip" })
    $result.Count = $files.Count
    if ($files.Count -eq 0) {
        $result.Message = "مفيش أي نسخة احتياطية في المجلد — خُد نسخة الآن."
        return $result
    }
    $newest = $files | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    $age = ((Get-Date).ToUniversalTime() - $newest.LastWriteTimeUtc).TotalHours
    $result.LastBackup = $newest.FullName
    $result.AgeHours = [math]::Round($age, 1)
    if ($age -gt $MaxAgeHours) {
        $result.Stale = $true
        $result.Message = ("آخر نسخة عمرها " + [int]$age + " ساعة — أقدم من الحد (" + $MaxAgeHours + " ساعة). راجع المهمة المجدولة.")
    } else {
        $result.Stale = $false
        $result.Message = ("آخر نسخة عمرها " + [int]$age + " ساعة.")
    }
    return $result
}

function Get-ErpBackupScheduleScript {
    $root = Get-AppRoot
    foreach ($candidate in @((Join-Path $root "install-backup-scheduler.ps1"), (Join-Path (Split-Path -Parent $PSScriptRoot) "templates\install-backup-scheduler.ps1"))) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return ""
}

function Get-ErpBackupScheduleState {
    <# حالة المهمة المجدولة: مثبّتة؟ آخر تشغيل؟ آخر نتيجة؟ #>
    $state = [pscustomobject]@{ Supported = ($env:OS -eq "Windows_NT"); Installed = $false; LastRun = $null; LastResult = $null; NextRun = $null; Message = "" }
    if (-not $state.Supported) {
        $state.Message = "المهمة المجدولة على ويندوز فقط — النسخ التلقائي غير متاح على هذا النظام."
        return $state
    }
    $task = Get-ScheduledTask -TaskName "ERP-v3 Scheduled Backups" -ErrorAction SilentlyContinue
    if (-not $task) {
        $state.Message = "النسخة التلقائية مش مثبتة."
        return $state
    }
    $state.Installed = $true
    try {
        $info = Get-ScheduledTaskInfo -TaskName "ERP-v3 Scheduled Backups"
        $state.LastRun = $info.LastRunTime
        $state.LastResult = $info.LastTaskResult
        $state.NextRun = $info.NextRunTime
        if ($info.LastTaskResult -ne 0) {
            $state.Message = ("آخر تشغيل للنسخة التلقائية فشل (كود " + $info.LastTaskResult + ").")
        } else {
            $state.Message = ("النسخة التلقائية مثبتة — آخر تشغيل " + $info.LastRunTime + ".")
        }
    } catch {
        $state.Message = "النسخة التلقائية مثبتة — تعذّر قراءة حالة آخر تشغيل."
    }
    return $state
}

function Test-ErpBackupScheduleRegistered {
    <#
      هل المهمة المجدولة موجودة فعلًا بعد التسجيل؟
      «السكربت خرج بصفر» مش دليل: ممكن يفشل في التسجيل ويكمل. الفحص بيقرأ
      المهمة نفسها من Task Scheduler.
    #>
    param([string]$TaskName = "ERP-v3 Scheduled Backups")
    if ($env:OS -ne "Windows_NT") { return $false }
    if (-not (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue)) { return $false }
    try { return [bool](Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) } catch { return $false }
}

function Install-ErpBackupSchedule {
    <# تثبيت مهمة النسخ اليومية بموافقة العميل #>
    param([scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if ($env:OS -ne "Windows_NT") { return [pscustomobject]@{ Ok = $false; Message = "التثبيت على ويندوز فقط." } }
    $scriptPath = Get-ErpBackupScheduleScript
    if (-not $scriptPath) { return [pscustomobject]@{ Ok = $false; Message = "سكربت المهمة المجدولة غير موجود في الحزمة." } }
    $exe = "powershell.exe"
    try { $exe = (Get-Process -Id $PID).Path } catch { }
    $run = Invoke-Process -FilePath $exe -Arguments @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $scriptPath) -TimeoutSec 300
    # الأمر اليدوي بنفس السكربت: بيتطبع في الرسالة عشان المستخدم يسجّلها بنفسه
    $manual = "powershell -ExecutionPolicy Bypass -File """ + $scriptPath + """"
    if ($run.ExitCode -ne 0) {
        $message = ("فشل تثبيت المهمة: " + (($run.Error + " " + $run.Output).Trim()) + " — سجّلها بإيدك مرة واحدة بالأمر: " + $manual)
        Say $message
        return [pscustomobject]@{ Ok = $false; Message = $message }
    }
    # خروج بصفر مش دليل: لازم المهمة تكون موجودة في Task Scheduler
    if (-not (Test-ErpBackupScheduleRegistered)) {
        $message = ("المهمة المجدولة مش موجودة بعد التسجيل — النسخ التلقائي مش شغال. سجّلها بإيدك مرة واحدة بالأمر ده في PowerShell كمسؤول: " + $manual)
        Say $message
        return [pscustomobject]@{ Ok = $false; Message = $message }
    }
    Say "ثُبّتت مهمة فحص النسخ كل ساعة: بتنفّذ النسخة اليومية (٢:٠٠ ص افتراضيًا)، وبتعيد المحاولة بعد ساعة عند الفشل — تقدر تلغيها من الأداة في أي وقت."
    return [pscustomobject]@{ Ok = $true; Message = "تم تثبيت المهمة." }
}

function Uninstall-ErpBackupSchedule {
    param([scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if ($env:OS -ne "Windows_NT") { return [pscustomobject]@{ Ok = $false; Message = "الإلغاء على ويندوز فقط." } }
    try {
        Unregister-ScheduledTask -TaskName "ERP-v3 Scheduled Backups" -Confirm:$false -ErrorAction Stop
        Say "أُلغيت مهمة النسخ التلقائي."
        return [pscustomobject]@{ Ok = $true; Message = "أُلغيت." }
    } catch {
        return [pscustomobject]@{ Ok = $false; Message = ("تعذّر إلغاء المهمة: " + $_.Exception.Message) }
    }
}

function Remove-StalePrivateTempDirs {
    <#
      تنظيف بقايا المجلدات المؤقتة الخاصة بعد kill أو انقطاع كهربا.

      الشرط مزدوج: اسم بالبادئة اللي إحنا بنكتبها بالظبط، وسنّ أقدم من 24 ساعة.
      أي مجلد حديث بيتساب — ممكن يكون نسخة شغالة دلوقتي، وحذفه يكسر نسخة جارية.
      الفشل هنا تحذير في السجل فقط: التنضيف مش سبب لإفشال نسخة.
    #>
    param([int]$Hours = 24, [string]$TempRoot)

    if (-not $TempRoot) { $TempRoot = [System.IO.Path]::GetTempPath() }
    if (-not (Test-Path -LiteralPath $TempRoot -PathType Container)) { return 0 }
    $cutoff = (Get-Date).AddHours(-1 * [math]::Abs($Hours))
    $removed = 0
    $candidates = @()
    try { $candidates = @(Get-ChildItem -LiteralPath $TempRoot -Directory -ErrorAction SilentlyContinue) } catch { return 0 }
    foreach ($dir in $candidates) {
        $name = $dir.Name
        if (-not ($name.StartsWith("erp-bak-") -or $name.StartsWith("erp-restore-"))) { continue }
        # نقطة إعادة تحليل (junction) باسم من عندنا بتشاور على مكان تاني:
        # Remove-Item -Recurse كان ممكن يمشي على الهدف ويحذف ملفات مش بتاعتنا.
        if ($dir.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { continue }
        try {
            if ($dir.LastWriteTime -gt $cutoff) { continue }
            Remove-Item -LiteralPath $dir.FullName -Recurse -Force -ErrorAction Stop
            $removed++
        } catch {
            Write-ToolkitLog ("تعذّر حذف مجلد مؤقت قديم: " + $dir.FullName + " — " + $_.Exception.Message) "WARN"
        }
    }
    if ($removed -gt 0) { Write-ToolkitLog ("تنضيف مؤقت: حُذف " + $removed + " مجلد قديم من " + $TempRoot) }
    return $removed
}

function New-PrivateTempDir {
    <#
      مجلد مؤقت خاص: اسم عشوائي + صلاحية للمالك وحده.

      %TEMP% المشترك بيسمح لأي حساب على الجهاز بقراءة محتواه، والاسم العشوائي
      لوحده مش حماية — أي حساب يقدر يعمل تعداد للمجلد ويقرا الملف الصريح قبل
      التشفير. هنا: مجلد جديد، وراثة الصلاحيات مقطوعة، وقاعدة واحدة للمالك
      (بالـSID مش بالاسم، عشان أسماء الحسابات المترجمة ما تختلفش بين نظامين).
      لو التأمين فشل، المجلد يتشال والنسخة ترفض تكمل: نسخة صريحة مكشوفة أسوأ
      من عدم وجود نسخة.
    #>
    param([string]$Prefix = "erp-bak-")

    $path = Join-Path ([System.IO.Path]::GetTempPath()) ($Prefix + [guid]::NewGuid().ToString("N"))
    $null = New-Item -ItemType Directory -Path $path -Force -ErrorAction Stop
    $onWindows = ($PSVersionTable.PSVersion.Major -lt 6) -or $IsWindows
    try {
        if ($onWindows) {
            $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
            $sid = $identity.User
            $acl = New-Object System.Security.AccessControl.DirectorySecurity
            # وراثة مقطوعة بلا قواعد موروثة: مفيش قاعدة بتفضل من %TEMP%
            $acl.SetAccessRuleProtection($true, $false)
            $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
                $sid,
                [System.Security.AccessControl.FileSystemRights]::FullControl,
                ([System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit),
                [System.Security.AccessControl.PropagationFlags]::None,
                [System.Security.AccessControl.AccessControlType]::Allow)
            $acl.AddAccessRule($rule)
            Set-Acl -LiteralPath $path -AclObject $acl -ErrorAction Stop
            # تحقق فعلي: ملف جوه المجلد بياخد نفس الصلاحية، ومفيش حساب تاني؟
            $probe = Join-Path $path "probe.tmp"
            Set-Content -LiteralPath $probe -Value "x" -Encoding ASCII -ErrorAction Stop
            $probeAcl = Get-Acl -LiteralPath $probe
            Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
            $others = @()
            foreach ($ace in $probeAcl.Access) {
                if ($ace.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) { continue }
                $aceSid = $null
                try { $aceSid = $ace.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value } catch { $aceSid = $null }
                if ($aceSid -eq $sid.Value) { continue }
                $others += ($ace.IdentityReference.Value + " [" + $aceSid + "]")
            }
            if ($others.Count -gt 0) {
                throw ("صلاحيات المجلد المؤقت مش مقفولة: " + ($others -join ", "))
            }
        } else {
            & chmod 700 $path
            if ($LASTEXITCODE -ne 0) { throw "chmod 700 فشل على المجلد المؤقت." }
        }
    } catch {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue }
        throw ("تعذّر تأمين مجلد مؤقت خاص: " + $_.Exception.Message)
    }
    Write-ToolkitLog ("مجلد مؤقت خاص: " + $path)
    return $path
}

function New-ErpBackup {
    <#
      نسخة مشفرة لقاعدة بيانات فقط (بلا مرفقات — حزمة ٥٤). تُعيد مسار
      الملف المشفر. لا تُحذف أي بيانات: النسخة تُؤخذ قبل العمليات
      الخطرة فقط كشبكة أمان، والحزمة الكاملة من داخل البرنامج.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [string]$Destination,
        [string]$Company,
        [scriptblock]$OnLine
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.pg_dump) { throw "أداة pg_dump غير موجودة — ثبّت PostgreSQL 19 كاملًا." }
    if ([string]::IsNullOrEmpty($script:PgAdminPassword)) { throw "كلمة سر مدير PostgreSQL مطلوبة لأخذ نسخة احتياطية." }
    if (-not $Destination) { $Destination = Get-BackupDirectory }
    # لا تُكتب نسخة داخل مجلد البرنامج في أي حال، والمجلد يُنشأ ويتحقق من الكتابة
    $Destination = Initialize-BackupDirectory -Path $Destination
    # بقايا kill/انقطاع كهربا: تنضيف مجلداتنا المؤقتة الأقدم من 24 ساعة قبل البدء
    try { $null = Remove-StalePrivateTempDirs } catch { Write-ToolkitLog ("تعذّر تنضيف المجلدات المؤقتة القديمة: " + $_.Exception.Message) "WARN" }
    # المفتاح لازم يكون محفوظ خارج مجلد البرنامج قبل أي نسخة مشفرة،
    # من أي مصدر جاء (.env أو ملف مفتاح).
    $guardSource = Resolve-BackupKeySource
    if (-not $guardSource) {
        throw "مفتاح النسخ الاحتياطي غير مضبوط — بلا مفتاح لا تُفتح النسخة. اضبط BACKUP_ENCRYPTION_KEY أو BACKUP_ENCRYPTION_KEY_FILE، أو نفّذ «الإعداد الأول»."
    }
    $null = Assert-BackupKeyStoredOutsideApp -Key $guardSource.Key -Source $guardSource.Source -KeyFilePath $guardSource.KeyFilePath -OnLine $OnLine
    # تحقق فعلي قبل pg_dump: المفتاح محفوظ في ملف موجود ومقروء ومطابق للمفتاح اللي هيشفّر.
    # النداء مش إلزامي: وحدة ملاحظة المفتاح ممكن تكون مش محمّلة (تشغيل الوحدة لوحدها).
    if (Get-Command Assert-BackupKeyCopyUsable -ErrorAction SilentlyContinue) {
        $null = Assert-BackupKeyCopyUsable -Key $guardSource.Key -OnLine $OnLine
    } else {
        # تخطي صامت لتحقق المفتاح = انحدار تغليف مخفي. لازم يبان.
        $skipMsg = "تحذير: وحدة ملاحظة المفتاح (Admrail-BackupKeyNote.ps1) مش محمّلة — تحقق وجود نسخة المفتاح اتخطى في النسخة دي."
        Write-ToolkitLog $skipMsg "WARN"
        if ($OnLine) { & $OnLine $skipMsg }
    }
    # مفتاح تشفير الحقول بيتحفظ مع المفاتيح، وتحذير صريح لو مش موجود
    $null = Save-ErpFieldKeySnapshot -OnLine $OnLine
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    # النسخة غير المشفرة في مجلد مؤقت خاص: صلاحية للمالك وحده، مش اسم عشوائي بس.
    # المجلد جوه try: أي استثناء بين إنشائه وأول سطر في الجسم مايسيبش مجلد ورا
    $plainDir = $null
    $plain = $null
    $env = @{ PGPASSWORD = $script:PgAdminPassword; PGCLIENTENCODING = "UTF8" }
    try {
        $plainDir = New-PrivateTempDir -Prefix "erp-bak-"
        $plain = Join-Path $plainDir ("dump-" + [guid]::NewGuid().ToString("N") + ".dump")
        $encrypted = Join-Path $Destination ("erp-v3-$Database-$stamp.dump")
        $dbOnlyNote = "تنبيه: نسخة الأداة قاعدة بيانات فقط — المرفقات والترخيص ليست داخلها. الحزمة الكاملة من شاشة النسخ الاحتياطي في البرنامج."
        Write-ToolkitLog $dbOnlyNote "WARN"
        if ($OnLine) { & $OnLine $dbOnlyNote }
        if ($OnLine) { & $OnLine "أخذ نسخة من القاعدة $Database ..." }
        $dump = Invoke-Process -FilePath $tools.pg_dump -Arguments @(
            "-w", "-Fc", "--no-owner", "--no-privileges",
            "-h", $script:PgHost, "-p", [string]$script:PgPort,
            "-U", $script:PgAdminUser, "-d", $Database,
            "-f", $plain
        ) -Environment $env -TimeoutSec 3600
        if ($dump.ExitCode -ne 0) { throw ("فشل pg_dump: " + ($dump.Error + " " + $dump.Output).Trim()) }
        if (-not (Test-Path -LiteralPath $plain -PathType Leaf)) { throw "لم يُنتج pg_dump ملفًا." }

        $check = Invoke-Process -FilePath $tools.pg_restore -Arguments @("-l", $plain) -Environment $env -TimeoutSec 600
        if ($check.ExitCode -ne 0) { throw "ملف النسخة غير سليم (فشل فحص الفهرس)." }

        if ($OnLine) { & $OnLine "تشفير النسخة ..." }
        $null = Invoke-ErpBackupHelper -Arguments @("encrypt", $plain, $encrypted) -TimeoutSec 1800
        # النسخة الصريحة تُحذف فورًا بعد التشفير، قبل أي خطوة تانية
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
        $null = Invoke-ErpBackupHelper -Arguments @("verify", $encrypted) -TimeoutSec 1800
        $size = (Get-Item -LiteralPath $encrypted).Length
        if ($size -lt 1024) { throw "النسخة المشفرة أصغر من المتوقع — لم تُعتمد." }
        Write-ToolkitLog ("نسخة احتياطية مشفرة (قاعدة فقط، بلا مرفقات): {0} ({1} بايت)" -f $encrypted, $size)
        if ($OnLine) { & $OnLine ("تم (قاعدة فقط، بلا مرفقات): " + $encrypted + "  (" + (Format-FileSize $size) + ")") }

        # ملف مفتاح الشركة جنب النسخة: المفتاح اللي بيفتحها، بدون ما يدوّر في .env قديم
        $backupKey = ""
        try {
            $resolved = Resolve-BackupKeySource
            if ($resolved) { $backupKey = [string]$resolved.Key }
        } catch { }
        if (-not [string]::IsNullOrWhiteSpace($backupKey)) {
            $companyName = Get-BackupCompanyName -Company $Company -Database $Database
            # فشل تسجيل المفتاح = فشل النسخة: نسخة بلا سجل مفتاح تبدو ناجحة
            # وتفشل يوم الاستعادة — الفشل الظاهر أرحم من النجاح الكاذب.
            try {
                $keyPath = Save-ErpBackupKeyRecord -Company $companyName -BackupFile $encrypted -Key $backupKey.Trim() -OnLine $OnLine
            } catch {
                # فشل السجل: الملف المشفر يتنقل لـquarantine بدل ما يفضل يتيم
                $orphan = ""
                try { $orphan = Move-OrphanBackup -Path $encrypted -Destination $Destination } catch { }
                $where = if ($orphan) { (" اتنقلت النسخة إلى: " + $orphan) } else { " وتنظيفها فشل — احذف الملف يدويًا: " + $encrypted }
                throw ($_.Exception.Message + $where)
            }
            if ($OnLine) { & $OnLine ("النسخة في " + $Destination + ". المفتاح في " + (Get-KeyDirectory) + " — متحطهمش في نفس المكان.") }
            if ($OnLine) { & $OnLine ("ملف المفتاح: " + $keyPath) }
        } else {
            Write-ToolkitLog "لا يوجد BACKUP_ENCRYPTION_KEY في .env — لم يُكتب ملف مفتاح." "WARN"
        }
        return $encrypted
    } finally {
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
        if ($plainDir -and (Test-Path -LiteralPath $plainDir)) { Remove-Item -LiteralPath $plainDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Restore-ErpBackup {
    <#
      استعادة نسخة إلى قاعدة بيانات جديدة (لا تُلمس القاعدة الحالية).
      يرفض الاستعادة فوق قاعدة موجودة أو فوق قاعدة البرنامج الحالية.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [Parameter(Mandatory = $true)][string]$TargetDatabase,
        [string]$ActiveDatabase,
        [string]$BackupKey,
        [scriptblock]$OnLine
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.pg_restore) { throw "أداة pg_restore غير موجودة — ثبّت PostgreSQL 19 كاملًا." }
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "ملف النسخة غير موجود: $File" }
    if (-not (Test-PgName $TargetDatabase)) { throw "اسم قاعدة الاستعادة غير صالح." }
    if ($ActiveDatabase -and $TargetDatabase -eq $ActiveDatabase) {
        throw "لا يمكن الاستعادة فوق قاعدة البرنامج الحالية — اختر اسمًا جديدًا، ثم بدّل القاعدة من الأداة."
    }
    $existing = Invoke-Psql -Sql ("SELECT 1 FROM pg_database WHERE datname = " + (Quote-PgLiteral $TargetDatabase) + ";") -Quiet
    if (-not [string]::IsNullOrWhiteSpace($existing)) { throw "توجد قاعدة بيانات بالاسم $TargetDatabase — اختر اسمًا جديدًا." }

    # ملف النسخة الصريحة وقت الاستعادة في مجلد خاص كمان: نفس الخطر بالظبط،
    # والمجلد جوه try عشان أي استثناء مايسيبش مجلد ورا.
    $plainDir = $null
    $plain = $null
    $env = @{ PGPASSWORD = $script:PgAdminPassword; PGCLIENTENCODING = "UTF8" }
    try {
        $plainDir = New-PrivateTempDir -Prefix "erp-restore-"
        $plain = Join-Path $plainDir ("dump-" + [guid]::NewGuid().ToString("N") + ".dump")
        if ($OnLine) { & $OnLine "فك تشفير النسخة والتحقق منها ..." }
        if ([string]::IsNullOrWhiteSpace($BackupKey) -and -not (Test-BackupKeyForFile -File $File)) {
            # جملة واحدة تسمّي الملف المتوقع: ملف المفتاح المضبوط، وإلا الافتراضي
            $expectedKey = Join-Path (Get-BackupDirectory) "backup_encryption.key"
            $configured = ""
            try {
                $envValues = Read-EnvFile -Path (Get-EnvFilePath)
                if ($envValues.Contains("BACKUP_ENCRYPTION_KEY_FILE")) { $configured = ([string]$envValues["BACKUP_ENCRYPTION_KEY_FILE"]).Trim() }
            } catch { }
            if ($configured) {
                if (-not [System.IO.Path]::IsPathRooted($configured)) { $configured = Join-Path (Get-AppRoot) $configured }
                $expectedKey = [System.IO.Path]::GetFullPath($configured)
            }
            $expectedNote = Get-BackupKeyRecordPath
            $where = if ($expectedNote) { " أو ملاحظة المفتاح: " + $expectedNote } else { "" }
            throw ("مفتاح فك التشفير مش موجود — الملف المتوقع: " + $expectedKey + $where + " (أو الصق المفتاح القديم اللي حفظته وقت النسخة).")
        }
        $null = Invoke-ErpBackupHelper -Arguments @("decrypt", $File, $plain) -BackupKey $BackupKey -TimeoutSec 1800
        $check = Invoke-Process -FilePath $tools.pg_restore -Arguments @("-l", $plain) -Environment $env -TimeoutSec 600
        if ($check.ExitCode -ne 0) { throw "الملف ليس نسخة pg_dump صالحة." }

        # دور البرنامج من .env: القاعدة الجديدة تتعمل باسمه من الأول، وبعده
        # نصلّح ملكية الجداول اللي pg_restore بيسيبها لدور المدير.
        $appRole = ""
        $appPassword = ""
        try {
            $appParts = Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL" -Path (Get-EnvFilePath))
            $appRole = [string]$appParts.User
            $appPassword = [string]$appParts.Password
        } catch {
            throw ("تعذّر قراءة دور البرنامج من .env — بلا معرفة الدور لا يمكن ضمان صلاحيات القاعدة المستعادة: " + $_.Exception.Message)
        }
        if ([string]::IsNullOrWhiteSpace($appRole)) {
            throw "دور البرنامج (DATABASE_URL) غير مضبوط في .env — لا يمكن ضمان صلاحيات القاعدة المستعادة."
        }

        if ($OnLine) { & $OnLine "إنشاء قاعدة الاستعادة $TargetDatabase ..." }
        $owner = $appRole
        if ([string]::IsNullOrWhiteSpace($owner)) { $owner = $script:PgAdminUser }
        $null = New-PgDatabase -Name $TargetDatabase -Owner $owner

        if ($OnLine) { & $OnLine "استعادة البيانات ..." }
        $restore = Invoke-Process -FilePath $tools.pg_restore -Arguments @(
            "-w", "--no-owner", "--no-privileges", "--exit-on-error",
            "-h", $script:PgHost, "-p", [string]$script:PgPort,
            "-U", $script:PgAdminUser, "-d", $TargetDatabase, $plain
        ) -Environment $env -TimeoutSec 7200
        if ($restore.ExitCode -ne 0) {
            throw ("فشل pg_restore: " + ($restore.Error + " " + $restore.Output).Trim() + " — قاعدة الاستعادة تُركت كما هي للمراجعة.")
        }

        $probe = Invoke-Psql -Sql "SELECT to_regclass('public.django_migrations') IS NOT NULL;" -Database $TargetDatabase -Quiet
        if ($probe.Trim() -ne 't') { throw "قاعدة الاستعادة لا تحتوي مخطط البرنامج — لم تُعتمد." }

        # ملكية وصلاحيات دور البرنامج. pg_restore بيشتغل بدور المدير مع
        # --no-owner --no-privileges، فالجداول بترجع ملك الدور الإداري وبلا ACL:
        # دور البرنامج مالوش صلاحية عليها، والقاعدة تبقى مشلولة بعد كل استعادة
        # أو رجوع («permission denied for table django_migrations»).
        $null = Set-ErpDatabaseOwnership -Database $TargetDatabase -AppRole $appRole -OnLine $OnLine

        # فحص إلزامي بدور البرنامج نفسه قبل ما تتقال «نجحت» — المدير بيعدّي
        # دائمًا، والفحص اللي بيعدّي دائمًا هو اللي ساب القاعدة مشلولة في صمت.
        $access = Test-ErpDatabaseAppAccess -Database $TargetDatabase -AppRole $appRole -AppPassword $appPassword
        if (-not $access.Ok) {
            throw ("القاعدة المستعادة " + $TargetDatabase + " مش قابلة للاستخدام بدور البرنامج " + $appRole + ": " + $access.Detail + " — لم تُعتمد الاستعادة.")
        }
        if ($OnLine) { & $OnLine ("فحص الوصول بدور البرنامج: " + $access.Detail) }

        Write-ToolkitLog "استعادة ناجحة إلى قاعدة جديدة: $TargetDatabase من $File"
        if ($OnLine) { & $OnLine ("تمت الاستعادة إلى قاعدة: " + $TargetDatabase) }
        return $TargetDatabase
    } finally {
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
        if ($plainDir -and (Test-Path -LiteralPath $plainDir)) { Remove-Item -LiteralPath $plainDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Test-BackupKeyForFile {
    <#
      هل هذا المفتاح يفتح الملف؟ لا يرمي استثناء عند الفشل: يعيد $true/$false
      حتى نستطيع تجربة المفتاح الحالي أولًا ثم سؤال المستخدم.
    #>
    param([Parameter(Mandatory = $true)][string]$File, [string]$Key)
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "ملف النسخة غير موجود: $File" }
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» لمعرفة ما ينقص." }
    $script = Get-ErpBackupScript
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "ملف مساعد التشفير مفقود: $script" }
    $helperEnv = Get-ErpPythonEnvironment
    if (-not [string]::IsNullOrWhiteSpace($Key)) {
        $helperEnv["BACKUP_ENCRYPTION_KEY"] = $Key.Trim()
        $helperEnv.Remove("BACKUP_ENCRYPTION_KEY_PREVIOUS")
    }
    $result = Invoke-Process -FilePath $python -Arguments @($script, "verify", $File) -Environment $helperEnv -TimeoutSec 600
    return ($result.ExitCode -eq 0)
}

function Resolve-BackupKeyForFile {
    <#
      مفتاح فك التشفير الصحيح لملف نسخة.
      الحالة العادية: المفتاح الحالي في .env يفتح الملف، فلا سؤال.
      لو فشل (ويندوز وقع وأُعد الإعداد بمفتاح جديد) نسأل عن المفتاح القديم
      الذي حفظه المستخدم وقت أخذ النسخة.
      يعيد كائنًا: Key، Source (current|entered).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [scriptblock]$ReadKey,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text } }
    if (Test-BackupKeyForFile -File $File) {
        Say "المفتاح الحالي يفتح الملف."
        return [pscustomobject]@{ Key = ""; Source = "current" }
    }
    foreach ($record in @(Get-BackupKeyRecordsForFile -File $File)) {
        if (Test-BackupKeyForFile -File $File -Key $record.Key) {
            Say ("المفتاح لقيناه في: " + $record.Record)
            return [pscustomobject]@{ Key = $record.Key; Source = "record" }
        }
    }
    if (-not $ReadKey) {
        throw "ده ملف نسخة اتعمل بمفتاح تاني. المفتاح الحالي مش بيفتحه، ومفيش طريقة لسؤالك عن المفتاح هنا."
    }
    Say "ده ملف نسخة اتعمل بمفتاح تاني. الصق مفتاح التشفير اللي حفظته وقت ما عملت النسخة."
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        $entered = & $ReadKey "مفتاح التشفير"
        if ([string]::IsNullOrWhiteSpace($entered)) {
            throw "لم يُدخل مفتاح. الملف لم يُلمس، والنسخة زي ما هي."
        }
        if (Test-BackupKeyForFile -File $File -Key $entered) {
            Say "المفتاح صحيح، والملف يُفتح به."
            return [pscustomobject]@{ Key = $entered.Trim(); Source = "entered" }
        }
        Say "المفتاح مش بيشتغل مع الملف ده."
    }
    throw "المفتاح مش بيشتغل مع الملف ده. الملف لم يُلمس."
}

function Get-BackupFileList {
    param([string]$Directory)
    if (-not $Directory) { $Directory = Get-BackupDirectory }
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) { return @() }
    return @(Get-ChildItem -LiteralPath $Directory -File -Filter "*.dump" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        ForEach-Object {
            [pscustomobject]@{
                Name = $_.Name
                Path = $_.FullName
                Size = (Format-FileSize $_.Length)
                Date = $_.LastWriteTime.ToString("yyyy-MM-dd HH:mm")
            }
        })
}
