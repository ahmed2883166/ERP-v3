# مفاتيح تشفير النسخ لكل عميل + بصمة الجهاز — واجهة أداة المالك.
#
# كل المنطق في py\erp_client_keys.py (مختبَر بـunittest)، وهنا التوصيل فقط:
#   * توليد مفتاح العميل وقت بناء الحزمة (يُكتب داخل الحزمة ويُسجَّل عند المالك).
#   * قائمة العملاء ومفاتيحهم (بمعرّف المفتاح فقط — المفتاح نفسه لا يُطبع).
#   * تصدير مفتاح عميل إلى ملف يختاره المالك (فلاشة).
#   * تسجيل مفتاح عميل من ملف (حزمة قديمة بلا مفتاح: أول تشغيل يولّده).
#   * بصمة الجهاز: عرضها ونسخها لإصدار الترخيص عليها.
#
# قاعدة ثابتة: المفتاح لا يُرفع مع النسخة إلى أي وجهة خارجية — الرفع يرفضه
# في الخادم نفسه (backup/remote.py)، وهنا لا يُكتب المفتاح في أي سجل عام.

function Get-ClientKeysHelperPath {
    <# مسار مساعد مفاتيح العملاء (py\erp_client_keys.py) #>
    $root = Split-Path -Parent $PSScriptRoot
    return (Join-Path $root "py\erp_client_keys.py")
}

function Invoke-ClientKeyHelper {
    <# يشغّل مساعد المفاتيح ويعيد JSON مفكوكًا. رسالة الخطأ العربية تُرفع كما هي. #>
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [string]$AppRoot
    )
    $helper = Get-ClientKeysHelperPath
    if (-not (Test-Path -LiteralPath $helper -PathType Leaf)) {
        throw ("ملف مساعد مفاتيح العملاء ناقص: " + $helper)
    }
    $python = Get-PythonExe -AppRoot $AppRoot
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» أولًا." }
    $result = Invoke-Process -FilePath $python -Arguments (@($helper) + $Arguments) -TimeoutSec 120
    $text = ([string]$result.Output).Trim()
    if ($result.ExitCode -ne 0) {
        $message = ($text + " " + [string]$result.Error).Trim()
        try {
            $parsed = $text | ConvertFrom-Json
            if ($parsed.error) { $message = [string]$parsed.error }
        } catch { }
        if ([string]::IsNullOrWhiteSpace($message)) { $message = "تعذّر تنفيذ أمر مفاتيح العملاء." }
        throw $message
    }
    if ([string]::IsNullOrWhiteSpace($text)) { throw "لم يرجع مساعد المفاتيح أي نتيجة." }
    return ($text | ConvertFrom-Json)
}

function New-ClientPackageBackupKey {
    <# يولّد مفتاح العميل ويكتبه داخل حزمته ويسجّله عند المالك — يُنادى من بناء الحزمة #>
    param(
        [Parameter(Mandatory = $true)][string]$Customer,
        [Parameter(Mandatory = $true)][string]$PackageDir
    )
    return (Invoke-ClientKeyHelper -Arguments @("generate", "--customer", $Customer, "--package-dir", $PackageDir))
}

function Show-ClientKeysUi {
    <# قائمة العملاء ومفاتيحهم: معرّف المفتاح فقط (لا يُطبع مفتاح كامل أبدًا) #>
    Invoke-Ui {
        $data = Invoke-ClientKeyHelper -Arguments @("list")
        if (-not $data.clients -or $data.clients.Count -eq 0) {
            Show-UiInfo ("لا يوجد أي مفتاح عميل مسجَّل بعد." + [Environment]::NewLine + "السجل: " + $data.registry) "مفاتيح العملاء"
            return
        }
        $lines = @("سجل مفاتيح العملاء: " + $data.registry, "")
        foreach ($client in $data.clients) {
            $line = "- " + $client.customer + " — مفتاح " + $client.key_id
            if ($client.created_at) { $line += " — " + $client.created_at }
            if ($client.has_previous) { $line += " (له مفاتيح سابقة محفوظة)" }
            $lines += $line
        }
        $lines += ""
        $lines += "المفتاح نفسه لا يُعرض هنا. لتصديره استخدم «تصدير مفتاح عميل إلى ملف»."
        Show-UiInfo ($lines -join [Environment]::NewLine) "مفاتيح العملاء"
    }
}

function Export-ClientKeyUi {
    <# تصدير مفتاح عميل إلى ملف يختاره المالك (فلاشة/مجلد آمن) #>
    Invoke-Ui {
        $customer = Show-InputDialog -Title "تصدير مفتاح عميل" -Prompt "اسم العميل كما هو في السجل:" -Note "تظهر الأسماء في «مفاتيح العملاء»."
        if ([string]::IsNullOrWhiteSpace($customer)) { return }
        $dialog = New-Object System.Windows.Forms.SaveFileDialog
        $dialog.Title = "مكان حفظ مفتاح العميل"
        $dialog.Filter = "ملف مفتاح (*.key)|*.key|كل الملفات (*.*)|*.*"
        $safeName = ($customer.Trim() -replace '[^\w\- ]', '')
        if ([string]::IsNullOrWhiteSpace($safeName)) { $safeName = "client" }
        $dialog.FileName = "backup-encryption-" + $safeName + ".key"
        if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $result = Invoke-ClientKeyHelper -Arguments @("export", "--customer", $customer.Trim(), "--dest", $dialog.FileName)
        Show-UiInfo (
            ("تم تصدير مفتاح العميل إلى:" + [Environment]::NewLine + $result.path + [Environment]::NewLine + [Environment]::NewLine + $result.message)
        ) "تصدير مفتاح عميل" -NoLog
    }
}

function Register-ClientKeyUi {
    <# تسجيل مفتاح عميل من ملف — لحزمة قديمة وُلّد مفتاحها على جهاز العميل #>
    Invoke-Ui {
        $customer = Show-InputDialog -Title "تسجيل مفتاح عميل" -Prompt "اسم العميل:"
        if ([string]::IsNullOrWhiteSpace($customer)) { return }
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = "ملف مفتاح العميل"
        $dialog.Filter = "ملف مفتاح (*.key;*.txt)|*.key;*.txt|كل الملفات (*.*)|*.*"
        if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $result = Invoke-ClientKeyHelper -Arguments @("register", "--customer", $customer.Trim(), "--key-file", $dialog.FileName)
        Show-UiInfo ("سُجّل مفتاح العميل «" + $result.customer + "» — معرّف المفتاح " + $result.key_id) "تسجيل مفتاح عميل"
    }
}

function Get-SafeMachineFingerprint {
    <# بصمة الجهاز بلا كسر الشاشة لو تعذّرت القراءة (تشغيل خارج ويندوز مثلًا) #>
    try {
        $guid = Get-MachineFingerprint
        if ([string]::IsNullOrWhiteSpace($guid)) { return "غير متاحة على هذا النظام" }
        return $guid.Trim()
    } catch {
        return "غير متاحة — " + $_.Exception.Message
    }
}

function Copy-DeviceFingerprintUi {
    <# بصمة الجهاز: عرضها ونسخها — هي القيمة التي يُصدر عليها الترخيص (MachineGuid) #>
    Invoke-Ui {
        $guid = Get-MachineFingerprint
        try { Set-Clipboard -Value $guid } catch { }
        Write-Ui ("بصمة الجهاز: " + $guid + " — اتنسخت للحافظة.")
        Show-UiInfo (
            ("بصمة هذا الجهاز:" + [Environment]::NewLine + $guid + [Environment]::NewLine + [Environment]::NewLine + "اتنسخت للحافظة — ابعتها للمالك لإصدار الترخيص عليها.")
        ) "بصمة الجهاز"
    }
}

function Get-OwnerBackupKeyStatusText {
    <# سطر حالة مفتاح النسخ على جهاز المالك: المسار وهل موجود (بلا طباعة المفتاح) #>
    $envPath = Get-EnvFilePath
    $path = ""
    try { $path = Get-BackupKeySavePath -EnvPath $envPath } catch { $path = "" }
    if (-not $path) {
        # التثبيت الجديد: المفتاح في keys\backup_encryption.key داخل البرنامج.
        $path = Join-Path (Get-AppRoot) "keys\backup_encryption.key"
    }
    $exists = Test-Path -LiteralPath $path -PathType Leaf
    if ($exists) { return ("مفتاح التشفير: موجود — " + $path) }
    return ("مفتاح التشفير: غير موجود بعد — يُولَّد عند «الإعداد الأول». المسار المتوقع: " + $path)
}
