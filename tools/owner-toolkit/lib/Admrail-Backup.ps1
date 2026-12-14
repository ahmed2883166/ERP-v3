#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : النسخ الاحتياطي والاستعادة
# pg_dump -Fc ثم تشفير بمفتاح البرنامج نفسه (BACKUP_ENCRYPTION_KEY) عبر
# py/erp_backup.py — أي نسخة تأخذها الأداة تُستعاد من داخل البرنامج أيضًا.
# لا تُكتب أي نسخة غير مشفرة على القرص.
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
    $target = (Normalize-BackupPath $Path).ToLowerInvariant()
    $root = ([System.IO.Path]::GetFullPath($AppRoot)).TrimEnd("\").ToLowerInvariant()
    if ($target -eq $root) { return $true }
    return $target.StartsWith($root + "\")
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
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        $inside = $false
        foreach ($line in (Get-Content -LiteralPath $path -Encoding UTF8)) {
            if ($line -match '^سجل النسخ') { $inside = $true; continue }
            if ($inside) {
                if ([string]::IsNullOrWhiteSpace($line)) { break }
                $history += $line.Trim()
            }
        }
    }
    $record = $stamp + " | " + $fileName + " | المفتاح: " + $Key
    $history = @($record) + @($history | Where-Object { $_ -notmatch [regex]::Escape($fileName) })
    if ($history.Count -gt 100) { $history = $history[0..99] }

    $lines = @(
        "اسم الشركة: " + $Company,
        "",
        "النسخة الأحدث:",
        "تاريخ النسخة: " + $stamp,
        "ملف النسخة: " + $fileName,
        "مفتاح التشفير: " + $Key,
        "",
        "سجل النسخ:"
    ) + $history + @(
        "",
        "من غير المفتاح ده، النسخة دي مش بتتفتح. احفظه بره الجهاز."
    )
    Set-Content -LiteralPath $path -Value $lines -Encoding UTF8
    Write-ToolkitLog ("ملف مفتاح الشركة: " + $path)
    return $path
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
            $found += @(Get-ChildItem -LiteralPath $keyDir -File -Filter "مفتاح-*.txt" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
        }
    } catch { }
    $dir = Split-Path -Parent $File
    if ($dir -and (Test-Path -LiteralPath $dir -PathType Container)) {
        $found += @(Get-ChildItem -LiteralPath $dir -File -Filter "مفتاح-*.txt" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    }
    return @($found | Select-Object -Unique)
}

function New-ErpBackup {
    <#
      نسخة مشفرة لقاعدة بيانات. تُعيد مسار الملف المشفر.
      لا تُحذف أي بيانات: النسخة تُؤخذ قبل العمليات الخطرة فقط كشبكة أمان.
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
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $plain = Join-Path ([System.IO.Path]::GetTempPath()) ("erp-v3-$Database-$stamp.dump")
    $encrypted = Join-Path $Destination ("erp-v3-$Database-$stamp.dump")
    $env = @{ PGPASSWORD = $script:PgAdminPassword; PGCLIENTENCODING = "UTF8" }
    try {
        if ($OnLine) { & $OnLine "أخذ نسخة من القاعدة $Database ..." }
        $dump = Invoke-Process -FilePath $tools.pg_dump -Arguments @(
            "-Fc", "--no-owner", "--no-privileges",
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
        $null = Invoke-ErpBackupHelper -Arguments @("verify", $encrypted) -TimeoutSec 1800
        $size = (Get-Item -LiteralPath $encrypted).Length
        if ($size -lt 1024) { throw "النسخة المشفرة أصغر من المتوقع — لم تُعتمد." }
        Write-ToolkitLog ("نسخة احتياطية مشفرة: {0} ({1} بايت)" -f $encrypted, $size)
        if ($OnLine) { & $OnLine ("تم: " + $encrypted + "  (" + (Format-FileSize $size) + ")") }

        # ملف مفتاح الشركة جنب النسخة: المفتاح اللي بيفتحها، بدون ما يدوّر في .env قديم
        $backupKey = ""
        try {
            $envValues = Read-EnvFile -Path (Get-EnvFilePath)
            if ($envValues.Contains("BACKUP_ENCRYPTION_KEY")) { $backupKey = [string]$envValues["BACKUP_ENCRYPTION_KEY"] }
        } catch { }
        if (-not [string]::IsNullOrWhiteSpace($backupKey)) {
            $companyName = Get-BackupCompanyName -Company $Company -Database $Database
            try {
                $keyDir = Get-KeyDirectory
                $keyPath = Write-BackupKeyFile -Directory $keyDir -Company $companyName -BackupFile $encrypted -Key $backupKey.Trim()
                if ($OnLine) { & $OnLine ("النسخة في " + $Destination + ". المفتاح في " + $keyDir + " — متحطهمش في نفس المكان.") }
                if ($OnLine) { & $OnLine ("ملف المفتاح: " + $keyPath) }
            } catch {
                # النسخة نفسها نجحت: نفشل بصوت عالٍ على المفتاح فقط
                Write-ToolkitLog ("تعذّر كتابة ملف المفتاح: " + $_.Exception.Message) "WARN"
                if ($OnLine) { & $OnLine ("تنبيه: النسخة تمت لكن ملف المفتاح لم يُكتب: " + $_.Exception.Message) }
            }
        } else {
            Write-ToolkitLog "لا يوجد BACKUP_ENCRYPTION_KEY في .env — لم يُكتب ملف مفتاح." "WARN"
        }
        return $encrypted
    } finally {
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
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

    $plain = Join-Path ([System.IO.Path]::GetTempPath()) ("erp-restore-" + [guid]::NewGuid().ToString("N") + ".dump")
    $env = @{ PGPASSWORD = $script:PgAdminPassword; PGCLIENTENCODING = "UTF8" }
    try {
        if ($OnLine) { & $OnLine "فك تشفير النسخة والتحقق منها ..." }
        $null = Invoke-ErpBackupHelper -Arguments @("decrypt", $File, $plain) -BackupKey $BackupKey -TimeoutSec 1800
        $check = Invoke-Process -FilePath $tools.pg_restore -Arguments @("-l", $plain) -Environment $env -TimeoutSec 600
        if ($check.ExitCode -ne 0) { throw "الملف ليس نسخة pg_dump صالحة." }

        $owner = $null
        if ($OnLine) { & $OnLine "إنشاء قاعدة الاستعادة $TargetDatabase ..." }
        $owner = $script:PgAppRole
        if ([string]::IsNullOrWhiteSpace($owner)) { $owner = $script:PgAdminUser }
        $null = New-PgDatabase -Name $TargetDatabase -Owner $owner

        if ($OnLine) { & $OnLine "استعادة البيانات ..." }
        $restore = Invoke-Process -FilePath $tools.pg_restore -Arguments @(
            "--no-owner", "--no-privileges", "--exit-on-error",
            "-h", $script:PgHost, "-p", [string]$script:PgPort,
            "-U", $script:PgAdminUser, "-d", $TargetDatabase, $plain
        ) -Environment $env -TimeoutSec 7200
        if ($restore.ExitCode -ne 0) {
            throw ("فشل pg_restore: " + ($restore.Error + " " + $restore.Output).Trim() + " — قاعدة الاستعادة تُركت كما هي للمراجعة.")
        }

        $probe = Invoke-Psql -Sql "SELECT to_regclass('public.django_migrations') IS NOT NULL;" -Database $TargetDatabase -Quiet
        if ($probe.Trim() -ne 't') { throw "قاعدة الاستعادة لا تحتوي مخطط البرنامج — لم تُعتمد." }
        Write-ToolkitLog "استعادة ناجحة إلى قاعدة جديدة: $TargetDatabase من $File"
        if ($OnLine) { & $OnLine ("تمت الاستعادة إلى قاعدة: " + $TargetDatabase) }
        return $TargetDatabase
    } finally {
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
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
