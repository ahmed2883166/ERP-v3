#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : بناء حزمة العميل
#
# يجمّع من مخرجات البناء: خلفية مترجمة (Nuitka) + واجهة مبنية + ملفات Django
# الثابتة، وينتج مجلدًا واحدًا جاهزًا للنقل إلى جهاز العميل:
#
#   ERP-v3\
#     تشغيل البرنامج.cmd        ← الملف الوحيد الذي يراه العميل
#     system\                   ← كل شيء آخر (يخفيه عن العميل)
#        erp-backend.exe + مكتباته، web\، static\، lib\، license\،
#        data\، logs\، .env.example، client.json، VERSION.txt
#
# ولا يعلن النجاح قبل فحص الناتج: لا سورس، لا أسرار، لا بيانات من جهاز المالك.
# ============================================================================

$script:PackageForbiddenExt = @(
    ".py", ".pyi", ".pyw", ".pyx", ".pxd", ".pyc",
    ".ts", ".tsx", ".jsx", ".map",
    ".c", ".h", ".cpp", ".hpp",
    ".ipynb", ".patch", ".diff", ".spec", ".pdb",
    ".md", ".rst", ".toml", ".cfg", ".lock", ".sh"
)
# مجلدات تُحذف دائمًا: مخلفات بناء أو مستودع، ولا يحتاجها الملف التنفيذي.
# **لا** تُحذف src/test/docs: كان حذفها يمسح ملفات قد يحتاجها الـexe أو
# يحتاجها دعم العميل، والملف النصي الممنوع يُلتقط بامتداده في الفحص أدناه.
$script:PackageForbiddenDirs = @(
    ".git", "__pycache__", "node_modules", ".venv", "venv", ".github", ".idea", ".vscode"
)
$script:PackageSecretPatterns = @(
    @{ Name = "رمز GitHub"; Regex = "gh[pousr]_[A-Za-z0-9]{20,}" },
    @{ Name = "مفتاح AWS"; Regex = "AKIA[0-9A-Z]{16}" },
    @{ Name = "مفتاح خاص"; Regex = "BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY" },
    @{ Name = "SECRET_KEY حقيقي"; Regex = "SECRET_KEY[ \t]*=[ \t]*(?!change-me|dev-only|)[A-Za-z0-9_\-]{24,}" },
    @{ Name = "كلمة سر قاعدة بيانات"; Regex = "postgres(?:ql)?://[^:\s/]+:(?!PASSWORD|password|erp-secret|change-me)[^@\s]{6,}@" },
    # مفاتيح البرنامج نفسه — أخطر ما يمكن أن يتسرب، وكانت خارج الفحص:
    # مفتاح الحقول الحساسة (الرقم القومي/الحساب البنكي) ومفتاح النسخ.
    @{ Name = "مفتاح تشفير الحقول"; Regex = "FIELD_ENCRYPTION_KEY[ \t]*[=:][ \t]*[A-Za-z0-9_\-+/=]{40,}" },
    @{ Name = "مفتاح تشفير النسخ"; Regex = "BACKUP_ENCRYPTION_KEY[ \t]*[=:][ \t]*[A-Za-z0-9_\-+/=]{40,}" },
    # client.json في حزمة الأداة يحمل كلمة سر دور قاعدة البيانات نصًّا.
    # نص واحد التنصيص: PowerShell ما بيعرفش \" كـescape جوه string مزدوج، فالسطر
    # المزدوج كان بيقفل النص عند أول " والملف كله ما بيتفسرش.
    @{ Name = "كلمة سر قاعدة البيانات في ملف"; Regex = '"(db_)?password"[ \t]*:[ \t]*"[^"\s]{4,}"' },
    # ملفات أسرار المورّد: لا تدخل حزمة عميل بأي حال.
    @{ Name = "ملف مفتاح المورّد"; Regex = "private-key\.json|owner-license-key\.enc|admrail-license\.pem" }
)

function Find-ClientBuildDir {
    <# مخرج بناء Nuitka: يبحث عن erp-backend.exe في المواضع المعتادة #>
    param([string]$RepoRoot)
    $found = @()
    foreach ($pattern in @(
            "erp-backend.exe",
            "erp-backend.dist\erp-backend.exe",
            "build\erp-backend.dist\erp-backend.exe",
            "dist\erp-backend.dist\erp-backend.exe",
            "build\*\erp-backend.exe",
            "dist\*\erp-backend.exe"
        )) {
        foreach ($root in @($RepoRoot, (Split-Path -Parent $RepoRoot))) {
            $matchedFiles = @(Get-ChildItem -Path (Join-Path $root $pattern) -File -ErrorAction SilentlyContinue)
            foreach ($m in $matchedFiles) { $found += $m.FullName }
        }
    }
    $found = @($found | Select-Object -Unique)
    if ($found.Count -ge 1) { return (Split-Path -Parent $found[0]) }
    return $null
}

function Get-ClientEntryCmdText {
    return @'
@echo off
chcp 65001 >nul
cd /d "%~dp0"
if /i "%~1"=="/silent" (
    powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0system\lib\Admrail-Client.ps1" %*
    exit /b %ERRORLEVEL%
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0system\lib\Admrail-Client.ps1" %*
'@
}

function Copy-PackageTree {
    param([string]$Source, [string]$Destination, [string]$Label, [scriptblock]$OnLine)
    if (-not (Test-Path -LiteralPath $Source -PathType Container)) { throw ("مجلد غير موجود: " + $Source) }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $null = & robocopy $Source $Destination /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 /XD $script:PackageForbiddenDirs
    $code = $LASTEXITCODE
    if ($code -ge 8) { throw ("فشل نسخ " + $Label + " (robocopy " + $code + ").") }
    if ($OnLine) { & $OnLine ($Label + " → " + $Destination) }
}

function Remove-PackageForbidden {
    <# تطهير نهائي: أي امتداد أو مجلد ممنوع أو .env يُحذف من الناتج #>
    param([string]$Path)
    $removed = 0
    Get-ChildItem -LiteralPath $Path -Recurse -File -Force -ErrorAction SilentlyContinue |
        Where-Object { $script:PackageForbiddenExt -contains $_.Extension.ToLower() } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; $removed++ }
    Get-ChildItem -LiteralPath $Path -Recurse -Directory -Force -ErrorAction SilentlyContinue |
        Sort-Object { $_.FullName.Length } -Descending |
        Where-Object { $script:PackageForbiddenDirs -contains $_.Name.ToLower() } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force; $removed++ }
    Get-ChildItem -LiteralPath $Path -Recurse -File -Force -Filter ".env" -ErrorAction SilentlyContinue |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; $removed++ }
    return $removed
}

function Test-ClientPackageTree {
    <# فحص الحزمة: يرجع قائمة مشاكل (فارغة = سليمة) #>
    param([string]$Path, [string]$ExeName)
    $problems = @()
    $sourceExt = @(".py", ".pyi", ".pyw", ".pyx", ".ts", ".tsx", ".jsx", ".map", ".c", ".h", ".cpp", ".ipynb", ".patch", ".diff", ".spec", ".pdb")
    foreach ($file in @(Get-ChildItem -LiteralPath $Path -Recurse -File -Force -ErrorAction SilentlyContinue)) {
        if ($sourceExt -contains $file.Extension.ToLower()) {
            $problems += ("ملف سورس: " + $file.FullName.Substring($Path.Length).TrimStart("\"))
        }
    }
    foreach ($dir in @(Get-ChildItem -LiteralPath $Path -Recurse -Directory -Force -ErrorAction SilentlyContinue)) {
        if ($script:PackageForbiddenDirs -contains $dir.Name.ToLower()) {
            $problems += ("مجلد ممنوع: " + $dir.FullName.Substring($Path.Length).TrimStart("\"))
        }
    }
    $systemDir = Join-Path $Path "system"
    if (Test-Path -LiteralPath (Join-Path $systemDir ".env")) { $problems += "system\.env موجود - فيه أسرار جهازك، لازم يتسلم بدون .env." }
    if (-not (Test-Path -LiteralPath (Join-Path $Path "تشغيل البرنامج.cmd"))) { $problems += "ملف التشغيل «تشغيل البرنامج.cmd» غير موجود." }
    $clientJsonPath = Join-Path $systemDir "client.json"
    if (-not (Test-Path -LiteralPath $clientJsonPath)) {
        $problems += "system\client.json غير موجود."
    } else {
        # الحزمة تحمل كودًا فقط: أي سر في client.json يعني حزمة تكشف نفسها على
        # فلاشة أو في إيميل. كلمة السر والمفاتيح تُولَّد على جهاز العميل.
        $clientJsonText = Get-Content -LiteralPath $clientJsonPath -Raw -Encoding UTF8
        if ($clientJsonText -match '"(db_)?password"\s*:\s*"[^"\s]{1,}"' -or
            $clientJsonText -match '"(secret|token|api_key|private_key)"\s*:\s*"[^"\s]{1,}"') {
            $problems += "client.json يحمل سرًّا — الحزمة تحمل كودًا فقط، والأسرار تُولَّد على جهاز العميل."
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $systemDir "lib\Admrail-Client.ps1"))) { $problems += "system\lib\Admrail-Client.ps1 غير موجود." }
    if (-not (Test-Path -LiteralPath (Join-Path $systemDir $ExeName))) { $problems += ("الملف التنفيذي غير موجود: system\" + $ExeName) }
    if (-not (Test-Path -LiteralPath (Join-Path $systemDir "web\index.html"))) { $problems += "system\web\index.html غير موجود - الواجهة غير مبنية." }
    foreach ($folder in @("logs", "data\media")) {
        $target = Join-Path $systemDir $folder
        if (-not (Test-Path -LiteralPath $target -PathType Container)) { $problems += ("مجلد ناقص: system\" + $folder); continue }
        $leftovers = @(Get-ChildItem -LiteralPath $target -Recurse -File -Force -ErrorAction SilentlyContinue)
        if ($leftovers.Count -gt 0) { $problems += ("مجلد " + $folder + " فيه ملفات من تشغيلك - لازم يتسلم فارغًا.") }
    }
    # كل ملف يُفحص بايتات (لا النصوص وحدها، ولا تخطي عند ٢ ميجا): سرّ مدفون
    # في ملف تنفيذي أو سجل ثنائي يتسرب كما يتسرب في نص.
    $scanLimit = 64MB
    foreach ($file in @(Get-ChildItem -LiteralPath $Path -Recurse -File -Force -ErrorAction SilentlyContinue)) {
        if ($file.Length -gt $scanLimit) {
            $problems += ("ملف أكبر من حد الفحص ولم يُفحص: " + $file.FullName.Substring($Path.Length).TrimStart("\"))
            continue
        }
        $content = $null
        try { $content = [System.Text.Encoding]::UTF8.GetString([System.IO.File]::ReadAllBytes($file.FullName)) } catch { continue }
        if (-not $content) { continue }
        foreach ($pattern in $script:PackageSecretPatterns) {
            if ($content -match $pattern.Regex) {
                $problems += ("ممكن يكون فيه سر (" + $pattern.Name + "): " + $file.FullName.Substring($Path.Length).TrimStart("\"))
            }
        }
    }
    return $problems
}

function Write-ClientPackageManifest {
    param([string]$Path)
    $files = @(Get-ChildItem -LiteralPath $Path -Recurse -File -Force -ErrorAction SilentlyContinue | Sort-Object FullName)
    $lines = foreach ($file in $files) {
        $relative = $file.FullName.Substring($Path.Length).TrimStart("\")
        $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
        ("{0}  {1,12}  {2}" -f $hash, $file.Length, $relative)
    }
    $lines | Set-Content -LiteralPath (Join-Path $Path "system\manifest.txt") -Encoding UTF8
    return $files.Count
}

function Get-PackageFolderName {
    <# اسم مجلد الحزمة من اسم العميل — بلا حروف ممنوعة في أسماء المجلدات #>
    param([string]$Customer)
    $name = [string]$Customer
    if ([string]::IsNullOrWhiteSpace($name) -or $name.Trim() -eq "بدون") { return "ERP-v3" }
    foreach ($char in [System.IO.Path]::GetInvalidFileNameChars()) {
        $name = $name.Replace([string]$char, "-")
    }
    $name = $name.Trim().TrimEnd(".").Trim()
    if ([string]::IsNullOrWhiteSpace($name)) { return "ERP-v3" }
    return ("ERP-v3-" + $name)
}

$script:PackageDataMarkers = @(
    "backend", "data", "pgdata", "backups", "versions", "client.json",
    "license", "media", "manage.py", ".venv", ".env"
)

function Test-ClientPackageOutputLooksLikePackage {
    <# حزمة عميل سابقة: system\client.json أو VERSION.txt في الجذر #>
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) { return $false }
    if (Test-Path -LiteralPath (Join-Path $Path "system\client.json") -PathType Leaf) { return $true }
    if (Test-Path -LiteralPath (Join-Path $Path "VERSION.txt") -PathType Leaf) { return $true }
    return $false
}

function Assert-ClientPackageOutputPath {
    <#
      حارس مجلد الحزمة: المجلد الناتج يُمسح ويُعاد بناؤه، فمسحه خطأً يعني
      فقدان برنامج أو بيانات عميل. يُرفض: جذر قرص، مجلد نظام أو مستخدم،
      أي مسار يحتوي مجلد البرنامج، وأي مجلد فيه backend/data/.env/pgdata/backups.
      المجلد غير المعروف المليان ملفات يُرفض إلا بـ-AllowReplace.
    #>
    param([string]$Path, [switch]$AllowReplace)
    if ([string]::IsNullOrWhiteSpace($Path)) { throw "مجلد حفظ الحزمة مطلوب." }
    $target = [System.IO.Path]::GetFullPath($Path).TrimEnd("\")
    $parent = Split-Path -Parent $target
    if ([string]::IsNullOrWhiteSpace($parent) -or $parent -eq $target) {
        throw ("ممنوع استخدام جذر قرص كمكان للحزمة: " + $target)
    }
    $comparison = [System.StringComparison]::OrdinalIgnoreCase
    $protected = @()
    foreach ($name in @("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE", "HOME")) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if (-not [string]::IsNullOrWhiteSpace($value)) {
            $protected += ([System.IO.Path]::GetFullPath($value)).TrimEnd("\")
        }
    }
    try {
        foreach ($folder in @("Desktop", "DesktopDirectory", "MyDocuments", "Personal", "UserProfile")) {
            $value = [Environment]::GetFolderPath($folder)
            if (-not [string]::IsNullOrWhiteSpace($value)) {
                $protected += ([System.IO.Path]::GetFullPath($value)).TrimEnd("\")
            }
        }
    } catch { }
    foreach ($item in $protected) {
        if ([string]::Equals($item, $target, $comparison)) {
            throw ("ممنوع المسح في مجلد نظام أو مجلد مستخدم: " + $target)
        }
    }
    $appRoot = ([System.IO.Path]::GetFullPath((Get-AppRoot))).TrimEnd("\")
    if ([string]::Equals($appRoot, $target, $comparison) -or $appRoot.StartsWith($target + "\", $comparison)) {
        throw ("المسار يحتوي مجلد البرنامج نفسه — المسح مرفوض: " + $target)
    }
    # داخل مجلد البرنامج: مسار واحد مسموح فقط، وهو مخرج البناء الافتراضي.
    # القصّ بيشيل الفاصلين مع بعض: TrimEnd("\") وحده بيسيب "/" على لينكس،
    # فالمقارنة كانت بتفشل والحارس يمرّ بصمت على أي مسار جوه المستودع.
    $separators = [char[]]@("\", "/")
    $rootTrimmed = $appRoot.TrimEnd($separators)
    $targetTrimmed = $target.TrimEnd($separators)
    $allowed = ([System.IO.Path]::GetFullPath((Join-Path (Join-Path $rootTrimmed "dist-package") "ERP-v3"))).TrimEnd($separators)
    $rootPrefix = $rootTrimmed + [System.IO.Path]::DirectorySeparatorChar
    if ($targetTrimmed.StartsWith($rootPrefix, $comparison) -and -not [string]::Equals($targetTrimmed, $allowed, $comparison)) {
        throw ("داخل مجلد البرنامج مسار واحد مسموح فقط: " + $allowed + "`nأي مجلد آخر مرفوض: " + $target)
    }
    if (Test-Path -LiteralPath $target -PathType Leaf) { throw ("المسار ملف لا مجلد: " + $target) }
    if (Test-Path -LiteralPath $target -PathType Container) {
        $children = @(Get-ChildItem -LiteralPath $target -Force -ErrorAction SilentlyContinue)
        $dangerous = @($children | Where-Object { $script:PackageDataMarkers -contains $_.Name.ToLower() } | ForEach-Object { $_.Name })
        if ($dangerous.Count -gt 0) {
            throw ("المجلد فيه برنامج أو بيانات (" + ($dangerous -join "، ") + ") — لن يُمسح: " + $target)
        }
        if ($children.Count -gt 0 -and -not (Test-ClientPackageOutputLooksLikePackage -Path $target) -and -not $AllowReplace) {
            throw ("المجلد موجود وفيه ملفات وليس حزمة سابقة — لن يُمسح: " + $target + "`nاختار مجلدًا جديدًا أو فاضيًا.")
        }
    }
    return $target
}

function New-ErpClientPackage {
    <# يبني مجلد حزمة العميل ويفحصه. يرجع كائنًا فيه المسار والعدد والحجم والمشاكل #>
    param(
        [string]$BuildDir,
        [string]$FrontendDir,
        [string]$StaticDir,
        [string]$OutDir,
        [string]$ExeName = "erp-backend.exe",
        [string]$Customer = "",
        [int]$Port = 8000,
        [string]$DbHost = "127.0.0.1",
        [int]$DbPort = 5432,
        [string]$DbName = "erp_v3",
        [string]$DbUser = "erp",
        [string]$DbPassword = "",
        [string]$PgBin = "",
        [string]$LicenseFile = "",
        [switch]$LicenseCheck,
        [switch]$Zip,
        [switch]$Force,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $repoRoot = Get-AppRoot
    $toolkitLib = Join-Path (Split-Path -Parent $PSScriptRoot) "lib"
    if (-not (Test-Path -LiteralPath $toolkitLib -PathType Container)) { $toolkitLib = $PSScriptRoot }

    if (-not $BuildDir) { $BuildDir = Find-ClientBuildDir -RepoRoot $repoRoot }
    if (-not $BuildDir) { throw "لم أجد مخرج بناء Nuitka (مجلد فيه erp-backend.exe). حدّد المسار يدويًا." }
    if (-not (Test-Path -LiteralPath (Join-Path $BuildDir $ExeName) -PathType Leaf)) {
        throw ("الملف التنفيذي " + $ExeName + " غير موجود في " + $BuildDir)
    }
    $frontendExplicit = [bool]$FrontendDir
    if (-not $FrontendDir) { $FrontendDir = Join-Path $repoRoot "frontend\dist" }
    if (-not (Test-Path -LiteralPath (Join-Path $FrontendDir "index.html") -PathType Leaf)) {
        if ($frontendExplicit) {
            throw ("مجلد الواجهة الذي حددته لا يحتوي index.html: " + $FrontendDir)
        }
        # لا نطلب من المالك أي أمر: نبني الواجهة بأنفسنا لو Node.js موجود
        Say "الواجهة غير مبنية - سأبنيها الآن (من دقيقتين لثلاثة) ..."
        try { Build-ErpFrontend -OnLine { param($line) Say $line } }
        catch { throw ("الواجهة غير مبنية وبناءها فشل: " + $_.Exception.Message) }
        if (-not (Test-Path -LiteralPath (Join-Path $FrontendDir "index.html") -PathType Leaf)) {
            throw "الواجهة لم تُبن بعد المحاولة. تأكد من وجود مجلد frontend ثم أعد المحاولة."
        }
    }
    if (-not $StaticDir) { $StaticDir = Join-Path $repoRoot "backend\staticfiles" }
    if (-not (Test-Path -LiteralPath (Join-Path $StaticDir "admin") -PathType Container)) {
        Say "ملفات الإدارة الثابتة غير موجودة - سأشغّل collectstatic ..."
        try {
            $collect = Invoke-ErpManage -Arguments @("collectstatic", "--noinput") -TimeoutSec 900
            if ($collect.ExitCode -ne 0) { throw ((($collect.Error + " " + $collect.Output).Trim())) }
        } catch {
            Say ("تنبيه: collectstatic لم ينجح، وصفحات الإدارة ستظهر بلا تنسيق. السبب: " + $_.Exception.Message)
        }
    }
    $hasStatic = Test-Path -LiteralPath $StaticDir -PathType Container
    if (-not $OutDir) { $OutDir = Join-Path $repoRoot "dist-package\ERP-v3" }
    $OutDir = Assert-ClientPackageOutputPath -Path $OutDir -AllowReplace:$Force
    if (Test-Path -LiteralPath $OutDir) {
        Say ("مسح الحزمة السابقة: " + $OutDir)
        Remove-Item -LiteralPath $OutDir -Recurse -Force
    }

    Say "نسخ الخلفية المترجمة ..."
    Copy-PackageTree -Source $BuildDir -Destination (Join-Path $OutDir "system") -Label "الخلفية" -OnLine $OnLine
    Say "نسخ الواجهة المبنية ..."
    Copy-PackageTree -Source $FrontendDir -Destination (Join-Path $OutDir "system\web") -Label "الواجهة" -OnLine $OnLine
    if ($hasStatic) {
        Say "نسخ الملفات الثابتة ..."
        Copy-PackageTree -Source $StaticDir -Destination (Join-Path $OutDir "system\static") -Label "الثابت" -OnLine $OnLine
    } else {
        Say "تنبيه: لا توجد ملفات ثابتة (collectstatic) - صفحات الإدارة ستظهر بلا تنسيق."
    }

    Say "كتابة ملفات التشغيل ..."
    $systemDir = Join-Path $OutDir "system"
    Set-Content -LiteralPath (Join-Path $OutDir "تشغيل البرنامج.cmd") -Value (Get-ClientEntryCmdText) -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $OutDir "Client-Toolkit.cmd") -Value (Get-ClientToolkitCmdText) -Encoding ASCII
    # مجدول النسخ: لازم يكون في جذر الحزمة. السكربت بيدوّر على backend جنبه،
    # وأداة المالك بتستدعيه من جذر البرنامج — غيابه معناه إن النسخ التلقائي
    # ما اتسجلش على جهاز العميل خالص، والميزة تبقى على الورق بس.
    $schedulerScript = Join-Path $repoRoot "install-backup-scheduler.ps1"
    if (-not (Test-Path -LiteralPath $schedulerScript -PathType Leaf)) {
        throw ("ملف مجدول النسخ ناقص في الريبو: " + $schedulerScript)
    }
    Copy-Item -LiteralPath $schedulerScript -Destination (Join-Path $OutDir "install-backup-scheduler.ps1") -Force
    Say "نسخ مجدول النسخ الاحتياطي: install-backup-scheduler.ps1"
    # وحدات النسخ كمان: من غيرها العميل مش قادر يسجّل المهمة ولا ياخد نسخة يدوية
    foreach ($name in @("Admrail-Common.ps1", "Admrail-Postgres.ps1", "Admrail-Server.ps1", "Admrail-Client.ps1", "Admrail-ClientToolkit.ps1", "Admrail-Backup.ps1", "Admrail-BackupKeyNote.ps1")) {
        $source = Join-Path $toolkitLib $name
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw ("ملف الأداة ناقص: " + $source) }
        $libTarget = Join-Path $systemDir "lib"
        New-Item -ItemType Directory -Force -Path $libTarget | Out-Null
        Copy-Item -LiteralPath $source -Destination (Join-Path $libTarget $name) -Force
    }
    $envExample = Join-Path $repoRoot ".env.example"
    if (Test-Path -LiteralPath $envExample -PathType Leaf) { Copy-Item -LiteralPath $envExample -Destination (Join-Path $systemDir ".env.example") -Force }
    foreach ($folder in @("license", "data\media", "logs")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $systemDir $folder) | Out-Null
    }
    if ($LicenseFile) {
        $licenseTarget = Join-Path $systemDir "license"
        if (Test-Path -LiteralPath $LicenseFile -PathType Leaf) {
            Copy-Item -LiteralPath $LicenseFile -Destination (Join-Path $licenseTarget (Split-Path -Leaf $LicenseFile)) -Force
            Say ("نسخ الترخيص: " + (Split-Path -Leaf $LicenseFile))
        } else {
            Say ("تنبيه: ملف الترخيص غير موجود: " + $LicenseFile)
        }
    }
    # مفتاح تشفير النسخ لهذا العميل: يُولَّد هنا (وقت البناء) ويُكتب داخل
    # الحزمة في system\keys\backup_encryption.key، ويُسجَّل في سجل مفاتيح
    # المالك (عميل ← مفتاح ← تاريخ). الحزمة بلا مفتاح كانت تجعل نسخ العميل
    # بلا مفتاح عند إعادة التثبيت، ومفتاحًا جديدًا مع كل تنصيب.
    try {
        $clientKey = New-ClientPackageBackupKey -Customer $Customer -PackageDir $OutDir
        Say ("مفتاح تشفير النسخ للعميل: " + $clientKey.key_file + " (معرّف " + $clientKey.key_id + ") — مسجَّل عند المالك.")
    } catch {
        # لا نُسقط بناء الحزمة كلها بسببه: البرنامج يولّد مفتاحًا في أول تشغيل،
        # لكن المالك يجب أن يعرف أن المفتاح مش مسجَّل عنده.
        Say ("تحذير: تعذّر توليد/تسجيل مفتاح العميل — " + $_.Exception.Message + " — سيُولَّد في أول تشغيل على جهاز العميل.")
    }

    $clientConfig = [ordered]@{
        exe            = $ExeName
        port           = $Port
        serve_args     = @("serve", "--host", "0.0.0.0", "--port", "{port}")
        migrate_args   = @("migrate", "--noinput")
        backup_args    = @("backup_now")
        run_migrations = $true
        license_check  = [bool]$LicenseCheck
        db_host        = $DbHost
        db_port        = $DbPort
        db_name        = $DbName
        db_user        = $DbUser
        # كلمة سر القاعدة **لا** تُكتب في الحزمة: تُولَّد على جهاز العميل وقت
        # التثبيت وتُحفظ في .env المقفول هناك. الحزمة تحمل كودًا فقط، فلا
        # تحتاج تشفيرًا، ولا تكشف شيئًا على فلاشة أو في إيميل.
        pg_bin         = $PgBin
        customer       = $Customer
    }
    if ($DbPassword) {
        Say "تنبيه: كلمة سر القاعدة لا تُكتب في الحزمة — تُولَّد على جهاز العميل وقت التثبيت." -ForegroundColor Yellow
    }
    ($clientConfig | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $systemDir "client.json") -Encoding UTF8

    $commit = "unknown"
    try { $commit = (& git -C $repoRoot rev-parse --short HEAD 2>$null) } catch { }
    $versionLines = @(
        "ERP-v3 - حزمة العميل",
        ("تاريخ البناء: " + (Get-Date -Format "yyyy-MM-dd HH:mm")),
        ("كوميت الكود: " + $commit),
        ("الملف التنفيذي: " + $ExeName),
        ("العميل: " + $Customer),
        "لا تحتوي هذه الحزمة على أي ملف سورس."
    )
    $versionLines | Set-Content -LiteralPath (Join-Path $systemDir "VERSION.txt") -Encoding UTF8

    Say "تطهير الناتج ..."
    $removed = Remove-PackageForbidden -Path $OutDir
    Say ("أُزيل " + $removed + " عنصرًا ممنوعًا.")

    Say "فحص الحزمة ..."
    $problems = @(Test-ClientPackageTree -Path $OutDir -ExeName $ExeName)
    foreach ($problem in $problems) { Say ("مشكلة: " + $problem) }
    if ($problems.Count -gt 0) {
        throw ("فحص الحزمة فشل (" + $problems.Count + " مشكلة) - لم تُعتبر الحزمة جاهزة.")
    }

    $fileCount = Write-ClientPackageManifest -Path $OutDir
    $files = @(Get-ChildItem -LiteralPath $OutDir -Recurse -File -Force -ErrorAction SilentlyContinue)
    $sizeMb = [math]::Round((($files | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
    $zipPath = $null
    if ($Zip) {
        $zipPath = $OutDir.TrimEnd("\") + ".zip"
        if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
        Say "ضغط الحزمة ..."
        Compress-Archive -Path (Join-Path $OutDir "*") -DestinationPath $zipPath -CompressionLevel Optimal
    }
    Say ("الحزمة جاهزة: " + $OutDir + " (" + $fileCount + " ملف، " + $sizeMb + " ميجابايت)")
    return [pscustomobject]@{
        Path      = $OutDir
        Zip       = $zipPath
        Files     = $fileCount
        SizeMb    = $sizeMb
        Commit    = $commit
        Exe       = $ExeName
        Customer  = $Customer
        License   = ($LicenseFile -and (Test-Path -LiteralPath $LicenseFile -PathType Leaf))
    }
}

function Get-ClientToolkitCmdText {
    return @'
@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Admrail ERP v3 - Client
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0system\lib\Admrail-ClientToolkit.ps1" %*
if errorlevel 1 pause
'@
}
