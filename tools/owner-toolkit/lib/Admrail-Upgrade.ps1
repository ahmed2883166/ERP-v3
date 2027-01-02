#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : تحديث التثبيت والرجوع لإصدار سابق
#
# المشكلة: تسليم إصدار جديد كان يعني استبدال مجلد البرنامج — فيضيع .env
# (أسرار التشفير) والترخيص والمرفقات والنسخ الاحتياطية المكتوبة داخل المجلد.
#
# القاعدة هنا:
#   * التحديث يستبدل الكود فقط، وبيانات العميل تبقى في مكانها.
#   * قبل التحديث: نسخة مشفرة من قاعدة البيانات + لقطة إصدار (كود + .env +
#     ترخيص) خارج مجلد البرنامج.
#   * الرجوع يعيد الكود و.env والترخيص، ويرجّع قاعدة البيانات من نسخة
#     الترقية نفسها — الاثنان معًا، لأن كودًا قديمًا على مخطط جديد أعطال.
#   * كل منطق الملفات في py\erp_upgrade.py (مختبَر)، وهنا التوصيل فقط.
# ============================================================================

function Get-ErpVersionRoot {
    <# مجلد لقطات الإصدارات: خارج مجلد البرنامج دائمًا #>
    param([string]$AppRoot = "")
    $config = Get-ToolkitConfig
    if (-not [string]::IsNullOrWhiteSpace($config.VersionDir)) {
        return (Normalize-BackupPath $config.VersionDir)
    }
    $base = $env:ProgramData
    if ([string]::IsNullOrWhiteSpace($base)) {
        $base = $env:LOCALAPPDATA
    }
    if ([string]::IsNullOrWhiteSpace($base)) {
        $base = [System.IO.Path]::GetTempPath()
    }
    return (Join-Path (Join-Path $base "Admrail") "Versions")
}

function Set-ErpVersionRoot {
    param([string]$Path)
    $config = Get-ToolkitConfig
    $config | Add-Member -NotePropertyName VersionDir -NotePropertyValue ([string]$Path) -Force
    Save-ToolkitConfig -Config $config
    return (Get-ErpVersionRoot)
}

function Get-ErpVersionKeep {
    <# عدد الإصدارات المحفوظة للرجوع (افتراضي 3، قابل للتغيير من الإعداد) #>
    $config = Get-ToolkitConfig
    $value = 0
    if ($config.PSObject.Properties.Name -contains "VersionKeep") {
        $value = [int]$config.VersionKeep
    }
    if ($value -lt 1) { $value = 3 }
    return $value
}

function Set-ErpVersionKeep {
    param([int]$Keep = 3)
    if ($Keep -lt 1) { throw "عدد الإصدارات المحفوظة لازم يكون 1 على الأقل." }
    $config = Get-ToolkitConfig
    $config | Add-Member -NotePropertyName VersionKeep -NotePropertyValue $Keep -Force
    Save-ToolkitConfig -Config $config
    return $Keep
}

function Get-ErpUpgradeScript {
    <#
      مساعد التحديث من مسار ثابت **خارج** مجلد البرنامج: %ProgramData%\Admrail\Helper.
      السبب: الأداة شغالة من جوه التثبيت اللي بتتحدّث. لما المساعد كان يُقرأ من
      tools\owner-toolkit\py، أي فشل في نص التحديث كان ممكن يخلّي المساعد نفسه
      ناقصًا فيصير الرجوع مستحيلًا («مساعد التحديث مفقود»). نسخة ثابتة بره
      التثبيت تعني أن الرجوع يعمل حتى لو ملفات الأداة اتشالت.
    #>
    $source = Join-Path (Split-Path -Parent $PSScriptRoot) "py\erp_upgrade.py"
    $base = $env:ProgramData
    if ([string]::IsNullOrWhiteSpace($base)) { $base = $env:LOCALAPPDATA }
    if ([string]::IsNullOrWhiteSpace($base)) { return $source }
    $stableDir = Join-Path (Join-Path $base "Admrail") "Helper"
    $stable = Join-Path $stableDir "erp_upgrade.py"
    try {
        if (-not (Test-Path -LiteralPath $stableDir -PathType Container)) {
            New-Item -ItemType Directory -Force -Path $stableDir | Out-Null
        }
        $needsCopy = $true
        if ((Test-Path -LiteralPath $stable -PathType Leaf) -and (Test-Path -LiteralPath $source -PathType Leaf)) {
            $needsCopy = ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne
                          (Get-FileHash -LiteralPath $stable -Algorithm SHA256).Hash)
        }
        if ($needsCopy -and (Test-Path -LiteralPath $source -PathType Leaf)) {
            Copy-Item -LiteralPath $source -Destination $stable -Force
            Write-ToolkitLog ("نسخة ثابتة من مساعد التحديث: " + $stable)
        }
    } catch {
        Write-ToolkitLog ("تعذّر تحديث النسخة الثابتة من مساعد التحديث: " + $_.Exception.Message) "WARN"
    }
    if (Test-Path -LiteralPath $stable -PathType Leaf) { return $stable }
    return $source
}

function Invoke-ErpUpgradeHelper {
    <# تشغيل مساعد التحديث وإرجاع كائن JSON. أي خروج غير صفري = استثناء بالرسالة العربية. #>
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [int]$TimeoutSec = 900
    )
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» أولًا." }
    $script = Get-ErpUpgradeScript
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "مساعد التحديث مفقود: $script" }
    $result = Invoke-Process -FilePath $python -Arguments (@($script) + $Arguments) -Environment @{ PYTHONIOENCODING = "utf-8"; PYTHONUTF8 = "1" } -TimeoutSec $TimeoutSec
    if ($null -eq $result) { throw "لم يرجع مساعد التحديث أي نتيجة." }
    if ($result.ExitCode -ne 0) {
        $message = (($result.Error + " " + $result.Output).Trim())
        if ([string]::IsNullOrWhiteSpace($message)) { $message = "فشل مساعد التحديث (كود " + $result.ExitCode + ")." }
        throw $message
    }
    $text = [string]$result.Output
    if ([string]::IsNullOrWhiteSpace($text)) { throw "خرج مساعد التحديث فارغًا." }
    try { return ($text | ConvertFrom-Json) } catch { throw ("خرج مساعد التحديث غير مفهوم: " + $text) }
}

function Resolve-ErpPackageSource {
    <#
      مسار الحزمة كما كتبه أو اختاره المالك ← كائن منظّف:
      Kind (zip|folder)، Path (الملف أو المجلد كما هو)، Root (جذر التثبيت
      داخل الحزمة)، Shape (source|client)، Note (تصحيح يُعرض للمالك).

      التنظيف نفسه في py\erp_upgrade.py (مختبَر): علامات تنصيص من «نسخ كمسار»،
      مسافات وشرطة أخيرة، مجلد `backend` بدل الجذر، ملف `manage.py`، أو مجلد
      يغلّف الحزمة. أي رفض يرجع برسالة عربية من بايثون تشرح السبب.
    #>
    param([Parameter(Mandatory = $true)][string]$Source)
    $resolved = Invoke-ErpUpgradeHelper -Arguments @("resolve", "--source", $Source) -TimeoutSec 120
    if (-not $resolved) { throw ("تعذّر قراءة مسار الحزمة: " + $Source) }
    if (-not $resolved.Kind) { throw ("مساعد التحديث لم يرجع نوع الحزمة: " + $Source) }
    return $resolved
}

function Get-ErpTargetLayout {
    <# شكل التثبيت المستهدف: مصدر (backend\manage.py) أو حزمة (system\client.json) #>
    param([Parameter(Mandatory = $true)][string]$Target)
    $root = [System.IO.Path]::GetFullPath($Target)
    if (Test-Path -LiteralPath (Join-Path $root "backend\manage.py") -PathType Leaf) {
        return [pscustomobject]@{ Root = $root; Shape = "source"; AppRoot = $root; EnvPath = (Join-Path $root ".env") }
    }
    $system = Join-Path $root "system"
    if (Test-Path -LiteralPath (Join-Path $system "client.json") -PathType Leaf) {
        # نفس قاعدة erp_upgrade.py (env_path): `.env` في الجذر له الأولوية،
        # ثم `system\.env`. القاعدتان متطابقتان عمدًا، وأي اختلاف بينهما يعني
        # أن الأداة تنسخ ملفًا وتتحقق من آخر.
        $clientEnv = Join-Path $root ".env"
        if (-not (Test-Path -LiteralPath $clientEnv -PathType Leaf)) { $clientEnv = Join-Path $system ".env" }
        return [pscustomobject]@{ Root = $root; Shape = "client"; AppRoot = $system; EnvPath = $clientEnv }
    }
    # الحزمة المترجمة قد تكون جذرها هو system نفسه
    if (Test-Path -LiteralPath (Join-Path $root "client.json") -PathType Leaf) {
        return [pscustomobject]@{ Root = (Split-Path -Parent $root); Shape = "client"; AppRoot = $root; EnvPath = (Join-Path $root ".env") }
    }
    throw ("المسار ليس تثبيت ERP-v3: لا backend\manage.py ولا system\client.json — " + $root)
}

function Get-ErpInstalledVersion {
    <#
      إصدار التثبيت الحالي من VERSION.txt — نفس قاعدة بايثون (_read_version):
      أول سطر غير فاضي في VERSION.txt في الجذر أو system\. فاضي = مفيش ملف.
    #>
    param([Parameter(Mandatory = $true)]$Layout)
    foreach ($candidate in @((Join-Path $Layout.Root "VERSION.txt"), (Join-Path $Layout.AppRoot "VERSION.txt"))) {
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        try {
            foreach ($line in @(Get-Content -LiteralPath $candidate -Encoding UTF8 -TotalCount 4)) {
                if (-not [string]::IsNullOrWhiteSpace($line)) { return $line.Trim() }
            }
        } catch { }
    }
    return ""
}

function Get-ErpPackageFrontendInfo {
    <#
      ماذا تحمل الحزمة بخصوص الواجهة؟
        HasPackageJson = فيها frontend\package.json (تثبيت بشكل المصدر)
        HasBuiltDist   = فيها frontend\dist\index.html (واجهة مبنية جاهزة)
        NodeRange      = engines.node من package.json لو موجود
        Unknown        = تعذّرت قراءة الحزمة (ZIP تالف/مقفول) — ساعتها لا نحكم
      يقبل مجلدًا أو ZIP بأي مجلد غلاف. الغرض: نعرف **قبل** أي نسخة قاعدة أو
      تغيير إن كان التحديث محتاج بناء واجهة (وبالتالي Node) أم لا — الحزمة اللي
      فيها واجهة مبنية مالهاش دعوة بـNode أصلًا.
    #>
    param([Parameter(Mandatory = $true)][string]$Path)
    $info = [pscustomobject]@{ HasPackageJson = $false; HasBuiltDist = $false; NodeRange = ""; Unknown = $false }
    if (Test-Path -LiteralPath $Path -PathType Container) {
        $roots = @($Path)
        foreach ($child in @(Get-ChildItem -LiteralPath $Path -Directory -ErrorAction SilentlyContinue)) { $roots += $child.FullName }
        foreach ($root in $roots) {
            $packageJson = Join-Path (Join-Path $root "frontend") "package.json"
            $index = Join-Path (Join-Path (Join-Path $root "frontend") "dist") "index.html"
            if (-not $info.HasPackageJson -and (Test-Path -LiteralPath $packageJson -PathType Leaf)) {
                $info.HasPackageJson = $true
                try { $info.NodeRange = Get-FrontendNodeRangeFromJson -Json (Get-Content -LiteralPath $packageJson -Raw -Encoding UTF8) } catch { $info.NodeRange = "" }
            }
            if (Test-Path -LiteralPath $index -PathType Leaf) { $info.HasBuiltDist = $true }
        }
        return $info
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $info }
    if (-not $Path.ToLowerInvariant().EndsWith(".zip")) { return $info }
    try { Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue } catch { }
    $archive = $null
    try {
        $archive = [System.IO.Compression.ZipFile]::OpenRead($Path)
        $packageEntry = $null
        foreach ($entry in $archive.Entries) {
            $name = ($entry.FullName -replace "\\", "/").ToLowerInvariant()
            if ($name.EndsWith("frontend/dist/index.html")) { $info.HasBuiltDist = $true }
            if ($name.EndsWith("frontend/package.json")) {
                # الأقرب للجذر (أقل شرطات) هو package.json الحقيقي لا نسخة داخل node_modules
                if ($null -eq $packageEntry -or $name.Split("/").Count -lt $packageEntry.FullName.Split("/").Count) { $packageEntry = $entry }
            }
        }
        if ($packageEntry) {
            $info.HasPackageJson = $true
            try {
                $stream = $packageEntry.Open()
                $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
                $text = $reader.ReadToEnd()
                $reader.Dispose()
                $stream.Dispose()
                $info.NodeRange = Get-FrontendNodeRangeFromJson -Json $text
            } catch { $info.NodeRange = "" }
        }
    } catch {
        # مش قادرين نقرأ الأرشيف: لا نحكم، والفحص العادي في خطوة البناء يشتغل
        $info.Unknown = $true
    } finally {
        if ($archive) { $archive.Dispose() }
    }
    return $info
}

function Restore-HeldFrontend {
    <#
      إرجاع الواجهة المبنية المحفوظة على جنب إلى مكانها بعد بناء فاشل.
      تُرجع $true لو رجعت الواجهة (index.html موجود) وإلا $false.
    #>
    param([string]$Hold, [string]$DistPath)
    if ([string]::IsNullOrWhiteSpace($Hold) -or [string]::IsNullOrWhiteSpace($DistPath)) { return $false }
    try {
        if (-not (Test-Path -LiteralPath $Hold -PathType Container)) { return $false }
        if (Test-Path -LiteralPath $DistPath) { Remove-Item -LiteralPath $DistPath -Recurse -Force -ErrorAction SilentlyContinue }
        Move-Item -LiteralPath $Hold -Destination $DistPath -Force
        return (Test-Path -LiteralPath (Join-Path $DistPath "index.html") -PathType Leaf)
    } catch {
        Write-ToolkitLog ("تعذّر إرجاع الواجهة القديمة من الحفظ الجانبي: " + $_.Exception.Message) "WARN"
        return $false
    }
}

function Get-ErpUpdateJournal {
    <#
      سجل التحديث الجاري — نفس مكانه في erp_upgrade.py: مجلد النسخ داخل
      التثبيت (source: backend\backups، client: system\data\backups).
      state: in-progress / failed / done / recovered.
    #>
    param([Parameter(Mandatory = $true)]$Layout)
    $dir = if ($Layout.Shape -eq "client") { Join-Path $Layout.AppRoot "data\backups" } else { Join-Path $Layout.Root "backend\backups" }
    $path = Join-Path $dir ".upgrade-journal.json"
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    try { return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch {
        # الملف موجود ومش مقروء: الحالة مجهولة فعلًا — مش «مفيش تحديث».
        return [pscustomobject]@{ state = "corrupt"; snapshot = ""; path = $path }
    }
}

function Clear-ErpPythonCache {
    <#
      مسح __pycache__ و*.pyc تحت مجلد. بعد الرجوع بيفضل pyc اتعمل من الكود
      الجديد (مجلد __pycache__ محفوظ ومش بيتمسح في الرجوع)؛ مسحه بيقصّر أول
      إقلاع ويمنع أي التباس بين كودين. ملفات مولّدة بحتة: تُحذف بلا خسارة.
    #>
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) { return 0 }
    $removed = 0
    foreach ($dir in @(Get-ChildItem -LiteralPath $Path -Recurse -Directory -Filter "__pycache__" -Force -ErrorAction SilentlyContinue)) {
        try { Remove-Item -LiteralPath $dir.FullName -Recurse -Force -ErrorAction SilentlyContinue; $removed++ } catch { }
    }
    foreach ($file in @(Get-ChildItem -LiteralPath $Path -Recurse -File -Filter "*.pyc" -Force -ErrorAction SilentlyContinue)) {
        try { Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue; $removed++ } catch { }
    }
    return $removed
}

function Repair-ErpInterruptedUpdate {
    <#
      تحديث انقطع في منتصف نسخ الملفات (كهرباء/قتل العملية) بيسيب التثبيت بكود
      مختلط، وأي نسخ جديد فوقه بيخليه أسوأ — و`apply` بيرفض ويطلب أمر بايثون
      يدويًا (كان طريقًا مسدودًا للمالك). هنا نرجّعه من اللقطة المسجّلة في السجل
      نفسها. ترجع $null لو مفيش حاجة تسترجعها.
    #>
    param([Parameter(Mandatory = $true)]$Layout, [scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $journal = Get-ErpUpdateJournal -Layout $Layout
    if (-not $journal) { return $null }
    $state = [string]$journal.state
    if ($state -eq "done" -or $state -eq "recovered") { return $null }
    if ([string]::IsNullOrWhiteSpace([string]$journal.snapshot)) {
        throw "التحديث انقطع قبل تسجيل لقطة الإصدار — مفيش نسخة كود تُرجَع تلقائيًا. استخدم «الرجوع لآخر إصدار محفوظ» أو حدّد اللقطة صراحةً."
    }
    $running = Get-ErpProcessState -Name "backend"
    if ($running) {
        Say "إيقاف البرنامج قبل استرجاع التحديث المنقطع ..."
        Stop-ErpServer -OnLine $OnLine
    }
    Say ("تحديث سابق انقطع (" + $state + ") — استرجاع الكود من اللقطة المسجّلة: " + [string]$journal.snapshot)
    $result = Invoke-ErpUpgradeHelper -Arguments @("recover", "--install", $Layout.Root)
    if ($result.nothing_to_do) {
        Say "مفيش حاجة تسترجعها — التحديث مكتمل أصلًا."
        return $null
    }
    Say ("اترجّع من اللقطة: ملفات مستعادة " + $result.restored + " — محذوفة " + $result.removed_count)
    $cacheRemoved = Clear-ErpPythonCache -Path $Layout.Root
    if ($cacheRemoved -gt 0) { Say ("مُسح " + $cacheRemoved + " من مخلّفات Python (__pycache__/*.pyc).") }
    Set-ErpRestartWarmup -Reason "استرجاع تحديث منقطع"
    return $result
}

function Show-ErpOldRollbackDatabases {
    <#
      قواعد الرجوع القديمة (<db>_before_<stamp> / <db>_rollback_<stamp>) بتتجمّع
      بعد كل رجوع. الأداة كانت بتحذفها تلقائيًا، وده غلط: قاعدة الرجوع هي شبكة
      أمان العميل، وحذفها قراره هو مش قرار الأداة — خصوصًا إن الرجوع نفسه هو
      اللي بيحتاجها. هنا بنعرضها بالاسم والحجم، ونقول إزاي تتحذف يدويًا.
    #>
    param([Parameter(Mandatory = $true)][string]$Database, [string]$Keep = "", [scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $items = @()
    try { $items = @(Get-PgDatabaseList -ActiveDatabase $Database) } catch {
        Write-ToolkitLog ("تعذّر قراءة قائمة القواعد لعرض قواعد الرجوع القديمة: " + $_.Exception.Message) "WARN"
        return @()
    }
    $prefixes = @(($Database + "_before_"), ($Database + "_rollback_"))
    $old = @($items | Where-Object {
            $name = [string]$_.Name
            if ($name -eq $Database -or $name -eq $Keep) { return $false }
            $match = @($prefixes | Where-Object { $name.StartsWith($_, [System.StringComparison]::OrdinalIgnoreCase) })
            return ($match.Count -gt 0)
        })
    if ($old.Count -eq 0) { return @() }
    $labels = @($old | ForEach-Object {
            $name = [string]$_.Name
            if ($_.Size) { $name + " (" + [string]$_.Size + ")" } else { $name }
        })
    Say ("تنبيه: فيه " + $old.Count + " قاعدة رجوع قديمة على القرص: " + ($labels -join "، ") + ".")
    Say "مش هتتحذف تلقائيًا — قاعدة الرجوع شبكة أمان. لو مش محتاجها، امسحها بنفسك من تبويب قاعدة البيانات."
    return @($old | ForEach-Object { [string]$_.Name })
}

function Get-ErpTargetEnvironment {
    <# بيئة تشغيل أمر Django للتثبيت المستهدف (لا تعتمد على جذر الأداة) #>
    param($Layout)
    $envMap = @{}
    $values = Read-EnvFile -Path $Layout.EnvPath
    foreach ($key in $values.Keys) {
        $envMap[$key] = [string]$values[$key]
    }
    $envMap["PYTHONUTF8"] = "1"
    $envMap["PYTHONIOENCODING"] = "utf-8"
    # نفس سبب Get-ErpEnvironment: بلا ده خرج manage.py بيوصل متأخر أو متقطع،
    # فيبان إن الترحيل واقف وهو شغال.
    $envMap["PYTHONUNBUFFERED"] = "1"
    if ($Layout.Shape -eq "client") {
        $envMap["ENV_FILE"] = $Layout.EnvPath
        $envMap["FRONTEND_DIST"] = (Join-Path $Layout.AppRoot "web")
        $envMap["ERP_STATIC_ROOT"] = (Join-Path $Layout.AppRoot "static")
        $envMap["ERP_MEDIA_ROOT"] = (Join-Path $Layout.AppRoot "data\media")
    }
    return $envMap
}

function Invoke-ErpTargetManage {
    <# تشغيل أمر Django داخل التثبيت المستهدف: بايثون في وضع المصدر، الملف التنفيذي في وضع الحزمة #>
    param(
        [Parameter(Mandatory = $true)]$Layout,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [scriptblock]$OnLine,
        [int]$TimeoutSec = 3600
    )
    if ($Layout.Shape -eq "client") {
        $config = Get-Content -LiteralPath (Join-Path $Layout.AppRoot "client.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $exeName = if ($config.exe) { [string]$config.exe } else { "erp-backend.exe" }
        $file = Join-Path $Layout.AppRoot $exeName
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw ("الملف التنفيذي غير موجود: " + $file) }
        $all = $Arguments
        $workdir = $Layout.AppRoot
    } else {
        $file = Get-PythonExe -AppRoot $Layout.AppRoot
        if (-not $file) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» أولًا." }
        $all = @("manage.py") + $Arguments
        $workdir = Join-Path $Layout.AppRoot "backend"
    }
    $environment = Get-ErpTargetEnvironment -Layout $Layout
    # نفس عقد النتيجة في كل المسارات: ExitCode/Output/Error موجودين دائمًا —
    # الرسالة اللي بتتبني على `$result.Output` مابقتش تقع على $null.
    if ($OnLine) {
        return (Complete-ErpProcessResult -Result (Invoke-ProcessLive -FilePath $file -Arguments $all -WorkingDirectory $workdir -Environment $environment -OnLine $OnLine -TimeoutSec $TimeoutSec))
    }
    return (Complete-ErpProcessResult -Result (Invoke-Process -FilePath $file -Arguments $all -WorkingDirectory $workdir -Environment $environment -TimeoutSec $TimeoutSec))
}

function Get-ErpFingerprintScript {
    return (Join-Path (Split-Path -Parent $PSScriptRoot) "py\erp_fingerprint.py")
}

function Get-ErpTrialBalance {
    <#
      بصمة ميزان المراجعة من كود التثبيت المستهدف نفسه (قبل التحديث وبعده).
      لا ترمي استثناءًا أبدًا: فشلها معلومة ناقصة، وليس سببًا لإيقاف تحديث
      سليم — لكنها حين تنجح فهي الدليل الرقمي أن أرقام العميل لم تتغيّر.
    #>
    param(
        [Parameter(Mandatory = $true)]$Layout,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if ($Layout.Shape -ne "source") { return $null }
    try {
        $script = Get-ErpFingerprintScript
        if (-not (Test-Path -LiteralPath $script -PathType Leaf)) {
            Say ("تنبيه: مساعد بصمة الميزان مفقود: " + $script)
            return $null
        }
        $python = Get-PythonExe -AppRoot $Layout.AppRoot
        if (-not $python) { Say "تنبيه: بايثون غير موجود — تعذّر حساب ميزان المراجعة."; return $null }
        $result = Invoke-Process -FilePath $python -Arguments @($script, "--install", $Layout.Root) -Environment (Get-ErpTargetEnvironment -Layout $Layout) -TimeoutSec 600
        if ($null -eq $result -or $result.ExitCode -ne 0) {
            $detail = if ($result) { (($result.Error + " " + $result.Output).Trim()) } else { "لا نتيجة" }
            if ([string]::IsNullOrWhiteSpace($detail)) { $detail = ("خرج بلا أي نص (كود الخروج " + [int]$result.ExitCode + ").") }
            # السبب الحقيقي يتعرض ويتسجل: «ميزان المراجعة غير متاح» بلا سبب
            # تنبيه ميت — المالك مش عارف هل المشكلة في بايثون ولا الاتصال ولا الكود.
            Say ("تنبيه: تعذّر حساب ميزان المراجعة — " + $detail)
            Write-ToolkitLog ("تعذّر حساب ميزان المراجعة: " + $detail) "WARN"
            return $null
        }
        $text = [string]$result.Output
        if ([string]::IsNullOrWhiteSpace($text)) {
            Say "تنبيه: تعذّر حساب ميزان المراجعة — الأمر رجع بلا أي بيانات."
            return $null
        }
        return ($text | ConvertFrom-Json)
    } catch {
        Say ("تنبيه: تعذّر حساب ميزان المراجعة — " + $_.Exception.Message)
        Write-ToolkitLog ("تعذّر حساب ميزان المراجعة: " + $_.Exception.Message) "WARN"
        return $null
    }
}

function Get-ErpMigrationCount {
    <#
      عدد الترحيلات المطبَّقة على قاعدة التثبيت (من django_migrations) — قبل
      الترحيل وبعده، فيظهر للمالك رقم لا كلمة. لا ترمي استثناءًا: غياب الرقم
      لا يوقف تحديثًا سليمًا.
    #>
    param(
        [Parameter(Mandatory = $true)]$Layout,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if ($Layout.Shape -ne "source") { return $null }
    try {
        $script = Get-ErpFingerprintScript
        if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { return $null }
        $python = Get-PythonExe -AppRoot $Layout.AppRoot
        if (-not $python) { return $null }
        $result = Invoke-Process -FilePath $python -Arguments @($script, "--install", $Layout.Root, "--migrations") -Environment (Get-ErpTargetEnvironment -Layout $Layout) -TimeoutSec 300
        if ($null -eq $result -or $result.ExitCode -ne 0) {
            Write-ToolkitLog ("تعذّر قراءة عدد الترحيلات: " + (($result.Error + " " + $result.Output).Trim())) "WARN"
            return $null
        }
        $text = [string]$result.Output
        if ([string]::IsNullOrWhiteSpace($text)) { return $null }
        return ($text | ConvertFrom-Json)
    } catch {
        Write-ToolkitLog ("تعذّر قراءة عدد الترحيلات: " + $_.Exception.Message) "WARN"
        return $null
    }
}

function Get-ErpMigrationSummary {
    <# سطر الترحيلات الذي يراه المالك: «الترحيلات: 519 → 536» أو «لا توجد ترحيلات جديدة». #>
    param($Before, $After)
    if (-not $Before -or -not $After) {
        return [pscustomobject]@{ Available = $false; Changed = $false; Line = "الترحيلات: تعذّر قراءة العدد" }
    }
    $beforeCount = [int]$Before.migrations
    $afterCount = [int]$After.migrations
    if ($afterCount -eq $beforeCount) {
        return [pscustomobject]@{
            Available = $true; Changed = $false; Before = $beforeCount; After = $afterCount
            Line = ("الترحيلات: " + $afterCount + " — لا توجد ترحيلات جديدة، قاعدة البيانات محدّثة.")
        }
    }
    return [pscustomobject]@{
        Available = $true; Changed = $true; Before = $beforeCount; After = $afterCount
        Line = ("الترحيلات: " + $beforeCount + " → " + $afterCount + " (جديد: " + ($afterCount - $beforeCount) + ")")
    }
}

function Compare-ErpTrialBalance {
    <# مقارنة بصمتين: هل تغيّر ميزان المراجعة، وما الحقول التي تغيّرت بالضبط #>
    param($Before, $After)
    if (-not $Before -or -not $After) {
        return [pscustomobject]@{ Available = $false; Changed = $false; Detail = "بصمة ميزان المراجعة غير متاحة" }
    }
    $changed = ([string]$Before.digest -ne [string]$After.digest)
    $detail = "ميزان المراجعة لم يتغيّر"
    if ($changed) {
        $differences = @()
        $labels = [ordered]@{
            entries = "عدد القيود"; posted_entries = "القيود المرحّلة"; lines = "عدد السطور"
            debit_total = "إجمالي المدين"; credit_total = "إجمالي الدائن"; accounts = "عدد الحسابات"
        }
        foreach ($key in $labels.Keys) {
            $beforeValue = $Before.PSObject.Properties[$key]
            $afterValue = $After.PSObject.Properties[$key]
            $b = if ($beforeValue) { [string]$beforeValue.Value } else { "" }
            $a = if ($afterValue) { [string]$afterValue.Value } else { "" }
            if ($b -ne $a) { $differences += ($labels[$key] + ": " + $b + " ← " + $a) }
        }
        $detail = "ميزان المراجعة تغيّر بعد التحديث"
        if ($differences.Count -gt 0) { $detail = $detail + " — " + ($differences -join "؛ ") }
    }
    return [pscustomobject]@{
        Available    = $true
        Changed      = $changed
        BeforeDigest = [string]$Before.digest
        AfterDigest  = [string]$After.digest
        Detail       = $detail
        Before       = $Before
        After        = $After
    }
}

function Get-LastUpdateReport {
    <# أحدث تقرير تحديث محفوظ في مجلد الإصدارات (مع مساره) — أو $null. #>
    param([string]$VersionsRoot)
    if (-not $VersionsRoot) { $VersionsRoot = Get-ErpVersionRoot }
    # الأرشيف الدائم أولًا: التقرير يبقى بعد تدوير اللقطات.
    $reports = Join-Path $VersionsRoot "reports"
    if (Test-Path -LiteralPath $reports -PathType Container) {
        $archived = @(Get-ChildItem -LiteralPath $reports -Filter "update-*.json" -File -ErrorAction SilentlyContinue | Sort-Object -Property Name -Descending)
        foreach ($file in $archived) {
            try {
                $report = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
                return [pscustomobject]@{ Report = $report; Path = $file.FullName; Folder = $reports; Archived = $true }
            } catch {
                continue
            }
        }
    }
    $history = Get-ErpUpgradeHistory -VersionsRoot $VersionsRoot
    foreach ($version in $history.versions) {
        $path = Join-Path $version.path "update-report.json"
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        try {
            $report = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            return [pscustomobject]@{ Report = $report; Path = $path; Folder = $version.path }
        } catch {
            continue
        }
    }
    return $null
}

function Format-UpdateReport {
    <# نص التقرير الذي يقرأه المالك: وقت، ترحيلات قبل/بعد، ميزان المراجعة، النتيجة. #>
    param($Entry)
    if (-not $Entry -or -not $Entry.Report) { return "مفيش تقرير تحديث محفوظ لسه." }
    $r = $Entry.Report
    $lines = @()
    $lines += ("وقت التحديث: " + [string]$r.finished_at)
    if ($r.ok) { $lines += "النتيجة: نجح" } else { $lines += ("النتيجة: فشل" + $(if ($r.step) { " في خطوة «" + [string]$r.step + "»" } else { "" })) }
    if ($r.migrations) {
        if ($r.migrations.Available) {
            if ($r.migrations.Changed) { $lines += ("الترحيلات: " + $r.migrations.Before + " → " + $r.migrations.After + " (جديد: " + ([int]$r.migrations.After - [int]$r.migrations.Before) + ")") }
            else { $lines += ("الترحيلات: " + $r.migrations.After + " — لا توجد ترحيلات جديدة، قاعدة البيانات محدّثة.") }
        } else { $lines += "الترحيلات: تعذّر قراءة العدد" }
    }
    if ($r.trial_balance) {
        if ($r.trial_balance.Available) {
            $lines += ("ميزان المراجعة: " + [string]$r.trial_balance.Detail)
            if ($r.trial_balance.After) { $lines += ("  مدين " + $r.trial_balance.After.debit_total + " / دائن " + $r.trial_balance.After.credit_total + " — " + $r.trial_balance.After.entries + " قيد") }
        } else { $lines += "ميزان المراجعة: لم تتوفر المقارنة" }
    }
    if ($null -ne $r.frontend_built) { $lines += ("الواجهة: " + $(if ($r.frontend_built) { "اتبنيت في هذا التحديث" } else { "مبنية داخل الحزمة" })) }
    if ($null -ne $r.restarted) { $lines += ("التشغيل بعد التحديث: " + $(if ($r.restarted) { "البرنامج اشتغل" } else { "لم يشتغل" })) }
    if ($r.error) { $lines += ("السبب: " + [string]$r.error) }
    if ($r.rolled_back) { $lines += "الرجوع: تم إرجاع الإصدار السابق تلقائيًا" }
    if ($r.backup) { $lines += ("نسخة قاعدة البيانات: " + [string]$r.backup) }
    # اللوج المذكور في التقرير قد يكون داخل لقطة انمسحت بالتدوير: نقرأ نسخة
    # الأرشيف الدائم بنفس الاسم بدل عرض مسار غير موجود.
    $logPath = [string]$r.log
    if ($Entry.Path -and (-not $logPath -or -not (Test-Path -LiteralPath $logPath -PathType Leaf))) {
        $sibling = [System.IO.Path]::ChangeExtension([string]$Entry.Path, ".log")
        if (Test-Path -LiteralPath $sibling -PathType Leaf) { $logPath = $sibling }
    }
    $lines += ("لوج كامل: " + $logPath)
    $lines += ("مجلد التقرير: " + [string]$Entry.Folder)
    if ($Entry.Archived) { $lines += "التقرير محفوظ في أرشيف دائم (مش بيتحذف مع تدوير اللقطات)." }
    return ($lines -join [Environment]::NewLine)
}

function Get-ErpUpgradeHistory {
    <# لقطات الإصدارات المتاحة للرجوع (وبالتثبيت: لقطات تثبيت واحد فقط) #>
    param([string]$VersionsRoot, [string]$Target = "")
    if (-not $VersionsRoot) { $VersionsRoot = Get-ErpVersionRoot }
    if (-not (Test-Path -LiteralPath $VersionsRoot -PathType Container)) {
        return [pscustomobject]@{ versions = @(); count = 0; root = $VersionsRoot }
    }
    $payload = Invoke-ErpUpgradeHelper -Arguments @("list", "--versions", $VersionsRoot)
    $payload | Add-Member -NotePropertyName root -NotePropertyValue $VersionsRoot -Force
    if (-not [string]::IsNullOrWhiteSpace($Target)) {
        $wanted = ([System.IO.Path]::GetFullPath($Target)).TrimEnd("\")
        $mine = @($payload.versions | Where-Object {
                $_.meta -and ($_.meta.PSObject.Properties.Name -contains "install") -and $_.meta.install -and
                [string]::Equals(([System.IO.Path]::GetFullPath([string]$_.meta.install)).TrimEnd("\"), $wanted, [System.StringComparison]::OrdinalIgnoreCase)
            })
        $payload = [pscustomobject]@{ versions = $mine; count = $mine.Count; root = $VersionsRoot }
    }
    return $payload
}

function Get-RelativePathUnder {
    <#
      مسار نسبي من مجلد أساس إلى مسار داخله — بديل متوافق مع PowerShell 5.1.
      [System.IO.Path]::GetRelativePath موجود في .NET Core (pwsh 6+) فقط؛ على
      5.1 يرمي: Method invocation failed ... does not contain a method named
      'GetRelativePath'. الحساب هنا بالنص: GetFullPath ثم قص البادئة بعد التأكد
      أن المسار تحت الجذر فعلًا (وإلا استثناء صريح لا مسار غلط صامت).
      المسافات والعربي لا تؤثر: لا تقسيم يدوي ولا Uri.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Base,
        [Parameter(Mandatory = $true)][string]$Path
    )
    $baseFull = ([System.IO.Path]::GetFullPath($Base)).TrimEnd("\", "/")
    $pathFull = [System.IO.Path]::GetFullPath($Path)
    if ([string]::Equals($pathFull.TrimEnd("\", "/"), $baseFull, [System.StringComparison]::OrdinalIgnoreCase)) { return "" }
    $prefix = $baseFull + [System.IO.Path]::DirectorySeparatorChar
    if (-not $pathFull.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw ("المسار ليس داخل المجلد الأساس: " + $Path)
    }
    return $pathFull.Substring($prefix.Length)
}

function Set-Utf8NoBomText {
    <#
      كتابة ملف UTF-8 بلا BOM. `Set-Content -Encoding UTF8` على 5.1 يكتب BOM،
      وعلى pwsh 6+ لا يكتبه — فملف JSON يكتبه صاحب الأداة على 5.1 يصل لمساعد
      Python ومعه BOM، وjson.loads يرفضه («Unexpected UTF-8 BOM»)، فتضيع بيانات
      اللقطة (install / db_backup) من قائمة الرجوع. الكتابة هنا صريحة بلا BOM
      على النسختين، أي نفس البايتات التي ينتجها CI على pwsh.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [AllowEmptyString()][string]$Text
    )
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function Protect-ErpSnapshotSecrets {
    <#
      أسرار اللقطة: `.env` يُشفّر بمفتاح النسخ نفسه إن كان مضبوطًا، ثم تُقيَّد
      صلاحيات مجلد اللقطات. لو التشفير غير متاح: تقييد صلاحيات + تحذير صريح
      أن اللقطة غير مشفّرة (بدل ادعاء حماية غير موجودة).
    #>
    param([Parameter(Mandatory = $true)][string]$Snapshot, [scriptblock]$OnLine, [string]$EnvPath = "")
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $result = [pscustomobject]@{ Encrypted = $false; Restricted = $false; Files = @(); Failed = @() }
    $snapshotKey = ""
    if (-not [string]::IsNullOrWhiteSpace($EnvPath)) { $snapshotKey = [string](Get-EnvValue -Key "BACKUP_ENCRYPTION_KEY" -Path $EnvPath) }
    # شكل المصدر: install\.env — شكل الحزمة المترجمة: install\system\.env.
    # الاثنان يُشفّران؛ الأول وحده كان يترك .env الحزمة صريحًا في اللقطة.
    foreach ($relative in @(
            (Join-Path "install" ".env"),
            (Join-Path "install" ".env.local"),
            (Join-Path (Join-Path "install" "system") ".env"),
            (Join-Path (Join-Path "install" "system") ".env.local")
        )) {
        $envFile = Join-Path $Snapshot $relative
        if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) { continue }
        $relative = Get-RelativePathUnder -Base $Snapshot -Path $envFile
        try {
            $sealed = $envFile + ".enc"
            # مفتاح التشفير من .env **التثبيت المستهدف** لا من أداة المالك: لقطة
            # عميل تُشفَّر بمفتاح العميل، وإلا لم تُقرأ على جهازه عند الرجوع.
            $sealed = $envFile + ".enc"
            $null = Invoke-ErpBackupHelper -Arguments @("encrypt", $envFile, $sealed) -TimeoutSec 300 -BackupKey $snapshotKey
            if (Test-Path -LiteralPath $sealed -PathType Leaf) {
                Remove-Item -LiteralPath $envFile -Force
                $result.Encrypted = $true
                $result.Files += $relative
                Say ("أسرار اللقطة اتشفّرت بمفتاح النسخ: " + $relative)
            } else {
                $result.Failed += $relative
            }
        } catch {
            $result.Failed += $relative
            Write-ToolkitLog ("تعذّر تشفير " + $relative + " في اللقطة: " + $_.Exception.Message) "WARN"
        }
    }
    try {
        if ($env:OS -eq "Windows_NT") {
            $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
            $null = & icacls $Snapshot /inheritance:r /grant:r ($user + ":(OI)(CI)F") "SYSTEM:(OI)(CI)F" 2>&1
            $result.Restricted = ($LASTEXITCODE -eq 0)
        } else {
            & chmod 700 $Snapshot 2>$null
            Get-ChildItem -LiteralPath $Snapshot -Recurse -File -Force -ErrorAction SilentlyContinue |
                ForEach-Object { & chmod 600 $_.FullName 2>$null }
            $result.Restricted = $true
        }
    } catch {
        Write-ToolkitLog ("تعذّر تقييد صلاحيات مجلد اللقطات: " + $_.Exception.Message) "WARN"
    }
    if (-not $result.Encrypted) {
        Say "تنبيه: اللقطة غير مشفّرة (مفتاح النسخ غير مضبوط) — الوصول إليها مقيّد على المستخدم الحالي فقط."
    }
    return $result
}

function Restore-ErpSnapshotSecrets {
    <# فك تشفير .env من اللقطة إلى التثبيت المستهدف بعد الرجوع #>
    param([Parameter(Mandatory = $true)][string]$Version, [Parameter(Mandatory = $true)]$Layout, [scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $plain = if ($Layout.Shape -eq "client") { Join-Path $Layout.AppRoot ".env" } else { Join-Path $Layout.Root ".env" }
    $candidates = @(
        (Join-Path (Join-Path $Version "install") ".env.enc"),
        (Join-Path (Join-Path (Join-Path $Version "install") "system") ".env.enc")
    )
    $sealed = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (-not $sealed) { return $false }
    $snapshotKey = [string](Get-EnvValue -Key "BACKUP_ENCRYPTION_KEY" -Path $Layout.EnvPath)
    $null = Invoke-ErpBackupHelper -Arguments @("decrypt", $sealed, $plain) -TimeoutSec 300 -BackupKey $snapshotKey
    # PowerShell لا تدعم `if` كتعبير: الصيغة القديمة (if ...) كانت تُنفَّذ كأمر
    # فيفشل الرجوع عند هذه النقطة تحديدًا بعد استعادة القاعدة والكود.
    $copiedName = if ($Layout.Shape -eq "client") { "system\.env.enc" } else { ".env.enc" }
    $copied = Join-Path $Layout.Root $copiedName
    if (Test-Path -LiteralPath $copied -PathType Leaf) { Remove-Item -LiteralPath $copied -Force }
    foreach ($localRelative in @(
            (Join-Path (Join-Path $Version "install") ".env.local.enc"),
            (Join-Path (Join-Path (Join-Path $Version "install") "system") ".env.local.enc")
        )) {
        $localSealed = $localRelative
        if (Test-Path -LiteralPath $localSealed -PathType Leaf) {
            $localPlain = Join-Path (Split-Path $plain -Parent) ".env.local"
            $null = Invoke-ErpBackupHelper -Arguments @("decrypt", $localSealed, $localPlain) -TimeoutSec 300
            break
        }
    }
    Say ("أُعيد .env من اللقطة المشفّرة إلى " + $plain)
    return $true
}

function Update-ErpInstall {
    <#
      تحديث تثبيت قائم إلى إصدار جديد بلا فقدان بيانات العميل.
      الخطوات: إيقاف البرنامج ← نسخة قاعدة ← لقطة إصدار ← نسخ الكود ← فحص ← migrate.
      ترجع كائنًا فيه Snapshot و Backup و Copied و Version.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Target,
        [Parameter(Mandatory = $true)][string]$Source,
        [int]$Keep = 0,
        [string]$Label = "",
        [string]$PgAdminPassword = "",
        [switch]$SkipFrontendBuild,
        [switch]$NoRestart,
        [ref]$State,
        [scriptblock]$OnLine
    )
    # كل سطر يظهر للمالك يُحفظ أيضًا في ملف لوج داخل مجلد الإصدارات، فيبقى
    # دليل الترقية بعد إغلاق النافذة.
    $logLines = New-Object System.Collections.ArrayList
    function Say([string]$Text) {
        $stamped = "[" + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + "] " + $Text
        [void]$logLines.Add($stamped)
        if ($OnLine) { & $OnLine $Text }
        Write-ToolkitLog $Text
    }
    function Save-UpdateReport([string]$Directory, $Report, [string]$ArchiveRoot = "") {
        if ([string]::IsNullOrWhiteSpace($Directory)) { return "" }
        $json = ($Report | ConvertTo-Json -Depth 6)
        $path = ""
        try {
            if (Test-Path -LiteralPath $Directory -PathType Container) {
                $path = Join-Path $Directory "update-report.json"
                Set-Utf8NoBomText -Path $path -Text $json
            }
        } catch {
            Write-ToolkitLog ("تعذّر حفظ تقرير التحديث بجانب اللقطة: " + $_.Exception.Message) "WARN"
        }
        # أرشيف دائم خارج التدوير: تقرير كل تحديث يبقى بالتاريخ حتى لو اللقطة
        # نفسها انمسحت (اللقطات بتُدوَّر، والتقرير دليل ما يتمسحش).
        if (-not [string]::IsNullOrWhiteSpace($ArchiveRoot)) {
            try {
                $reports = Join-Path $ArchiveRoot "reports"
                if (-not (Test-Path -LiteralPath $reports -PathType Container)) {
                    New-Item -ItemType Directory -Force -Path $reports | Out-Null
                }
                $stamp = if ($Directory) { Split-Path -Leaf $Directory } else { (Get-Date -Format "yyyyMMdd-HHmmss") }
                $archived = Join-Path $reports ("update-" + $stamp + ".json")
                Set-Utf8NoBomText -Path $archived -Text $json
                if (-not $path) { $path = $archived }
            } catch {
                Write-ToolkitLog ("تعذّر حفظ تقرير التحديث في الأرشيف: " + $_.Exception.Message) "WARN"
            }
        }
        return $path
    }
    function Save-UpdateLog([string]$Directory, [string]$ArchiveRoot = "") {
        if ([string]::IsNullOrWhiteSpace($Directory)) { return "" }
        $text = ($logLines -join [Environment]::NewLine)
        $path = ""
        try {
            if (Test-Path -LiteralPath $Directory -PathType Container) {
                $path = Join-Path $Directory "update.log"
                Set-Content -LiteralPath $path -Value $text -Encoding UTF8
            }
        } catch {
            Write-ToolkitLog ("تعذّر حفظ لوج التحديث بجانب اللقطة: " + $_.Exception.Message) "WARN"
        }
        # نسخة اللوج في الأرشيف الدائم أيضًا: اللقطة تُدوَّر، واللوج هو الدليل.
        if (-not [string]::IsNullOrWhiteSpace($ArchiveRoot)) {
            try {
                $reports = Join-Path $ArchiveRoot "reports"
                if (-not (Test-Path -LiteralPath $reports -PathType Container)) {
                    New-Item -ItemType Directory -Force -Path $reports | Out-Null
                }
                $stamp = if ($Directory) { Split-Path -Leaf $Directory } else { (Get-Date -Format "yyyyMMdd-HHmmss") }
                $archived = Join-Path $reports ("update-" + $stamp + ".log")
                Set-Content -LiteralPath $archived -Value $text -Encoding UTF8
                if (-not $path) { $path = $archived }
            } catch {
                Write-ToolkitLog ("تعذّر حفظ لوج التحديث في الأرشيف: " + $_.Exception.Message) "WARN"
            }
        }
        return $path
    }
    # حالة منظّمة للمستدعي: في أي خطوة وقفنا، وأين اللقطة والنسخة — حتى يعرض
    # للمالك «فشلت في كذا» ويعرض زرار رجوع يرجّع الاثنين معًا.
    $progress = [pscustomobject]@{ Step = ""; Snapshot = ""; Backup = ""; Ok = $false; Error = ""; Restarted = $false; Migrations = ""; LogPath = "" }
    if ($State) { $State.Value = $progress }
    function Set-Step([string]$Name) {
        $progress.Step = $Name
        Say ("— " + $Name)
    }
    $layout = Get-ErpTargetLayout -Target $Target
    # الإصدار الحالي يُقرأ مرة واحدة قبل أي تغيير: تقرير التحديث كان بيكتب
    # version="" لأن مفيش دالة بتقرا VERSION.txt أصلاً.
    $versionBefore = Get-ErpInstalledVersion -Layout $layout
    if ($versionBefore) { Say ("الإصدار الحالي: " + $versionBefore) }
    # مسار الحزمة يُفسَّر مرة واحدة هنا: علامات تنصيص، مسافات، مجلد `backend`
    # بدل الجذر، أو ملف `manage.py` — كله يوصل لنفس الجذر بدل «المجلد غير موجود».
    $package = Resolve-ErpPackageSource -Source $Source
    $sourceRoot = if ($package.Kind -eq "zip") { [string]$package.Path } else { [string]$package.Root }
    if ($package.Note) { Say ([string]$package.Note) }
    $isArchive = ($package.Kind -eq "zip")
    if ($isArchive) { Say ("الحزمة مضغوطة: " + $sourceRoot + " — تُفكّ في مجلد مؤقت خارج التثبيت.") }
    if ($Keep -lt 1) { $Keep = Get-ErpVersionKeep }
    $versionsRoot = Get-ErpVersionRoot
    if (-not $Label) { $Label = "قبل التحديث" }

    # 0) فحص مبكر قبل أي نسخة قاعدة أو تغيير: التحديث بيبني الواجهة فقط لو
    #    الحزمة جاية بلا واجهة مبنية، والبناء محتاج Node/npm. الفحص هنا يوقف
    #    التحديث برسالة واضحة قبل ما ناخد نسخة ونوقف البرنامج ونعمل migrate —
    #    بدل ما نكتشف النقص في آخر خطوة ونرجّع كل حاجة.
    $frontendInfo = Get-ErpPackageFrontendInfo -Path $sourceRoot
    $needsFrontendBuild = ($layout.Shape -eq "source") -and $frontendInfo.HasPackageJson -and (-not $frontendInfo.HasBuiltDist) -and (-not $frontendInfo.Unknown)
    if ($needsFrontendBuild) {
        Set-Step "فحص Node قبل التحديث"
        $nodeMinimum = Get-FrontendNodeMinimum -Range $frontendInfo.NodeRange
        $nodeStatus = Get-NodeRuntimeStatus
        $nodeProblem = Get-NodeVersionProblem -Status $nodeStatus -Minimum $nodeMinimum
        if ($nodeProblem) {
            throw ($nodeProblem + "`n" +
                "التحديث لسه ما بدأش: مفيش نسخة قاعدة ولا أي تغيير في البرنامج.`n" +
                "الحل: ثبّت Node " + $nodeMinimum + " أو أحدث من تبويب الإعداد («تثبيت Node.js تلقائيًا»)، أو استخدم حزمة فيها واجهة مبنية (frontend\dist).")
        }
        if ([string]::IsNullOrWhiteSpace((Get-ErpNpmPath -Status $nodeStatus))) {
            throw ("npm غير موجود على هذا الجهاز — بناء الواجهة يحتاج Node " + $nodeMinimum + " أو أحدث مع npm.`n" +
                "التحديث لسه ما بدأش: مفيش نسخة قاعدة ولا أي تغيير في البرنامج.")
        }
        Say ("فحص Node: " + ([string]$nodeStatus.Version).Trim() + " — الواجهة محتاجة " + $nodeMinimum + " أو أحدث. تمام.")
    } elseif ($layout.Shape -eq "source" -and $frontendInfo.HasBuiltDist) {
        Say "الحزمة فيها واجهة مبنية — التحديث مش محتاج Node ولا بناء."
    }

    # 0ب) تحديث سابق انقطع في منتصف النسخ؟ التثبيت دلوقتي بكود مختلط، وأي نسخ
    #     جديد فوقه بيخليه أسوأ. نرجّعه من اللقطة المسجّلة في السجل قبل أي نسخة
    #     أو تغيير — بدل ما المالك يتوقف عند أمر بايثون يدوي.
    $null = Repair-ErpInterruptedUpdate -Layout $layout -OnLine $OnLine

    # 1) البرنامج لازم يكون واقفًا: لا نسخ ملفات تحت عملية تعمل
    Set-Step "إيقاف البرنامج"
    $state = Get-ErpProcessState -Name "backend"
    if ($state) {
        Say "إيقاف البرنامج قبل التحديث ..."
        Stop-ErpServer -OnLine $OnLine
    }

    # 2) نسخة قاعدة البيانات (شبكة الأمان الأولى)
    Set-Step "نسخة قاعدة البيانات"
    $parts = Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL" -Path $layout.EnvPath)
    Set-PgEndpoint -HostName $parts.Host -Port $parts.Port
    if (-not [string]::IsNullOrWhiteSpace($PgAdminPassword)) { Set-PgAdminCredential -Password $PgAdminPassword -User "postgres" }
    if ([string]::IsNullOrEmpty($script:PgAdminPassword)) {
        throw "كلمة سر مدير PostgreSQL مطلوبة لأخذ نسخة قبل التحديث. اتصل كمدير من تبويب قاعدة البيانات ثم أعد المحاولة."
    }
    if (-not (Test-PgAdminCredential)) { throw "كلمة سر مدير PostgreSQL غير صحيحة — لا تحديث بلا نسخة." }
    $backup = New-ErpBackup -Database $parts.Database -OnLine $OnLine
    $progress.Backup = [string]$backup
    Say ("نسخة قاعدة البيانات: " + $backup)

    # 3) لقطة الإصدار الحالي (كود + .env + ترخيص) خارج مجلد البرنامج
    Set-Step "لقطة الإصدار"
    $snapshot = Invoke-ErpUpgradeHelper -Arguments @(
        "snapshot", "--install", $layout.Root, "--versions", $versionsRoot, "--keep", [string]$Keep, "--label", $Label
    )
    $progress.Snapshot = [string]$snapshot.snapshot
    Say ("لقطة الإصدار: " + $snapshot.snapshot)
    $protected = Protect-ErpSnapshotSecrets -Snapshot $snapshot.snapshot -OnLine $OnLine -EnvPath $layout.EnvPath
    if (@($protected.Failed).Count -gt 0) {
        throw ("تشفير أسرار لقطة الإصدار فشل (" + ($protected.Failed -join "، ") + ") — أُلغي التحديث قبل أي تغيير حتى لا تبقى أسرار صريحة في اللقطة. اضبط مفتاح النسخ ثم أعد المحاولة.")
    }

    # 4) ربط اللقطة بنسخة القاعدة **قبل** أي تغيير: أي رجوع لاحق يحتاجها
    $metaPath = Join-Path $snapshot.snapshot "upgrade.json"
    try {
        $meta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $meta | Add-Member -NotePropertyName db_backup -NotePropertyValue $backup -Force
        $meta | Add-Member -NotePropertyName db_name -NotePropertyValue $parts.Database -Force
        $meta | Add-Member -NotePropertyName source -NotePropertyValue $sourceRoot -Force
        Set-Utf8NoBomText -Path $metaPath -Text ($meta | ConvertTo-Json -Depth 5)
    } catch {
        Write-ToolkitLog ("تعذّر تسجيل بيانات النسخة في اللقطة: " + $_.Exception.Message) "WARN"
    }

    # 5) نسخ الكود ← فحص ← ترحيل. أي فشل هنا يُرجِع الإصدار السابق تلقائيًا،
    #    فلا يبقى التثبيت في حالة نصف محدَّثة.
    $failure = ""
    $verified = $null
    $balanceBefore = $null
    $balanceAfter = $null
    $migrationsBefore = $null
    $migrationsAfter = $null
    $migrationSummary = $null
    $updateLogPath = ""
    $balanceReport = $null
    $frontendBuilt = $false
    # الواجهة المبنية الحالية: تُحفظ على جنب قبل نسخ الكود (apply بيحذف dist لأن
    # ملفاته مش في حزمة المصدر)، وترجع مكانها لو البناء فشل — فما يبقاش التثبيت
    # بلا واجهة. تُمسح بعد نجاح الواجهة الجديدة.
    $distPath = Join-Path $layout.AppRoot "frontend\dist"
    $distHold = ""
    try {
        # بصمة ميزان المراجعة قبل لمس الكود: بعد الترحيل تُقارن بها، فأي حركة
        # قيد واحدة في دفاتر العميل تظهر رقمًا لا انطباعًا.
        $balanceBefore = Get-ErpTrialBalance -Layout $layout -OnLine $OnLine
        $migrationsBefore = Get-ErpMigrationCount -Layout $layout -OnLine $OnLine
        if ($balanceBefore) {
            Say ("ميزان المراجعة قبل التحديث: " + $balanceBefore.entries + " قيد، مدين " + $balanceBefore.debit_total + " / دائن " + $balanceBefore.credit_total + " — البصمة " + $balanceBefore.digest.Substring(0, 12))
        } else {
            Say "تنبيه: تعذّر حساب ميزان المراجعة قبل التحديث — السبب مكتوب في السطر اللي فوق، والميزان هيتعرض بعد التحديث فقط."
        }

        Set-Step "نسخ الكود الجديد"
        # الواجهة القديمة محفوظة على جنب قبل الحذف: من غير كده apply يحذف
        # frontend\dist (ملفاته مش في حزمة المصدر) ولو البناء فشل بعدها يبقى
        # التثبيت بلا واجهة خالص لحد ما الرولباك يخلص.
        if (Test-Path -LiteralPath (Join-Path $distPath "index.html") -PathType Leaf) {
            $distHold = Join-Path $snapshot.snapshot ".dist-hold"
            try {
                if (Test-Path -LiteralPath $distHold) { Remove-Item -LiteralPath $distHold -Recurse -Force }
                Move-Item -LiteralPath $distPath -Destination $distHold -Force
                Say "الواجهة المبنية الحالية محفوظة على جنب لحد ما البناء ينجح."
            } catch {
                $distHold = ""
                Write-ToolkitLog ("تعذّر حفظ الواجهة القديمة على جنب: " + $_.Exception.Message) "WARN"
            }
        }
        # بند ١٠٢: اللقطة تُسجَّل في سجل التحديث، فانقطاع في منتصف النسخ
        # يُكتشف في المحاولة التالية ويُرجَع منه بدل إكمال كود مختلط.
        # --force: المحاولة السابقة المنقطعة ما تقفش في طريق الإعادة. النسخ ذري
        # لكل ملف، وإعادة النسخ الكاملة من الحزمة الصحيحة هي الطريق الأسرع
        # لإرجاع تثبيت نصّي إلى حالة متسقة (قرار ٢ يناير بعد حادثة أحمد).
        $applied = Invoke-ErpUpgradeHelper -Arguments @("apply", "--install", $layout.Root, "--source", $sourceRoot, "--delete-stale", "--snapshot", [string]$snapshot.snapshot, "--force")
        Say ("ملفات تغيّرت: " + $applied.copied + " — بلا تغيير: " + $applied.unchanged + " — حُذف من الإصدار القديم: " + $applied.deleted_count)
        # الشجرة كلها اتكتبت من جديد: أول إقلاع بعدها بياخد وقت أطول، فالعلامة
        # بتدي Start-ErpBackend محاولة إضافية واحدة (حتى لو التشغيل اتعمل يدويًا
        # من تاب الحالة بعد الرجوع).
        Set-ErpRestartWarmup -Reason "تحديث"

        $verified = Invoke-ErpUpgradeHelper -Arguments @("verify", "--install", $layout.Root, "--env-sha256", [string]$snapshot.meta.env_sha256)
        if (-not $verified.ok) {
            throw ("فحص ما بعد التحديث فشل: " + ($verified.problems -join " · "))
        }
        foreach ($warning in @($verified.warnings)) {
            if (-not [string]::IsNullOrWhiteSpace([string]$warning)) { Say ("تنبيه: " + $warning) }
        }

        # فحص إقلاع حقيقي للكود الجديد قبل لمس قاعدة البيانات: كسر استيراد
        # أو إعداد يظهر هنا، فيُرجَع الإصدار السابق بدل الفشل داخل migrate.
        Set-Step "فحص الكود الجديد"
        Say "فحص إقلاع الكود الجديد ..."
        $boot = Invoke-ErpTargetManage -Layout $layout -Arguments @("check") -OnLine $OnLine
        if ($null -eq $boot -or $boot.ExitCode -ne 0) {
            throw (Format-ErpStepFailure -Step "فحص إقلاع الكود الجديد فشل" -Result $boot)
        }

        Set-Step "ترحيل قاعدة البيانات (migrate)"
        Say "ترحيل قاعدة البيانات (migrate) ..."
        $migrate = Invoke-ErpTargetManage -Layout $layout -Arguments @("migrate", "--noinput") -OnLine $OnLine
        if ($null -eq $migrate -or $migrate.ExitCode -ne 0) {
            # الخرج الكامل (stdout + stderr + كود الخروج) يدخل رسالة الخطأ،
            # ورسالة الخطأ تتكتب في اللوج بالحرف تحت — فسبب فشل الترحيل
            # مايتوهش تاني.
            throw (Format-ErpStepFailure -Step "فشل ترحيل قاعدة البيانات (migrate)" -Result $migrate)
        }

        # دليل الترقية بالأرقام: كم ترحيلًا كان قبل، وكم صار بعد — من جدول
        # django_migrations نفسه لا من عدد ملفات الهجرة.
        $migrationsAfter = Get-ErpMigrationCount -Layout $layout -OnLine $OnLine
        $migrationSummary = Get-ErpMigrationSummary -Before $migrationsBefore -After $migrationsAfter
        Say $migrationSummary.Line
        $progress.Migrations = $migrationSummary.Line

        # بناء الواجهة: الكود الجديد يحمل `frontend/src` وليس `dist`، فبلا بناء
        # تبقى الواجهة القديمة أو تظهر صفحة فارغة. حزمة العميل المترجمة تحمل
        # `web` جاهزًا فلا تحتاج Node أصلًا.
        Set-Step "بناء الواجهة"
        # بعد نسخ الكود، وجود frontend\dist\index.html معناه أن الحزمة نفسها
        # جاية بواجهة مبنية — وساعتها مفيش أي سبب نطلب Node أو نبني.
        if ($SkipFrontendBuild) {
            Say "تخطّي بناء الواجهة (بطلب صريح)."
        } elseif ($layout.Shape -ne "source") {
            Say "لا بناء واجهة: حزمة عميل مترجمة تحمل واجهتها المبنية."
        } elseif (Test-FrontendBuilt -AppRoot $layout.AppRoot) {
            Say "لا بناء واجهة: الحزمة فيها واجهة مبنية جاهزة (frontend\dist)."
        } elseif (Test-Path -LiteralPath (Join-Path $layout.AppRoot "frontend\package.json") -PathType Leaf) {
            Say "بناء الواجهة (npm ci ثم npm run build) — قد يأخذ دقائق ..."
            # خرج npm/vite يمر على Say كمان: يتحفظ في update.log، والتشخيص ما يبقاش
            # محتاج صورة من الشاشة.
            Build-ErpFrontend -AppRoot $layout.AppRoot -OnLine { param($line) Say $line } -Force
            $frontendBuilt = $true
        } else {
            Say "تنبيه: مفيش واجهة مبنية في الحزمة ولا بناء — راجع الحزمة قبل التشغيل."
        }

        # الحفظ الجانبي انتهى: واجهة جديدة في مكانها => القديمة تُمسح. ومفيش
        # واجهة (بناء متخطّى وحزمة بلا dist) => ترجع القديمة بدل تثبيت بلا واجهة.
        if (Test-FrontendBuilt -AppRoot $layout.AppRoot) {
            if ($distHold) {
                try { Remove-Item -LiteralPath $distHold -Recurse -Force -ErrorAction SilentlyContinue } catch { }
                $distHold = ""
            }
        } elseif ($distHold) {
            if (Restore-HeldFrontend -Hold $distHold -DistPath $distPath) {
                $distHold = ""
                Say "تنبيه: التثبيت ماشي بالواجهة القديمة المحفوظة — مفيش واجهة جديدة اتبنت."
            }
        }

        # المقارنة بعد الترحيل وقبل اعتماد التحديث: فرق في الميزان = rollback
        Set-Step "فحص ميزان المراجعة بعد التحديث"
        $balanceAfter = Get-ErpTrialBalance -Layout $layout -OnLine $OnLine
        # الكود الجديد لازم يقلع فعلًا: البصمة تحتاج Django كاملًا، فغيابها بعد
        # التحديث (وكانت متاحة قبله) يعني كودًا لا يعمل — يُرجَع الإصدار السابق
        # بدل تسليم عميل برنامجًا ميتًا و«تحديث ناجح» في السجل.
        if ($balanceBefore -and -not $balanceAfter) {
            throw "الكود الجديد لا يقلع: تعذّر قراءة ميزان المراجعة بعده. أُلغي التحديث ورجع الإصدار السابق."
        }
        $balanceReport = Compare-ErpTrialBalance -Before $balanceBefore -After $balanceAfter
        if ($balanceReport.Available) {
            Say ("ميزان المراجعة بعد التحديث: " + $balanceReport.Detail)
            if ($balanceReport.Changed) { Say "تحذير: أرقام الميزان تغيّرت — راجعها قبل تسليم العميل." }
        } else {
            Say "تنبيه: ميزان المراجعة قبل/بعد غير متاح — لم تُجرَ المقارنة."
        }
    } catch {
        $failure = $_.Exception.Message
        $failedStep = $progress.Step
    }

    if ($failure) {
        $progress.Ok = $false
        $progress.Error = $failure
        # الواجهة القديمة ترجع مكانها قبل أي كلام عن الرولباك: لو الرولباك نفسه
        # اتأخر أو فشل، التثبيت مش سايبه بلا واجهة.
        if ($distHold) {
            if (Restore-HeldFrontend -Hold $distHold -DistPath $distPath) { $distHold = "" }
        }
        Say ("التحديث فشل في خطوة: " + $failedStep)
        # السبب الكامل (خرج الأمر + stderr + كود الخروج) يتكتب في اللوج بالحرف
        # قبل أي كلام عن الرولباك: ده اللي بيوقف كل تشخيص بعد كده.
        Say $failure
        Write-ToolkitLog ("فشل التحديث في خطوة «" + $failedStep + "»: " + $failure) "ERROR"
        Say "التحديث فشل — إرجاع الإصدار السابق تلقائيًا ..."
        $rolledBack = $false
        $rollbackError = ""
        try {
            $null = Undo-ErpInstall -Target $layout.Root -Version $snapshot.snapshot -PgAdminPassword $PgAdminPassword -OnLine $OnLine
            $rolledBack = $true
        } catch {
            $rollbackError = $_.Exception.Message
        }
        $updateLogPath = Save-UpdateLog -Directory $snapshot.snapshot -ArchiveRoot $versionsRoot
        $null = Save-UpdateReport -Directory $snapshot.snapshot -ArchiveRoot $versionsRoot -Report ([ordered]@{
                ok             = $false
                finished_at    = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
                install        = $layout.Root
                version        = $versionBefore
                source         = $sourceRoot
                copied         = 0
                migrations     = $migrationSummary
                trial_balance  = $balanceReport
                frontend_built = $frontendBuilt
                restarted      = $progress.Restarted
                backup         = $backup
                snapshot       = $snapshot.snapshot
                log            = $updateLogPath
                step           = $failedStep
                error          = $failure
                rolled_back    = $rolledBack
            })
        if ($rolledBack) {
            throw ("التحديث فشل في خطوة: " + $failedStep + "`n" +
                "والنسخة القديمة رجعت شغالة تلقائيًا.`n" +
                "السبب: " + $failure + "`n" +
                "لقطة الإصدار السابق: " + $snapshot.snapshot + "`n" +
                "نسخة القاعدة قبل التحديث: " + $backup + "`n" +
                "شغّل البرنامج وتأكد من الدخول.")
        }
        throw ("التحديث فشل في خطوة: " + $failedStep + "`n" +
            "والرجوع التلقائي فشل كذلك — التثبيت يحتاج تدخلًا يدويًا.`n" +
            "سبب فشل التحديث: " + $failure + "`n" +
            "سبب فشل الرجوع: " + $rollbackError + "`n" +
            "خطوات يدوية مرقّمة:`n" +
            "1) لقطة الإصدار السابق: " + $snapshot.snapshot + "`n" +
            "2) نسخة قاعدة البيانات قبل التحديث: " + $backup + "`n" +
            "3) أعد الرجوع يدويًا: Undo-ErpInstall -Target `"" + $layout.Root + "`" -Version `"" + $snapshot.snapshot + "`"`n" +
            "4) ثم شغّل البرنامج وتأكد من الدخول، وراجع السجل: " + (Get-ToolkitLogPath))
    }

    # 6) إعادة التشغيل: التحديث بلا تشغيل = العميل أمام برنامج واقف.
    #    فشل التشغيل هنا **لا** يُرجِع الإصدار تلقائيًا: الكود والترحيلات تمّوا
    #    والبيانات سليمة، وغالبًا السبب منفذ مشغول — فالمالك يقرر من زرار «رجوع».
    if (-not $NoRestart) {
        Set-Step "إعادة تشغيل البرنامج"
        try {
            Start-ErpBackend -OnLine $OnLine -RetryOnce
            Start-ErpFrontend -OnLine $OnLine
            $progress.Restarted = $true
            Say "البرنامج اشتغل بعد التحديث."
        } catch {
            $progress.Ok = $false
            $progress.Error = $_.Exception.Message
            throw ("تم تحديث الكود وتشغيل الترحيلات، لكن تشغيل البرنامج فشل: " + $_.Exception.Message + "`n" +
                "البيانات سليمة والنسخة السابقة محفوظة: " + $snapshot.snapshot + "`n" +
                "تقدر ترجع لها من زرار «رجوع لآخر إصدار محفوظ» في نفس التبويب.")
        }
    }

    $updateLogPath = Save-UpdateLog -Directory $snapshot.snapshot -ArchiveRoot $versionsRoot
    $reportPath = Save-UpdateReport -Directory $snapshot.snapshot -ArchiveRoot $versionsRoot -Report ([ordered]@{
            ok              = $true
            finished_at     = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
            install         = $layout.Root
            version         = $(if ($verified.version) { [string]$verified.version } else { $versionBefore })
            source          = $sourceRoot
            copied          = $applied.copied
            migrations      = $migrationSummary
            trial_balance   = $balanceReport
            frontend_built  = $frontendBuilt
            restarted       = $progress.Restarted
            backup          = $backup
            snapshot        = $snapshot.snapshot
            log             = $updateLogPath
            error           = ""
        })
    if ($updateLogPath) { Say ("لوج التحديث محفوظ في: " + $updateLogPath) }
    $progress.Ok = $true
    $progress.LogPath = $updateLogPath
    Say ("اكتمل التحديث. الإصدار الجديد: " + $verified.version)
    return [pscustomobject]@{
        Target        = $layout.Root
        Shape         = $layout.Shape
        Snapshot      = $snapshot.snapshot
        Backup        = $backup
        Copied        = $applied.copied
        Version       = $verified.version
        EnvSha256     = $verified.env_sha256
        FrontendBuilt = $frontendBuilt
        TrialBalance  = $balanceReport
        Restarted     = $progress.Restarted
        Step          = $progress.Step
        Migrations    = $migrationSummary
        LogPath       = $updateLogPath
        ReportPath    = $reportPath
    }
}

function Undo-ErpInstall {
    <#
      الرجوع لإصدار سابق: قاعدة البيانات + الكود + .env + الترخيص معًا.
      الترتيب مقصود: استعادة القاعدة إلى قاعدة مؤقتة أولًا (لا تمس الحالية)،
      ثم الكود، ثم تبديل الاسمين. فشل أي خطوة قبل التبديل لا يترك حالة مختلطة.
      لا يحذف شيئًا: القاعدة الحالية تُعاد تسميتها وتُترك للمراجعة.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Target,
        [string]$Version = "",
        [string]$PgAdminPassword = "",
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $layout = Get-ErpTargetLayout -Target $Target
    $comparison = [System.StringComparison]::OrdinalIgnoreCase

    if (-not $Version) {
        # أحدث لقطة **تبع هذا التثبيت**: اللقطات في مجلد واحد مشترك، والرجوع
        # بلقطة تثبيت آخر يرجّع كودًا وقاعدة غير متوافقة.
        $history = Get-ErpUpgradeHistory -Target $layout.Root
        if ($history.count -lt 1) { throw "لا توجد لقطة إصدار لهذا التثبيت للرجوع إليها." }
        $Version = $history.versions[0].path
    }
    if (-not (Test-Path -LiteralPath $Version -PathType Container)) { throw ("لقطة الإصدار غير موجودة: " + $Version) }
    $meta = @{}
    $metaPath = Join-Path $Version "upgrade.json"
    if (Test-Path -LiteralPath $metaPath -PathType Leaf) {
        try { $meta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $meta = @{} }
    }
    if ($meta -and $meta.PSObject.Properties.Name -contains "install" -and $meta.install) {
        $recorded = ([System.IO.Path]::GetFullPath([string]$meta.install)).TrimEnd("\")
        if (-not [string]::Equals($recorded, $layout.Root, $comparison)) {
            throw ("اللقطة دي تبع تثبيت تاني — الرجوع مرفوض.`nاللقطة: " + $Version + "`nتبع: " + $recorded + "`nالتثبيت الحالي: " + $layout.Root)
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Version "install") -PathType Container)) {
        throw ("لقطة الإصدار غير صالحة (لا مجلد install): " + $Version)
    }

    # نسخة القاعدة المطلوبة للرجوع تُفحص قبل أي تغيير
    $backupFile = ""
    if ($meta -and $meta.PSObject.Properties.Name -contains "db_backup" -and $meta.db_backup) {
        $backupFile = [string]$meta.db_backup
        if (-not (Test-Path -LiteralPath $backupFile -PathType Leaf)) {
            throw ("نسخة قاعدة الترقية غير موجودة — لم يُغيَّر شيء: " + $backupFile)
        }
    }

    $state = Get-ErpProcessState -Name "backend"
    if ($state) {
        Say "إيقاف البرنامج قبل الرجوع ..."
        Stop-ErpServer -OnLine $OnLine
    }

    # 1) لقطة للحالة الحالية: الرجوع نفسه قابل للعكس.
    #    ولقطة الرجوع محمية من التدوير، وإلا انمسحت في منتصف العملية.
    $versionLeaf = Split-Path -Leaf $Version
    $current = Invoke-ErpUpgradeHelper -Arguments @(
        "snapshot", "--install", $layout.Root, "--versions", (Get-ErpVersionRoot),
        "--keep", [string](Get-ErpVersionKeep), "--label", "قبل الرجوع", "--protect", $versionLeaf
    )
    Say ("لقطة الحالة الحالية: " + $current.snapshot)
    $protectedCurrent = Protect-ErpSnapshotSecrets -Snapshot $current.snapshot -OnLine $OnLine -EnvPath $layout.EnvPath
    if (@($protectedCurrent.Failed).Count -gt 0) {
        throw ("تشفير أسرار لقطة الحالة الحالية فشل (" + ($protectedCurrent.Failed -join "، ") + ") — أُلغي الرجوع قبل أي تغيير.")
    }

    # 2) استعادة قاعدة الترقية إلى قاعدة مؤقتة (الحالية ما اتلمستش)
    $dbRestored = ""
    $dbSetAside = ""
    $tempDb = ""
    if ($backupFile) {
        $parts = Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL" -Path $layout.EnvPath)
        Set-PgEndpoint -HostName $parts.Host -Port $parts.Port
        if (-not [string]::IsNullOrWhiteSpace($PgAdminPassword)) { Set-PgAdminCredential -Password $PgAdminPassword -User "postgres" }
        if ([string]::IsNullOrEmpty($script:PgAdminPassword)) { throw "كلمة سر مدير PostgreSQL مطلوبة لاستعادة القاعدة — لم يُغيَّر شيء." }
        if (-not (Test-PgAdminCredential)) { throw "كلمة سر مدير PostgreSQL غير صحيحة — لم يُغيَّر شيء." }
        $stamp = (Get-Date -Format "yyyyMMddHHmmss") + "_" + [Guid]::NewGuid().ToString("N").Substring(0, 8)
        $tempDb = ($parts.Database + "_rollback_" + $stamp)
        $dbSetAside = ($parts.Database + "_before_" + $stamp)
        Say ("استعادة قاعدة الترقية إلى " + $tempDb + " ...")
        $null = Restore-ErpBackup -File $backupFile -TargetDatabase $tempDb -ActiveDatabase $parts.Database -OnLine $OnLine
    } else {
        Say "تنبيه: لقطة الإصدار دي ليس فيها نسخة قاعدة — رجع الكود فقط. راجع .env والقاعدة يدويًا."
    }

    # 3) تبديل القاعدتين **قبل** إرجاع الكود (بند ١٠٤): لو التبديل فشل
    #    (انقطاع شبكة أو قاعدة) نرجّع الاسم القديم ونقف، والتثبيت يبقى على
    #    كوده الحالي مع قاعدته الحالية — لا كود قديم على قاعدة جديدة ولا
    #    قاعدة باسم غير موجود. الاثنان في try واحد لأن أي نجاح جزئي هنا
    #    يترك التثبيت غير قابل للتشغيل.
    if ($tempDb) {
        $parts = Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL" -Path $layout.EnvPath)
        # journal رجوع قبل أول إعادة تسمية: انقطاع كهرباء بين الشوطين
        # كان يترك قاعدة باسم غير متوقع بلا أثر يدل على الأسماء.
        $rollbackJournal = Join-Path $Version "rollback-journal.json"
        try {
            $journalText = [pscustomobject]@{
                state = "swapping"; database = $parts.Database; temp_db = $tempDb
                set_aside_db = $dbSetAside; version = $Version
                started_at = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss")
            } | ConvertTo-Json
            Set-Utf8NoBomText -Path $rollbackJournal -Text $journalText
        } catch { Write-ToolkitLog ("تعذّر كتابة journal الرجوع: " + $_.Exception.Message) "WARN" }
        Say "تبديل القاعدتين ..."
        try {
            $null = Rename-PgDatabase -OldName $parts.Database -NewName $dbSetAside
            try {
                $null = Rename-PgDatabase -OldName $tempDb -NewName $parts.Database
            } catch {
                # الشوط الأول نجح والثاني فشل: نرجّع الاسم الأصلي فورًا.
                try { $null = Rename-PgDatabase -OldName $dbSetAside -NewName $parts.Database } catch { }
                throw
            }
            $dbRestored = $parts.Database
        } catch {
            throw ("فشل تبديل قاعدة الرجوع — لم يُرجَع الكود ولا الترخيص، والتثبيت كما هو. " +
                "راجع اتصال PostgreSQL ثم أعد المحاولة. التفاصيل: " + $_.Exception.Message)
        }
    }

    # 4) الكود و.env والترخيص — بعد نجاح القاعدة. حذف الزوائد إجباري:
    #    ملفات الإصدار الأحدث الباقية = كود مختلط، وهو عكس غرض الرجوع.
    #    وأي فشل هنا **يرجّع القاعدة لاسمها السابق**: قاعدة مستعادة مع كود
    #    جديد تثبيت مش قايم، والخطأ لازم يرجع الحالة كلها لوراء لا نصفها.
    try {
        $restored = Invoke-ErpUpgradeHelper -Arguments @(
            "restore", "--install", $layout.Root, "--version", $Version, "--delete-extras"
        )
        Say ("ملفات أُعيدت: " + $restored.restored + " — حُذف من الإصدار الأحدث: " + $restored.removed_count)
        $null = Restore-ErpSnapshotSecrets -Version $Version -Layout $layout -OnLine $OnLine
        # الرجوع كمان بيكتب الشجرة كلها من اللقطة: نفس علامة الإقلاع الأولى.
        Set-ErpRestartWarmup -Reason "رجوع"
        # __pycache__ محفوظ ومش بيتمسح في الرجوع، فبيبقى فيه pyc اتعمل من الكود
        # الجديد: مسحه بيقصّر أول إقلاع ويمنع أي التباس.
        $cacheRemoved = Clear-ErpPythonCache -Path $layout.Root
        if ($cacheRemoved -gt 0) { Say ("مُسح " + $cacheRemoved + " من مخلّفات Python (__pycache__/*.pyc).") }
    } catch {
        $restoreError = $_.Exception.Message
        if ($dbRestored) {
            try {
                $null = Rename-PgDatabase -OldName $parts.Database -NewName ($parts.Database + "_rollback_failed_" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
                $null = Rename-PgDatabase -OldName $dbSetAside -NewName $parts.Database
                $dbRestored = ""
                Say "فشل إرجاع الكود — أُعيدت القاعدة إلى حالتها السابقة."
            } catch {
                Write-ToolkitLog ("تعذّر إرجاع القاعدة بعد فشل إرجاع الكود: " + $_.Exception.Message) "ERROR"
            }
        }
        throw ("فشل إرجاع ملفات الكود: " + $restoreError + " — القاعدة الحالية: " +
            $(if ($dbRestored) { $dbRestored } else { "كما كانت قبل الرجوع (أُعيد اسمها)" }) +
            ". راجع السجلات قبل أي محاولة أخرى.")
    }

    Say "الرجوع اكتمل."
    # قواعد الرجوع القديمة بتتعرض للمالك مش بتتحذف: الحذف التلقائي بياكل شبكة
    # الأمان بتاعته من غير ما يسأله.
    if ($dbSetAside) {
        $null = Show-ErpOldRollbackDatabases -Database $parts.Database -Keep $dbSetAside -OnLine $OnLine
    }
    return [pscustomobject]@{
        Target     = $layout.Root
        Version    = $Version
        Restored   = $restored.restored
        Snapshot   = $current.snapshot
        Database   = $dbRestored
        SetAsideDb = $dbSetAside
    }
}
