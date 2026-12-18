#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : ملاحظة مفتاح النسخ الاحتياطي
#
# المفتاح BACKUP_ENCRYPTION_KEY هو الشيء الوحيد الذي يفك كل النسخ الاحتياطية.
# هذه الوحدة تكتبه في ملف ملاحظة نصي واضح على سطح المكتب (أو المستندات)، مع
# تاريخ الإنشاء وتحذير عربي، وتقصر صلاحيات الملف على حساب ويندوز الحالي.
#
# قواعد مقصودة:
#   * لا تولّد مفتاحًا أبدًا: تقرأ المفتاح من .env كما هو. الضغط مرة ثانية
#     يعيد كتابة نفس الملاحظة بنفس المفتاح.
#   * الملف خارج مجلد البرنامج دائمًا (سطح المكتب/المستندات/مجلد المستخدم).
#   * لا تُكتب قيمة المفتاح في سجل الأداة؛ السجل يذكر المسار فقط.
# ============================================================================

function Get-BackupKeyNoteDirectory {
    <# سطح المكتب، وإلا المستندات، وإلا مجلد المستخدم — أبدًا داخل مجلد البرنامج #>
    foreach ($name in @("Desktop", "MyDocuments")) {
        try {
            $path = [Environment]::GetFolderPath($name)
            if (-not [string]::IsNullOrWhiteSpace($path) -and (Test-Path -LiteralPath $path -PathType Container)) { return $path }
        } catch { }
    }
    if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) { return $env:USERPROFILE }
    throw "لم يُعثر على سطح المكتب ولا مجلد المستندات — احفظ المفتاح يدويًا في مكان آمن خارج مجلد البرنامج."
}

function Get-BackupKeyNotePath {
    <# مسار ملف الملاحظة (اسم عربي واضح + اسم البرنامج) #>
    param([string]$Directory)
    if (-not $Directory) { $Directory = Get-BackupKeyNoteDirectory }
    return (Join-Path $Directory "مفتاح النسخ الاحتياطي - Admrail.txt")
}

function Test-BackupKeyNoteInsideApp {
    <# هل المسار داخل مجلد البرنامج؟ (يُستخدم كحارس وفحص) #>
    param([Parameter(Mandatory = $true)][string]$Path, [string]$AppRoot)
    if (-not $AppRoot) { $AppRoot = Get-AppRoot }
    if (-not $AppRoot) { return $false }
    $full = [System.IO.Path]::GetFullPath($Path)
    $root = [System.IO.Path]::GetFullPath($AppRoot).TrimEnd('\', '/')
    return ($full.StartsWith($root + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase) -or
            $full.StartsWith($root + "\", [System.StringComparison]::OrdinalIgnoreCase) -or
            $full.StartsWith($root + "/", [System.StringComparison]::OrdinalIgnoreCase))
}

function Get-BackupKeyForNote {
    <# المفتاح من .env كما هو — بلا توليد. خطأ عربي واضح لو غائب #>
    param([string]$EnvPath)
    if (-not $EnvPath) { $EnvPath = Get-EnvFilePath }
    if (-not (Test-Path -LiteralPath $EnvPath -PathType Leaf)) {
        throw "ملف الإعداد .env غير موجود — نفّذ «الإعداد الأول» أولًا."
    }
    $values = Read-EnvFile -Path $EnvPath
    $key = ""
    if ($values.Contains("BACKUP_ENCRYPTION_KEY")) { $key = [string]$values["BACKUP_ENCRYPTION_KEY"] }
    if ([string]::IsNullOrWhiteSpace($key)) {
        throw "مفتاح النسخ الاحتياطي غير موجود في .env — نفّذ «الإعداد الأول» أولًا، أو راجع الإعداد."
    }
    return $key.Trim()
}

function New-BackupKeyNoteText {
    <# نص الملاحظة: المفتاح + تاريخ الإنشاء + تحذير عربي #>
    param(
        [Parameter(Mandatory = $true)][string]$Key,
        [datetime]$CreatedAt = (Get-Date),
        [string]$Machine = $env:COMPUTERNAME,
        [string]$KeyFilePath
    )
    $stamp = $CreatedAt.ToString("yyyy-MM-dd HH:mm")
    # المفتاح الكامل ما يُكتبش هنا: الملاحظة على سطح المكتب نص صريح على نفس
    # الجهاز اللي فيه النسخ. المفتاح الكامل في ملف المفاتيح المقفول فقط.
    $masked = if ($Key.Length -gt 10) { $Key.Substring(0, 4) + "…" + $Key.Substring($Key.Length - 4) } else { "…" }
    $keyFileLine = if ($KeyFilePath) { "المفتاح الكامل في الملف المقفول: " + $KeyFilePath } else { "المفتاح الكامل في مجلد المفاتيح (Documents\Admrail-Keys) — الملف المقفول." }
    $lines = @(
        "مفتاح النسخ الاحتياطي — Admrail ERP v3",
        ("تاريخ الإنشاء: " + $stamp),
        ("الجهاز: " + $Machine),
        "",
        ("تعريف المفتاح (أول ٤ وآخر ٤ حروف): " + $masked),
        $keyFileLine,
        "المفتاح الكامل مش مكتوب في الملف ده عن قصد — الملف ده مجرد تذكير.",
        "",
        "خطوات الاستعادة لو احتجتها:",
        "١) هات ملف النسخة المشفّر (erp-v3-....dump) من مجلد النسخ.",
        "٢) هات ملف المفتاح من المسار المكتوب فوق (أو من الفلاشة اللي حفظته عليها).",
        "٣) من أداة المالك: نسخ احتياطي ← استعادة ← اختار ملف النسخة، ولما يطلب المفتاح اختار ملف المفتاح.",
        "",
        "تحذير: المفتاح ده بيفك كل النسخ الاحتياطية للبرنامج.",
        "خليه بعيد عن مجلد البرنامج، ومتحفظوش في نفس مكان النسخ،",
        "ومتبعتوش في أي محادثة ولا إيميل ولا صورة شاشة.",
        "لو ضاع المفتاح، النسخ القديمة ما تتفكش — حتى لو ملف النسخة موجود.",
        ""
    )
    return ($lines -join [Environment]::NewLine)
}

function Save-BackupKeyNote {
    <# يكتب الملاحظة ويقصر صلاحياتها على المستخدم الحالي (ويندوز) #>
    param(
        [Parameter(Mandatory = $true)][string]$Key,
        [string]$Path,
        [datetime]$CreatedAt = (Get-Date),
        [string]$KeyFilePath
    )
    if (-not $Path) { $Path = Get-BackupKeyNotePath }
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $text = New-BackupKeyNoteText -Key $Key -CreatedAt $CreatedAt -KeyFilePath $KeyFilePath
    # الملف ده هو سجل المفتاح الوحيد خارج البرنامج: كتابة ذرّية + قراءة تحقق
    $null = Write-FileAtomic -Path $Path -Text $text -Verify {
        param($written)
        # الملاحظة تتحقق من محتواها لا من المفتاح: المفتاح مش مكتوب فيها
        $written.Contains("مفتاح النسخ الاحتياطي") -and $written.Length -ge 20
    }
    Protect-SecretFile -Path $Path
    Write-ToolkitLog ("حُفظت ملاحظة مفتاح النسخ في: " + $Path)
    return $Path
}

function Save-BackupKeyNoteFromEnv {
    <# الزر: يقرأ المفتاح الموجود ويكتب الملاحظة — لا يولّد مفتاحًا ولا يغيّر .env #>
    param([string]$Path, [string]$EnvPath)
    $key = Get-BackupKeyForNote -EnvPath $EnvPath
    return (Save-BackupKeyNote -Key $key -Path $Path)
}

function Get-BackupKeySavePath {
    <# المسار اللي اختاره المستخدم لمفتاح النسخ (BACKUP_ENCRYPTION_KEY_FILE)، أو "" لو مش مضبوط #>
    param([string]$EnvPath)
    if (-not $EnvPath) { $EnvPath = Get-EnvFilePath }
    try {
        $values = Read-EnvFile -Path $EnvPath
        if ($values.Contains("BACKUP_ENCRYPTION_KEY_FILE")) {
            $raw = ([string]$values["BACKUP_ENCRYPTION_KEY_FILE"]).Trim()
            if ($raw) {
                if (-not [System.IO.Path]::IsPathRooted($raw)) { $raw = Join-Path (Get-AppRoot) $raw }
                return [System.IO.Path]::GetFullPath($raw)
            }
        }
    } catch { }
    return ""
}

function Test-BackupKeyPathInsideAppSafe {
    <# حارس مجلد البرنامج: لو مجلد البرنامج مش معروف (تشغيل خارج الأداة) ما نكسرش،
       وباقي الحراس (مجلد النسخ) تفضل شغالة. #>
    param([string]$Path)
    try { return [bool](Test-BackupKeyNoteInsideApp -Path $Path) } catch { return $false }
}

function Test-BackupKeyPathInBackupDir {
    <# حارس مجلد النسخ موجود في وحدة النسخ؛ لو مش محمّلة (اختبار الوحدة) ما نكسرش #>
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    if (-not (Get-Command Test-PathInsideBackupDir -ErrorAction SilentlyContinue)) { return $false }
    try { return [bool](Test-PathInsideBackupDir -Path $Path) } catch { return $false }
}

function Assert-BackupKeySavePathAllowed {
    <#
      مسار حفظ المفتاح: مسار كامل، بره مجلد البرنامج، وبره مجلد النسخ.
      المفتاح جنب النسخة المشفرة يلغي فايدة التشفير، والمفتاح جوه مجلد
      البرنامج يضيع مع أول إعادة تثبيت أو تحديث.
    #>
    param([Parameter(Mandatory = $true)][string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "اختار مسار لملف المفتاح: مكان بره مجلد البرنامج وبره مجلد النسخ (فلاشة أو مجلد مستندات منفصل)."
    }
    if (-not [System.IO.Path]::IsPathRooted($Path)) {
        throw ("مسار المفتاح لازم يكون مسار كامل، مش نسبي: " + $Path)
    }
    $full = [System.IO.Path]::GetFullPath($Path)
    if (Test-BackupKeyPathInsideAppSafe -Path $full) {
        throw ("مسار المفتاح جوه مجلد البرنامج: " + $full + " — أول تحديث أو إعادة تثبيت ممكن يمسحه، وساعتها كل النسخ تبقى مش بتتفك. اختار مكان بره مجلد البرنامج.")
    }
    if (Test-BackupKeyPathInBackupDir -Path $full) {
        throw ("مسار المفتاح جوه مجلد النسخ: " + $full + " — المفتاح والنسخ في مكان واحد معناها تشفير بلا معنى. اختار مكان تاني.")
    }
    return $full
}

function Save-BackupKeyToUserPath {
    <#
      يحفظ المفتاح مرة واحدة في مسار اختاره المستخدم:
        * يرفض مسار جوه مجلد البرنامج أو جوه مجلد النسخ.
        * يرفض الكتابة فوق ملف فيه مفتاح مختلف (ده مفتاح نسخ تانية).
        * كتابة ذرّية + قراءة تحقق: الملف موجود ومحتواه هو المفتاح بالظبط.
        * الصلاحيات مقصورة على المستخدم الحالي.
      المفتاح نفسه ما يُكتبش في السجل — المسار فقط.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Key
    )
    $expected = $Key.Trim()
    if ([string]::IsNullOrWhiteSpace($expected)) { throw "المفتاح فاضي — مفيش حاجة تتكتب." }
    $full = Assert-BackupKeySavePathAllowed -Path $Path
    if (Test-Path -LiteralPath $full -PathType Leaf) {
        $existing = ""
        try { $existing = (Get-Content -LiteralPath $full -Raw -Encoding UTF8).Trim() } catch {
            throw ("تعذّرت قراءة الملف الموجود: " + $full + " — " + $_.Exception.Message)
        }
        if ($existing -and $existing -ne $expected) {
            throw ("الملف ده فيه مفتاح مختلف عن المفتاح الحالي: " + $full + " — الكتابة فوقه تضيّع مفتاح نسخ قديمة. اختار ملف تاني، أو انقل القديم أولًا.")
        }
    }
    $null = Write-FileAtomic -Path $full -Text $expected -Verify {
        param($written)
        $written.Trim() -eq $expected
    }
    Protect-SecretFile -Path $full
    $check = ""
    try { $check = (Get-Content -LiteralPath $full -Raw -Encoding UTF8).Trim() } catch {
        throw ("المفتاح اتكتب بس الملف مش مقروء: " + $full + " — " + $_.Exception.Message)
    }
    if ($check -ne $expected) { throw ("المحتوى اللي في الملف مش مطابق للمفتاح: " + $full) }
    Write-ToolkitLog ("حُفظ مفتاح النسخ في: " + $full)
    return $full
}

function Get-BackupKeyCopyProblem {
    <# سبب رفض ملف كنسخة استعادة للمفتاح: "" لو صالح، وإلا سبب عربي واضح #>
    param([string]$Path, [Parameter(Mandatory = $true)][string]$Key)
    $expected = $Key.Trim()
    if ([string]::IsNullOrWhiteSpace($Path)) { return "مفيش مسار محدد" }
    if (-not [System.IO.Path]::IsPathRooted($Path)) { return ("مسار مش كامل: " + $Path) }
    $full = [System.IO.Path]::GetFullPath($Path)
    if (Test-BackupKeyPathInsideAppSafe -Path $full) { return ("جوه مجلد البرنامج: " + $full) }
    if (Test-BackupKeyPathInBackupDir -Path $full) { return ("جوه مجلد النسخ: " + $full) }
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { return ("مش موجود: " + $full) }
    $saved = ""
    try { $saved = (Get-Content -LiteralPath $full -Raw -Encoding UTF8).Trim() } catch { return ("مش مقروء: " + $full) }
    if ([string]::IsNullOrWhiteSpace($saved)) { return ("فاضي: " + $full) }
    if (-not $saved.Contains($expected)) { return ("فيه مفتاح مختلف: " + $full) }
    return ""
}

function Find-BackupKeyCopy {
    <# أول ملف صالح فيه المفتاح: المسار المطلوب، وبعده ملفات مجلد المفاتيح #>
    param([string]$Path, [Parameter(Mandatory = $true)][string]$Key)
    $candidates = @()
    if (-not [string]::IsNullOrWhiteSpace($Path) -and [System.IO.Path]::IsPathRooted($Path)) {
        $candidates += [System.IO.Path]::GetFullPath($Path)
    }
    $keyDir = ""
    if (Get-Command Get-KeyDirectory -ErrorAction SilentlyContinue) { $keyDir = Get-KeyDirectory }
    if ($keyDir -and (Test-Path -LiteralPath $keyDir -PathType Container)) {
        foreach ($file in @(Get-ChildItem -LiteralPath $keyDir -File -ErrorAction SilentlyContinue)) { $candidates += $file.FullName }
    }
    foreach ($candidate in $candidates) {
        if ((Get-BackupKeyCopyProblem -Path $candidate -Key $Key) -eq "") { return $candidate }
    }
    return ""
}

function Assert-BackupKeyCopyUsable {
    <#
      تحقق فعلي قبل كل نسخة: لازم يبقى فيه ملف مقروء فيه المفتاح اللي هيشفّر.

      المسار المختار أولوية، لكن غيابه مش رفض قاطع: المفتاح ممكن يكون محفوظ
      في مجلد المفاتيح، والفلاشة اتفصلت. الرفض القاطع لما مفيش أي نسخة صالحة
      من المفتاح في أي مكان — ساعتها النسخة تتعمل بمفتاح مالوش نسخة، ولو
      ضاع .env مش هتتفك. وفي حالة الملف البديل: تحذير ظاهر في شاشة النسخ
      (مش السجل بس) والنسخة تكمّل.
    #>
    param([string]$Path, [Parameter(Mandatory = $true)][string]$Key, [scriptblock]$OnLine)
    $expected = $Key.Trim()
    $configured = if ([string]::IsNullOrWhiteSpace($Path)) { Get-BackupKeySavePath } else { $Path }
    $problem = if ($configured) { Get-BackupKeyCopyProblem -Path $configured -Key $expected } else { "مفيش مسار مفتاح مضبوط (BACKUP_ENCRYPTION_KEY_FILE)" }
    if (-not $problem) {
        $full = [System.IO.Path]::GetFullPath($configured)
        Write-ToolkitLog ("تحقق مفتاح النسخ: " + $full)
        return $full
    }
    $fallback = Find-BackupKeyCopy -Path "" -Key $expected
    if ($fallback) {
        $warning = "تحذير: ملف المفتاح اللي المفروض تستخدمه " + $problem + ". النسخة هتكمّل لأن فيه نسخة من المفتاح في: " + $fallback + " — رجّع الفلاشة أو ظبط BACKUP_ENCRYPTION_KEY_FILE قبل أي استعادة."
        Write-ToolkitLog $warning "WARN"
        if ($OnLine) { & $OnLine $warning }
        return $fallback
    }
    throw ("النسخة اتوقفت: مفيش أي ملف صالح فيه مفتاح النسخة (" + $problem + "). بلا نسخة محفوظة من المفتاح، النسخ المشفرة مش هتتفك لو ضاع .env. احفظ المفتاح من شاشة «مفتاح النسخ الاحتياطي» في مكان بره مجلد البرنامج وبره مجلد النسخ، ثم أعد المحاولة.")
}

function Get-BackupKeySuggestedPath {
    <#
      المسار الافتراضي اللي الشاشة تعرضه: لازم يعدّي نفس الحارس اللي الحفظ
      بيستخدمه، وإلا أول ضغطة على الزر تترفض. بنجرّب بالترتيب: المسار
      المضبوط، مجلد المفاتيح، مجلد المستندات، سطح المكتب، مجلد المستخدم.
      ترجع "" لو كل المرشحين مرفوضين (ساعتها المستخدم يكتب مسار بنفسه).
    #>
    $candidates = @()
    $configured = Get-BackupKeySavePath
    if ($configured) { $candidates += $configured }
    if (Get-Command Get-KeyDirectory -ErrorAction SilentlyContinue) {
        $keyDir = Get-KeyDirectory
        if ($keyDir) { $candidates += (Join-Path $keyDir "backup_encryption.key") }
    }
    if (Get-Command Get-DefaultKeyDirectory -ErrorAction SilentlyContinue) {
        $defaultDir = Get-DefaultKeyDirectory
        if ($defaultDir) { $candidates += (Join-Path $defaultDir "backup_encryption.key") }
    }
    foreach ($folder in @("MyDocuments", "Desktop")) {
        try {
            $folderPath = [Environment]::GetFolderPath($folder)
            if (-not [string]::IsNullOrWhiteSpace($folderPath)) { $candidates += (Join-Path $folderPath "Admrail-Backup-Key.key") }
        } catch { }
    }
    if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) { $candidates += (Join-Path $env:USERPROFILE "Admrail-Backup-Key.key") }
    foreach ($candidate in $candidates) {
        try { $full = Assert-BackupKeySavePathAllowed -Path $candidate } catch { continue }
        if ($full) { return $full }
    }
    return ""
}
