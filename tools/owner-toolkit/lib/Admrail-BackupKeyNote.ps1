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
