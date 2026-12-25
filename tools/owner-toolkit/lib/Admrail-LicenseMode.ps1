#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : وضع الترخيص على هذا الجهاز
#
# اختيار المالك، بكلمتين واضحتين:
#   «ترخيص»  -> LICENSE_ENFORCEMENT=on  : نفس مسار العميل بالحرف — مفتاح
#               موقّع، مدة، وحدود الأنشطة والفروع والمستخدمين.
#   «بدون»   -> LICENSE_ENFORCEMENT=off : البرنامج يفتح على هذا الجهاز بلا
#               مفتاح ولا مدة، وكل الأنشطة، والفروع والمستخدمون بلا حد.
#
# ملاحظة مهمة (قرار أحمد، ١٧ ديسمبر): «ترخيص» لا يعني «البرنامج يرفض يفتح».
# الترخيص المنتهي أو الناقص أو التالف = وضع قراءة فقط: كل البيانات مقروءة،
# والنسخ الاحتياطي والاسترجاع يعملان دائمًا، والحفظ وحده يتوقف حتى التجديد.
#
# القيمة الوحيدة التي تُكتب هنا هي LICENSE_ENFORCEMENT في .env — وهي نفس
# القراءة التي يعتمدها الخادم (erp_v3/settings.py -> license_gate.py و
# core/entitlements.py). لا مسار ثانٍ ولا كود ترخيص جديد في البرنامج، فمسار
# ترخيص العميل يبقى كما هو تمامًا.
# ============================================================================

# الكلمات التي تعني «الفحص مقفول» — نفس ما يقبله settings.py حرفيًا.
$script:LicenseModeOffWords = @("0", "false", "no", "off")

function Test-EnvFlag {
    <# هل قيمة في .env تعني «مفعّل»؟ (1/true/yes/on) — نفس قراءة settings.py #>
    param([string]$Value)
    $raw = ("$Value").Trim().ToLowerInvariant()
    return @("1", "true", "yes", "on") -contains $raw
}

function ConvertTo-LicenseMode {
    <# نص LICENSE_ENFORCEMENT -> "license" أو "none" (أي قيمة أخرى = ترخيص) #>
    param([string]$Value)
    $raw = ("$Value").Trim().ToLowerInvariant()
    if ($script:LicenseModeOffWords -contains $raw) { return "none" }
    return "license"
}

function Get-LicenseFileForMode {
    <#
      ملف الترخيص الذي تقرأه البوابة فعلًا: ERP_LICENSE_FILE من .env، وإلا أول
      ملف ترخيص في backend\license. يرجع $null لو مفيش ملف.
    #>
    param([string]$EnvPath)
    $values = Read-EnvFile -Path $EnvPath
    if ($values.Contains("ERP_LICENSE_FILE") -and -not [string]::IsNullOrWhiteSpace([string]$values["ERP_LICENSE_FILE"])) {
        $configured = ([string]$values["ERP_LICENSE_FILE"]).Trim()
        if (-not [System.IO.Path]::IsPathRooted($configured)) {
            try { $configured = Join-Path (Get-AppRoot) $configured } catch { }
        }
        if ($configured -and (Test-Path -LiteralPath $configured -PathType Leaf)) { return $configured }
    }
    $root = $null
    try { $root = Get-AppRoot } catch { return $null }
    $dir = Join-Path (Join-Path $root "backend") "license"
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $null }
    $file = Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
        Where-Object { @(".json", ".lic", ".license", ".licence", ".key") -contains $_.Extension.ToLower() } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if ($file) { return $file.FullName }
    return $null
}

function Get-LicenseMode {
    <#
      الوضع الحالي كما هو في .env. Configured=$false يعني المالك لم يختر بعد
      (المفتاح غائب أو فارغ)، والافتراضي الفعلي في هذه الحالة «ترخيص» لأن
      settings.py يفترض on.
    #>
    param([string]$EnvPath)
    if (-not $EnvPath) { $EnvPath = Get-EnvFilePath }
    $values = Read-EnvFile -Path $EnvPath
    $configured = $values.Contains("LICENSE_ENFORCEMENT") -and -not [string]::IsNullOrWhiteSpace([string]$values["LICENSE_ENFORCEMENT"])
    $raw = ""
    if ($configured) { $raw = ([string]$values["LICENSE_ENFORCEMENT"]).Trim() }
    $mode = ConvertTo-LicenseMode $raw
    $debug = $values.Contains("DEBUG") -and (Test-EnvFlag $values["DEBUG"])
    return [pscustomobject]@{
        Mode        = $mode
        Enforcement = ($mode -eq "license")
        Configured  = [bool]$configured
        RawValue    = $raw
        EnvPath     = $EnvPath
        EnvExists   = (Test-Path -LiteralPath $EnvPath -PathType Leaf)
        LicenseFile = (Get-LicenseFileForMode -EnvPath $EnvPath)
        Debug       = [bool]$debug
    }
}

function Get-LicenseModeLabel {
    param($State)
    if ($State -and $State.Mode -eq "none") { return "بدون ترخيص" }
    return "ترخيص"
}

function Get-LicenseModeSummary {
    <# سطر عربي واحد يشرح الوضع وأثره — للعرض في الحالة وتبويب الترخيص #>
    param($State)
    if (-not $State) { $State = Get-LicenseMode }
    if (-not $State.EnvExists) {
        return "وضع الترخيص: لم يُحدَّد بعد — نفّذ «الإعداد الأول»، وبعده اختر «ترخيص» أو «بدون ترخيص»."
    }
    if ($State.Mode -eq "none") {
        return "وضع الترخيص: بدون — البرنامج يفتح على هذا الجهاز بلا مفتاح ولا مدة، وكل الأنشطة والفروع والمستخدمين بلا حد."
    }
    $text = "وضع الترخيص: ترخيص — مفتاح موقّع مطلوب، والأنشطة والفروع والمستخدمون حسب حدود المفتاح."
    if (-not $State.LicenseFile) { $text += " مفيش ملف ترخيص على الجهاز الآن — البرنامج هيفتح بوضع القراءة فقط (بلا حفظ) لحد ما يتحط الترخيص." }
    if ($State.Debug) { $text += " تنبيه: DEBUG=true في .env يتخطى بوابة الطلب (وضع التطوير)." }
    return $text
}

function Set-LicenseMode {
    <#
      يكتب الاختيار في .env ويحفظ بقية المفاتيح والتعليقات كما هي.
      «ترخيص» بلا ملف ترخيص يُرفض افتراضيًا لأن البرنامج سيفتح بعده في وضع
      القراءة فقط بلا حفظ؛ المالك يستطيع المضي صراحةً بـ-AllowMissingLicense.
    #>
    param(
        [Parameter(Mandatory = $true)][ValidateSet("license", "none")][string]$Mode,
        [string]$EnvPath,
        [switch]$AllowMissingLicense
    )
    if (-not $EnvPath) { $EnvPath = Get-EnvFilePath }
    if (-not (Test-Path -LiteralPath $EnvPath -PathType Leaf)) {
        throw "ملف الإعداد .env غير موجود — نفّذ «الإعداد الأول» أولًا، وبعده اختر وضع الترخيص."
    }
    if ($Mode -eq "license" -and -not $AllowMissingLicense) {
        $file = Get-LicenseFileForMode -EnvPath $EnvPath
        if (-not $file) {
            throw "مفيش ملف ترخيص على الجهاز. لو فعّلت «ترخيص» البرنامج هيفتح بوضع القراءة فقط بلا حفظ. ضع الترخيص أولًا، أو اختر «بدون ترخيص»."
        }
    }
    $value = "off"
    if ($Mode -eq "license") { $value = "on" }
    Set-EnvValues -Path $EnvPath -Values ([ordered]@{ LICENSE_ENFORCEMENT = $value })
    $state = Get-LicenseMode -EnvPath $EnvPath
    Write-ToolkitLog ("وضع الترخيص على هذا الجهاز: " + (Get-LicenseModeLabel $state) + " (LICENSE_ENFORCEMENT=" + $value + ")")
    return $state
}
