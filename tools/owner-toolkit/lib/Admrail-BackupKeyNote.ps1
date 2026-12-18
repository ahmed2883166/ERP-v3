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

function Assert-BackupKeyCopyUsable {
    <#
      تحقق فعلي قبل كل نسخة: المفتاح محفوظ في ملف موجود ومقروء ومحتواه هو
      نفس المفتاح اللي هيشفّر النسخة. مش checkbox ولا «الملف اسمه موجود وبس».
      لو مفيش مسار مضبوط: يبحث في مجلد المفاتيح عن ملف فيه المفتاح نفسه
      (ملفات المفاتيح لكل شركة)، ويرفض لو ملقاش.
    #>
    param([string]$Path, [Parameter(Mandatory = $true)][string]$Key)
    $expected = $Key.Trim()
    if ([string]::IsNullOrWhiteSpace($Path)) { $Path = Get-BackupKeySavePath }
    if ([string]::IsNullOrWhiteSpace($Path)) {
        $keyDir = ""
        if (Get-Command Get-KeyDirectory -ErrorAction SilentlyContinue) { $keyDir = Get-KeyDirectory }
        if ($keyDir -and (Test-Path -LiteralPath $keyDir -PathType Container) -and -not (Test-BackupKeyNoteInsideApp -Path $keyDir)) {
            foreach ($candidate in @(Get-ChildItem -LiteralPath $keyDir -File -ErrorAction SilentlyContinue)) {
                $text = ""
                try { $text = (Get-Content -LiteralPath $candidate.FullName -Raw -Encoding UTF8).Trim() } catch { continue }
                if ($text -and $text.Contains($expected)) { $Path = $candidate.FullName; break }
            }
        }
    }
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "مفيش ملف محفوظ فيه مفتاح النسخة. افتح «مفتاح النسخ الاحتياطي» واحفظ المفتاح في مكان تختاره (بره مجلد البرنامج وبره مجلد النسخ) قبل أخذ النسخة."
    }
    $full = [System.IO.Path]::GetFullPath($Path)
    if (Test-BackupKeyPathInsideAppSafe -Path $full) {
        throw ("ملف مفتاح النسخ جوه مجلد البرنامج: " + $full + " — انقله بره مجلد البرنامج واضبط BACKUP_ENCRYPTION_KEY_FILE، ثم أعد المحاولة.")
    }
    if (Test-BackupKeyPathInBackupDir -Path $full) {
        throw ("ملف مفتاح النسخ جوه مجلد النسخ: " + $full + " — انقله بره مجلد النسخ، ثم أعد المحاولة.")
    }
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        throw ("ملف مفتاح النسخ غير موجود: " + $full + " — المفتاح لازم يكون محفوظ في ملف قبل أخذ النسخة. احفظه من شاشة «مفتاح النسخ الاحتياطي».")
    }
    $saved = ""
    try { $saved = (Get-Content -LiteralPath $full -Raw -Encoding UTF8).Trim() } catch {
        throw ("ملف مفتاح النسخ موجود بس مش مقروء: " + $full + " — راجع صلاحيات الملف. بلا قراءة المفتاح النسخة دي مش هتتفك.")
    }
    if ([string]::IsNullOrWhiteSpace($saved)) { throw ("ملف مفتاح النسخ فاضي: " + $full) }
    if (-not $saved.Contains($expected)) {
        throw ("المفتاح المحفوظ في " + $full + " مش مطابق للمفتاح اللي هيشفّر النسخة — النسخة هتتعمل بمفتاح مالوش نسخة محفوظة، ولو ضاع .env مش هتتفك. حدّث الملف أو راجع .env قبل النسخة.")
    }
    Write-ToolkitLog ("تحقق مفتاح النسخ: " + $full)
    return $full
}
