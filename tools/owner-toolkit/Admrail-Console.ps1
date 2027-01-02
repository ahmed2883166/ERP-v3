#requires -Version 5.1
# ============================================================================
# أداة المالك — نسخة الطرفية (خطة بديلة للواجهة الرسومية)
# نفس القدرات بقائمة أرقام عربية، بلا WinForms. تُستدعى من
# Owner-Toolkit-Console.cmd بنقرة مزدوجة، ولا تحتاج كتابة أي أمر.
#
# الترميز والعرض (عطل حقيقي ظهر عند أحمد: العربي مبعوج أو معكوس):
#   * **الترميز**: نافذة الأوامر تحتاج صفحة ترميز UTF-8، و.NET يحتاج
#     Console.OutputEncoding=UTF8. الاثنان يُضبطان هنا، فلا يهم إن شُغّل
#     الملف من الـ.cmd أو من نافذة موجودة أو بالنقر الأيمن مباشرة.
#   * **العرض**: نافذة الأوامر القديمة (conhost) **لا توصل الحروف العربية
#     ولا تعكس اتجاهها**، فتظهر معكوسة أو منفصلة أيًّا كان الترميز. الحل
#     الوحيد عندنا: Windows Terminal (يعرض العربي صح)، وإلا الواجهة الرسومية.
# ============================================================================
[CmdletBinding()]
param(
    # داخلي: يمنع إعادة التشغيل في Windows Terminal من الدخول في حلقة.
    [switch]$NoRelaunch,
    # داخلي: ملف إشارة يكتبه التشغيل الجديد ليؤكد أنه بدأ فعلًا.
    [string]$ReadyMarker = ""
)

$ErrorActionPreference = "Stop"

# ---------------------------------------------------------------- الترميز
# .NET يكتب على الطرفية بترميز صفحة الترميز وقت الإقلاع؛ ضبطه صراحةً يغطي
# الحالات التي لا يمر فيها الملف من Owner-Toolkit-Console.cmd (الذي يعمل
# chcp 65001) — مثل «Run with PowerShell» أو استدعاء من نافذة قائمة.
try {
    $script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $script:Utf8NoBom
    $OutputEncoding = $script:Utf8NoBom
} catch { }
try { [Console]::InputEncoding = $script:Utf8NoBom } catch { }

# إشارة الجاهزية: النافذة الأصلية تنتظرها قبل أن تُغلق نفسها، فلا يبقى
# المستخدم أمام نافذة فارغة لو فشل تشغيل Windows Terminal.
if ($ReadyMarker) {
    try { Set-Content -LiteralPath $ReadyMarker -Value "ready" -Encoding ASCII -ErrorAction Stop } catch { }
}
# ملاحظة: ضبط Console.OutputEncoding يضبط صفحة ترميز النافذة نفسها، فلا حاجة
# لاستدعاء chcp هنا (والـ.cmd يعملها أصلًا قبل تشغيل الملف).

function Test-InWindowsTerminal {
    <# هل نعمل داخل Windows Terminal؟ (هو الذي يعرض العربي موصولًا) #>
    return [bool]$env:WT_SESSION
}

function Start-InWindowsTerminal {
    <#
      يعيد تشغيل الأداة داخل Windows Terminal لو كان مثبتًا. يرجع $true فقط لو
      بدأ التشغيل الجديد فعلًا (كتب ملف الإشارة)، فتُغلق النافذة الأصلية باطمئنان.
      أي فشل — wt.exe غير موجود، أو بدأ ولم تُفتح النافذة — يرجع $false فتستمر
      النافذة الحالية في العمل. لا حلقة: التشغيل الجديد يأخذ -NoRelaunch.
    #>
    if ($NoRelaunch -or -not $PSCommandPath) { return $false }
    $wt = Get-Command wt.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $wt) { return $false }
    $shell = (Get-Process -Id $PID).Path
    if (-not $shell) { return $false }

    $marker = Join-Path ([System.IO.Path]::GetTempPath()) ("admrail-console-{0}.ok" -f [guid]::NewGuid().ToString("N"))
    $arguments = @(
        "new-tab", "-d", $PWD.Path,
        $shell, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", $PSCommandPath, "-NoRelaunch", "-ReadyMarker", $marker
    )
    # Start-Process يجمع الوسائط بمسافة بلا تنصيص، فالمسارات بمسافات تُنصَّص هنا.
    $line = ($arguments | ForEach-Object { if ("$_" -match "\s") { '"' + $_ + '"' } else { "$_" } }) -join " "
    try {
        Start-Process -FilePath $wt.Source -ArgumentList $line -ErrorAction Stop | Out-Null
    } catch {
        return $false
    }
    # ننتظر الإشارة: لو لم تصل، نُكمل هنا بدل نافذة فارغة أو نافذة مغلقة.
    for ($i = 0; $i -lt 40; $i++) {
        if (Test-Path -LiteralPath $marker) {
            try { Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue } catch { }
            return $true
        }
        Start-Sleep -Milliseconds 200
    }
    try { Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue } catch { }
    return $false
}

if (-not (Test-InWindowsTerminal)) {
    # نحاول Windows Terminal فقط لو كان مثبتًا فعلًا، ونقول ما نفعله بصراحة.
    $hasTerminal = $false
    if (-not $NoRelaunch) {
        $hasTerminal = [bool](Get-Command wt.exe -ErrorAction SilentlyContinue)
    }
    if ($hasTerminal) {
        Write-Host "جاري فتح الأداة في Windows Terminal لعرض عربي صحيح ..."
        if (Start-InWindowsTerminal) {
            exit 0
        }
        Write-Host "تعذّر فتح Windows Terminal — نكمل في هذه النافذة." -ForegroundColor Yellow
    }
    # النافذة القديمة لا توصل الحروف العربية ولا تعكسها: نقولها بصراحة،
    # ونوجّه للواجهة الرسومية التي تعرض العربي صح، ونكمل عملنا.
    Write-Host ""
    Write-Host "تنبيه — طريقة العرض: نافذة الأوامر القديمة في ويندوز لا تعرض الحروف العربية موصولة (تظهر معكوسة أو منفصلة)." -ForegroundColor Yellow
    Write-Host "للعرض الصحيح: استخدم الواجهة الرسومية Start-Owner-Toolkit.cmd، أو ثبّت Windows Terminal وأعد تشغيل هذا الملف." -ForegroundColor Yellow
    Write-Host "أوامر هذه الشاشة تعمل كما هي رغم شكل الحروف." -ForegroundColor DarkGray
    Write-Host ""
}
$ToolkitRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-ActiveDb.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Setup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Doctor.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Package.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Upgrade.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Client.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-License.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-LicenseMode.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-OwnerGate.ps1")

$script:PgAdminPassword = $null
$script:PgAppRole = ""

function Write-Line {
    param([string]$Text = "", [string]$Color = "Gray")
    Write-Host $Text -ForegroundColor $Color
}

function Read-PasswordFromConsole {
    param([string]$Prompt)
    $secure = Read-Host $Prompt -AsSecureString
    $ptr = [IntPtr]::Zero
    try {
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    } finally {
        if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    }
}

function Connect-AdminConsole {
    if (-not [string]::IsNullOrEmpty($script:PgAdminPassword)) {
        Set-PgAdminCredential -Password $script:PgAdminPassword
        if (Test-PgAdminCredential) { return $true }
    }
    $password = Read-PasswordFromConsole "كلمة سر مدير PostgreSQL (postgres)"
    if ([string]::IsNullOrEmpty($password)) { return $false }
    Set-PgAdminCredential -Password $password
    if (-not (Test-PgAdminCredential)) {
        Clear-PgAdminCredential
        Write-Line "كلمة السر غير صحيحة." "Red"
        return $false
    }
    $script:PgAdminPassword = $password
    return $true
}

function Update-ConsoleRole {
    try {
        $values = Read-EnvFile -Path (Get-EnvFilePath)
        if ($values.Contains("POSTGRES_PORT") -and $values["POSTGRES_PORT"]) { Set-PgEndpoint -Port ([int]$values["POSTGRES_PORT"]) }
        if ($values.Contains("DATABASE_URL") -and $values["DATABASE_URL"]) {
            $script:PgAppRole = (Get-DatabaseUrlParts -Url $values["DATABASE_URL"]).User
        }
    } catch { }
}

function Show-Status {
    Update-ConsoleRole
    $status = Get-ErpStatus
    Write-Line ""
    Write-Line "=== حالة البرنامج ===" "Cyan"
    Write-Line ("مجلد البرنامج: " + $status.AppRoot)
    Write-Line ("ملف الإعداد: " + $(if ($status.EnvFile) { "موجود" } else { "غير موجود (لم يُنفّذ الإعداد الأول)" }))
    Write-Line ("بايثون: " + $(if ($status.Python) { $status.Python } else { "غير مثبت" }))
    Write-Line ("الواجهة المبنية: " + $(if ($status.FrontendBuilt) { "جاهزة" } else { "غير مبنية" }))
    Write-Line ("قاعدة البيانات: " + $(if ($status.DatabaseOk) { $status.DatabaseName + " (PostgreSQL " + $status.ServerVersion + ")" } else { "غير متصلة — " + $status.DatabaseError }))
    Write-Line ("الخلفية: " + $(if ($status.BackendRunning) { "تعمل" } else { "متوقفة" }))
    Write-Line ("الواجهة: " + $(if ($status.FrontendRunning) { "تعمل" } else { "متوقفة" }))
    Write-Line (Get-LicenseModeSummary)
    Write-Line (Get-OwnerGateSummary)
    Write-Line ("الرابط: " + $status.Url)
}

function Start-Server {
    Update-ConsoleRole
    $status = Get-ErpStatus
    if (-not $status.EnvFile) { throw "لم يُنفّذ الإعداد الأول بعد — اختر 5." }
    if (-not $status.DatabaseOk) { throw ("قاعدة البيانات غير متصلة: " + $status.DatabaseError) }
    if (-not $status.FrontendBuilt) { throw "الواجهة غير مبنية — اختر 8 لبنائها." }
    # نفس قاعدة واجهة الأداة: migrate قبل التشغيل — كود جديد على مخطط قديم
    # بيرجع ٥٠٠ في أول تحميل (حادثة ٢ يناير).
    Write-Line "تحديث قاعدة البيانات قبل التشغيل ..."
    $migrate = Invoke-ErpManage -Arguments @("migrate", "--noinput") -OnLine { param($l) Write-Line $l } -TimeoutSec 3600
    if ($migrate.ExitCode -ne 0) { throw "فشل تحديث قاعدة البيانات (migrate) — البرنامج لن يشتغل على مخطط قديم." }
    Start-ErpBackend -OnLine { param($l) Write-Line $l }
    Start-ErpFrontend -OnLine { param($l) Write-Line $l }
    $url = Open-ErpBrowser
    Write-Line ("البرنامج يعمل: " + $url) "Green"
    foreach ($ip in (Get-LocalIPv4)) { Write-Line ("من أي جهاز على الشبكة: http://" + $ip + ":" + (Get-ToolkitConfig).FrontendPort + "/") }
}

function Show-Doctor {
    $report = Get-ErpDoctorReport
    Write-Line ""
    Write-Line "=== الفحص الشامل ===" "Cyan"
    foreach ($row in $report) {
        $color = switch ($row.Status) { "OK" { "Green" } "WARN" { "Yellow" } default { "Red" } }
        Write-Line ("[" + $row.Status + "] " + $row.Check + ": " + $row.Detail) $color
        if ($row.Hint) { Write-Line ("        → " + $row.Hint) "Gray" }
    }
}

function Invoke-SetupWizard {
    Write-Line ""
    Write-Line "=== الإعداد الأول ===" "Cyan"
    Write-Line "سيُنشأ مستخدم قاعدة بيانات وقاعدة جديدة ومفاتيح، ثم تُجهَّز الجداول."
    $dbName = Read-Host "اسم قاعدة البيانات [erp_v3]"
    if ([string]::IsNullOrWhiteSpace($dbName)) { $dbName = "erp_v3" }
    $companyName = Read-Host ("اسم الشركة [" + $dbName + "]")
    if ([string]::IsNullOrWhiteSpace($companyName)) { $companyName = $dbName }
    $companyName = $companyName.Trim()
    $roleName = Read-Host "اسم مستخدم قاعدة البيانات [erp]"
    if ([string]::IsNullOrWhiteSpace($roleName)) { $roleName = "erp" }
    $adminPassword = Read-PasswordFromConsole "كلمة سر مدير PostgreSQL (postgres)"
    if ([string]::IsNullOrEmpty($adminPassword)) { Write-Line "أُلغي." "Yellow"; return }
    $createSuper = (Read-Host "إنشاء حساب مدير للنظام؟ (ن/ي) [ي]")
    $wantSuper = ($createSuper -ne "ن" -and $createSuper -ne "n" -and $createSuper -ne "no")
    $superName = "owner"; $superMail = "owner@localhost"; $superPass = ""
    if ($wantSuper) {
        $entered = Read-Host "اسم حساب المدير [owner]"
        if (-not [string]::IsNullOrWhiteSpace($entered)) { $superName = $entered.Trim() }
        $entered = Read-Host "بريد حساب المدير [owner@localhost]"
        if (-not [string]::IsNullOrWhiteSpace($entered)) { $superMail = $entered.Trim() }
        $superPass = Read-PasswordFromConsole "كلمة سر حساب المدير"
    }
    Write-Line ""
    Write-Line "مجلد النسخ الاحتياطي" "White"
    Write-Line "ممنوع يكون جوه مجلد البرنامج: لو البرنامج اتمسح أو اتعاد تنصيبه، النسخ هتضيع معاه."
    $backupDir = ""
    while (-not $backupDir) {
        $entered = Read-Host ("مجلد النسخ [" + (Get-DefaultBackupDirectory) + "]")
        if ([string]::IsNullOrWhiteSpace($entered)) { $entered = Get-DefaultBackupDirectory }
        try {
            $backupDir = Initialize-BackupDirectory -Path $entered -Confirm {
                param($question)
                $answer = Read-Host ($question + " (ن/ي) [ن]")
                return ($answer -match '^(ي|نعم|y|yes)$')
            }
        } catch {
            Write-Line $_.Exception.Message "Red"
        }
    }
    Write-Line ("مجلد النسخ: " + $backupDir)

    Write-Line ""
    Write-Line "مجلد مفاتيح النسخ" "White"
    Write-Line "منفصل عن مجلد النسخ: المفتاح جنب النسخة المشفرة يلغي فايدة التشفير."
    $keyDir = ""
    while (-not $keyDir) {
        $entered = Read-Host ("مجلد المفاتيح [" + (Get-DefaultKeyDirectory) + "]")
        if ([string]::IsNullOrWhiteSpace($entered)) { $entered = Get-DefaultKeyDirectory }
        try {
            $keyDir = Initialize-KeyDirectory -Path $entered -BackupDir $backupDir
        } catch {
            Write-Line $_.Exception.Message "Red"
        }
    }
    Write-Line ("مجلد المفاتيح: " + $keyDir)
    $build = Read-Host "بناء الواجهة بعد الإعداد؟ (ن/ي) [ي]"
    $wantBuild = ($build -ne "ن" -and $build -ne "n" -and $build -ne "no")
    $confirm = Read-Host "اكتب موافق للمتابعة"
    if ($confirm -ne "موافق" -and $confirm -ne "yes" -and $confirm -ne "y") { Write-Line "أُلغي." "Yellow"; return }
    $savedBackupDir = Set-BackupDirectory -Path $backupDir
    $savedKeyDir = Set-KeyDirectory -Path $keyDir -BackupDir $savedBackupDir
    $savedConfig = Get-ToolkitConfig
    $savedConfig.CompanyName = $companyName
    Save-ToolkitConfig -Config $savedConfig
    $result = Initialize-ErpInstallation -AdminPassword $adminPassword -DatabaseName $dbName -RoleName $roleName `
        -CreateSuperuser:$wantSuper -SuperuserName $superName -SuperuserEmail $superMail -SuperuserPassword $superPass `
        -BuildFrontend:$wantBuild -OnLine { param($l) Write-Line $l }
    $script:PgAdminPassword = $adminPassword
    Write-Line ""
    Write-Line ("تم الإعداد الأول. قاعدة البيانات: " + $result.Database) "Green"
    Write-Line ("ملف الإعداد: " + $result.EnvPath)
    Write-Line ("مجلد النسخ الاحتياطي: " + $savedBackupDir)
    Write-Line ("اسم الشركة (لملف المفتاح): " + $companyName)
    Write-Line ("مجلد المفاتيح: " + $savedKeyDir)
    Write-Line "النسخة والمفتاح في مكانين مختلفين — متحطهمش في نفس المكان." "Yellow"
    Write-Line "احفظ مفتاح النسخ الاحتياطي التالي في مكان آمن خارج الجهاز:" "Yellow"
    Write-Line $result.BackupKey "Yellow"
    Write-Line "احفظه بره الجهاز. من غيره مفيش نسخة بتتفتح." "Yellow"
}

function Show-Databases {
    if (-not (Connect-AdminConsole)) { return }
    Update-ConsoleRole
    $active = ""
    try { $active = (Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL")).Database } catch { }
    $list = Get-PgDatabaseList -ActiveDatabase $active
    Write-Line ""
    Write-Line "=== قواعد البيانات ===" "Cyan"
    # القاعدة الشغالة أولًا وباسمها وأعدادها: نفس منطق الواجهة (من .env)
    $snapshot = Get-ActiveDatabaseSnapshot -Refresh
    Write-Line ("  " + (Format-ActiveDatabaseLine -Info $snapshot.Info)) "Cyan"
    if ($snapshot.Contents) { Write-Line ("  " + (Format-ActiveDatabaseContentsLine -Info $snapshot.Info -Contents $snapshot.Contents).Text) }
    foreach ($db in $list) {
        $mark = @()
        if ($db.Active) { $mark += "الحالية" }
        if ($db.IsErp) { $mark += "جداول البرنامج" }
        Write-Line ("  " + $db.Name + "  |  المالك: " + $db.Owner + "  |  " + $db.Size + "  |  " + ($mark -join " — "))
    }
}

function Backup-Now {
    if (-not (Connect-AdminConsole)) { return }
    $active = ""
    try { $active = (Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL")).Database } catch { }
    if (-not $active) { Write-Line "لا توجد قاعدة مضبوطة في .env" "Red"; return }
    $path = New-ErpBackup -Database $active -OnLine { param($l) Write-Line $l }
    Write-Line ("نسخة مشفرة: " + $path) "Green"
}

function Show-Backups {
    $list = Get-BackupFileList
    Write-Line ""
    Write-Line ("=== النسخ في " + (Get-BackupDirectory) + " ===") "Cyan"
    if ($list.Count -eq 0) { Write-Line "لا توجد نسخ بعد."; return }
    foreach ($file in $list) { Write-Line ("  " + $file.Date + "  " + $file.Size + "  " + $file.Name) }
}

function Restore-Backup {
    if (-not (Connect-AdminConsole)) { return }
    $file = Read-Host "مسار ملف النسخة"
    if (-not (Test-Path -LiteralPath $file)) { Write-Line "الملف غير موجود." "Red"; return }
    $keyFiles = @(Find-BackupKeyFile -File $file)
    if ($keyFiles.Count -gt 0) {
        Write-Line ("مجلد المفاتيح: " + (Get-KeyDirectory))
        Write-Line ("فيه ملفات مفتاح، منها: " + (Split-Path -Leaf $keyFiles[0]) + ". منه تعرف المفتاح الصح.")
    } else {
        Write-Line ("مجلد المفاتيح: " + (Get-KeyDirectory) + " (فاضي أو مش موجود).")
    }
    $target = Read-Host "اسم قاعدة جديدة للاستعادة"
    if ([string]::IsNullOrWhiteSpace($target)) { return }
    $active = ""
    try { $active = (Get-DatabaseUrlParts -Url (Get-EnvValue -Key "DATABASE_URL")).Database } catch { }
    # المفتاح: نجرب مفتاح .env الحالي، ولو مش بيفتح الملف نسأل عن المفتاح القديم
    $keyInfo = $null
    try {
        $keyInfo = Resolve-BackupKeyForFile -File $file -ReadKey { param($prompt) Read-PasswordFromConsole $prompt } -OnLine { param($l) Write-Line $l }
    } catch {
        Write-Line $_.Exception.Message "Red"
        return
    }
    $restored = Restore-ErpBackup -File $file -TargetDatabase $target.Trim() -ActiveDatabase $active -BackupKey $keyInfo.Key -OnLine { param($l) Write-Line $l }
    Write-Line ("تمت الاستعادة إلى: " + $restored) "Green"
    if ($keyInfo.Source -eq "entered") {
        Write-Line "تمت الاستعادة بالمفتاح الذي أدخلته (مش المفتاح الحالي في .env)." "Yellow"
    } else {
        Write-Line "تمت الاستعادة بالمفتاح الحالي الموجود في .env."
    }
}

function Build-FrontendMenu {
    Build-ErpFrontend -OnLine { param($l) Write-Line $l }
    Write-Line "الواجهة جاهزة." "Green"
}

function Show-Requirements {
    $report = Get-PrerequisiteReport
    Write-Line ""
    Write-Line "=== المتطلبات ===" "Cyan"
    foreach ($item in $report) {
        $color = switch ($item.Status) { "OK" { "Green" } "WARN" { "Yellow" } default { "Red" } }
        Write-Line ("[" + $item.Status + "] " + $item.Name + ": " + $item.Detail) $color
        if ($item.Hint) { Write-Line ("        → " + $item.Hint) }
        if ($item.Link) { Write-Line ("        رابط التنزيل: " + $item.Link) "Cyan" }
    }
}

function Install-PythonMenu {
    Write-Line ""
    Write-Line "=== تثبيت Python تلقائيًا ===" "Cyan"
    $result = Install-PythonRuntime -OnLine { param($l) Write-Line $l }
    $color = "Red"
    if ($result.Ok) { $color = "Green" }
    Write-Line (Format-InstallResultLine "Python" $result) $color
}

function Install-NodeMenu {
    Write-Line ""
    Write-Line "=== تثبيت Node.js تلقائيًا ===" "Cyan"
    $result = Install-NodeRuntime -OnLine { param($l) Write-Line $l }
    $color = "Red"
    if ($result.Ok) { $color = "Green" }
    Write-Line (Format-InstallResultLine "Node.js" $result) $color
}

function Install-AllMenu {
    Write-Line ""
    Write-Line "=== تثبيت كل المتطلبات ===" "Cyan"
    $summary = Install-ErpPrerequisites -OnLine { param($l) Write-Line $l }
    foreach ($item in $summary.Items) {
        $color = "Red"
        if ($item.Result.Ok) { $color = "Green" }
        Write-Line (Format-InstallResultLine $item.Name $item.Result) $color
    }
    Write-Line ""
    Write-Line (Get-PostgresGuidanceText -Status $summary.Postgres) "Cyan"
}

function Set-RemoteDatabaseMenu {
    Write-Line ""
    Write-Line "=== قاعدة البيانات على خادم آخر في الشبكة ===" "Cyan"
    $hostName = Read-Host "اسم الخادم أو عنوان IP"
    if ([string]::IsNullOrWhiteSpace($hostName)) { Write-Line "أُلغي." "Yellow"; return }
    $portText = Read-Host "المنفذ [5432]"
    $port = 5432
    if (-not [string]::IsNullOrWhiteSpace($portText) -and -not [int]::TryParse($portText.Trim(), [ref]$port)) { Write-Line "منفذ غير صالح." "Red"; return }
    $user = Read-Host "اسم المستخدم [erp]"
    if ([string]::IsNullOrWhiteSpace($user)) { $user = "erp" }
    $database = Read-Host "اسم القاعدة [erp_v3]"
    if ([string]::IsNullOrWhiteSpace($database)) { $database = "erp_v3" }
    $password = Read-PasswordFromConsole "كلمة سر المستخدم"
    if ([string]::IsNullOrEmpty($password)) { Write-Line "أُلغي." "Yellow"; return }
    Write-Line "اختبار الاتصال ..." "Cyan"
    $check = Test-ErpDatabaseConnection -HostName $hostName.Trim() -Port $port -User $user.Trim() -Password $password -Database $database.Trim()
    if (-not $check.Ok) { Write-Line ("فشل الاتصال — لم يُحفظ شيء: " + $check.Detail) "Red"; return }
    Write-Line ($check.Detail) "Green"
    $answer = Read-Host "أحفظ هذا الاتصال في .env؟ (ن/ي) [ي]"
    if ($answer -eq "ن" -or $answer -eq "n" -or $answer -eq "no") { Write-Line "لم يُحفظ شيء." "Yellow"; return }
    $saved = Set-ErpDatabaseTarget -HostName $hostName.Trim() -Port $port -User $user.Trim() -Password $password -Database $database.Trim()
    Write-Line $saved.Message "Green"
}

function Use-LocalDatabaseMenu {
    Write-Line ""
    Write-Line "=== استخدام PostgreSQL المحلي ===" "Cyan"
    $local = Get-PostgresLocalStatus
    Write-Line (Get-PostgresGuidanceText -Status $local) "Cyan"
    $values = Read-EnvFile -Path (Get-EnvFilePath)
    if (-not $values.Contains("DATABASE_URL")) { Write-Line "لا يوجد DATABASE_URL في .env بعد — نفّذ الإعداد الأول (5)." "Yellow"; return }
    $parts = Get-DatabaseUrlParts -Url $values["DATABASE_URL"]
    $saved = Set-ErpDatabaseTarget -HostName "127.0.0.1" -Port $local.Port -User $parts.User -Password $parts.Password -Database $parts.Database
    Write-Line $saved.Message "Green"
}

Write-Line "==============================================" "Cyan"
Write-Line "  أداة المالك — Admrail ERP v3 (نسخة الطرفية)" "Cyan"
Write-Line "==============================================" "Cyan"
try { Write-Line ("مجلد البرنامج: " + (Get-AppRoot)) } catch { Write-Line $_.Exception.Message "Red" }

function New-PackageMenu {
    Write-Line ""
    Write-Line "بناء حزمة عميل (بدون سورس)" "White"
    $buildDir = Find-ClientBuildDir -RepoRoot (Get-AppRoot)
    if ($buildDir) {
        Write-Line ("مخرج البناء: " + $buildDir) "Green"
    } else {
        $buildDir = Read-Host "مسار مخرج بناء Nuitka (المجلد الذي فيه erp-backend.exe)"
    }
    $customer = Read-Host "اسم العميل (يظهر في VERSION.txt فقط) [بدون]"
    $dbPassword = New-StrongPassword -Length 24
    $defaultParent = Join-Path ([Environment]::GetFolderPath("MyDocuments")) ("ERP-Client-" + (Get-Date -Format "yyyyMMdd-HHmm"))
    $parentDir = Read-Host ("المجلد الأب للحزمة [" + $defaultParent + "]")
    if ([string]::IsNullOrWhiteSpace($parentDir)) { $parentDir = $defaultParent }
    $folderName = Get-PackageFolderName -Customer $customer
    $outDir = Join-Path $parentDir.Trim().Trim('"') $folderName
    if (Test-Path -LiteralPath $outDir -PathType Container) {
        $typed = Read-Host ("المجلد " + $outDir + " موجود وهيتم مسحه. اكتب اسم المجلد (" + $folderName + ") للتأكيد")
        if ($typed -cne $folderName) { Write-Line "أُلغي — لم يُمسح شيء." "Yellow"; return }
    }
    Write-Line ""
    Write-Line ("كلمة سر مستخدم قاعدة البيانات لهذا العميل: " + $dbPassword) "Yellow"
    Write-Line "استخدمها عند إنشاء مستخدم قاعدة البيانات على جهاز العميل، ثم لن تظهر مرة أخرى." "DarkGray"
    $licenseFile = Read-Host "مسار ملف الترخيص (Enter للتخطي)"
    $zipAnswer = Read-Host "إنتاج ملف zip؟ (ن/ي) [ي]"
    $result = New-ErpClientPackage -BuildDir $buildDir -OutDir $outDir -Customer $customer -DbPassword $dbPassword `
        -LicenseFile $licenseFile -LicenseCheck:($licenseFile -ne "") -Zip:($zipAnswer -ne "ن") `
        -OnLine { param($line) Write-Line $line }
    Write-Line ""
    Write-Line ("الحزمة: " + $result.Path) "Green"
    Write-Line ("عدد الملفات: " + $result.Files + " - الحجم: " + $result.SizeMb + " ميجابايت")
    if ($result.Zip) { Write-Line ("الملف المضغوط: " + $result.Zip) "Green" }
    Write-Line ""
    Write-Line "قبل التسليم: الترخيص موجود، PostgreSQL مثبت على جهاز العميل، وتجربة دوسة واحدة على جهاز نظيف." "Yellow"
}

function New-DemoDataMenu {
    Write-Line ""
    Write-Line "بيانات تجريبية للعرض" "White"
    Write-Line "تشتغل على قاعدة فاضية فقط. لو فيه شركة أو قيود، هترفض ولا تلمس شيء." "Yellow"
    $name = Read-Host "اسم الشركة [شركة تجريبية للعرض]"
    if (-not $name) { $name = "شركة تجريبية للعرض" }
    # لا قيمة افتراضية مكتوبة: من ADMRAIL_OWNER_PASSWORD أو تُكتب الآن فقط.
    $password = $env:ADMRAIL_OWNER_PASSWORD
    if (-not $password) {
        $secure = Read-Host -AsSecureString "كلمة سر مستخدمي العرض"
        $password = (New-Object System.Net.NetworkCredential("", $secure)).Password
    }
    if (-not $password) {
        Write-Line "لازم كلمة سر: اضبط ADMRAIL_OWNER_PASSWORD أو اكتبها عند الطلب. لا قيمة افتراضية في الملف." "Red"
        return
    }
    $result = Invoke-ErpManage -Arguments @("seed_demo", "--name", $name, "--password", $password) -OnLine { param($line) Write-Line $line }
    if ($result.ExitCode -ne 0) {
        Write-Line ""
        Write-Line "الزرع لم يكتمل. لا شيء نصف مكتوب: كل شيء يُلغى معًا." "Red"
        Write-Line (($result.Error + " " + $result.Output).Trim()) "DarkGray"
        return
    }
    Write-Line ""
    Write-Line (($result.Output).Trim()) "Green"
    Write-Line ""
    Write-Line ("الدخول: owner أو sales — كلمة السر: " + $password) "Yellow"
}

function Set-LicenseModeMenu {
    Write-Line ""
    Write-Line "=== وضع الترخيص على هذا الجهاز ===" "Cyan"
    Write-Line (Get-LicenseModeSummary)
    Write-Line ""
    Write-Line "1) ترخيص — مفتاح موقّع، وحدود الأنشطة والفروع والمستخدمين حسب المفتاح (زي نسخ العملاء)"
    Write-Line "2) بدون ترخيص — كل الأنشطة والفروع والمستخدمين بلا حد، بلا مفتاح ولا مدة، على الجهاز ده بس"
    Write-Line "0) رجوع"
    $pick = Read-Host "اختر رقمًا"
    $target = ""
    if ($pick -eq "1") { $target = "license" }
    if ($pick -eq "2") { $target = "none" }
    if (-not $target) { return }
    try {
        $state = Set-LicenseMode -Mode $target
    } catch {
        Write-Line $_.Exception.Message "Yellow"
        if ($target -ne "license") { throw }
        $answer = Read-Host "أكمل بوضع «ترخيص» رغم إن مفيش ملف ترخيص؟ (ن/ي) [ن]"
        if ($answer -ne "ي" -and $answer -ne "y" -and $answer -ne "yes") { Write-Line "لم يتغيّر شيء." "Yellow"; return }
        $state = Set-LicenseMode -Mode $target -AllowMissingLicense
    }
    Write-Line ("اتغيّر الوضع إلى: " + (Get-LicenseModeLabel $state)) "Green"
    Write-Line "أعد تشغيل البرنامج ليأخذ الوضع الجديد." "Yellow"
}

function New-LicenseMenu {
    Write-Line ""
    Write-Line "الترخيص" "White"
    Write-Line (Get-LicenseModeSummary)
    $status = Get-LicenseStatusSummary
    if ($status.PrivateKey) { Write-Line "مفتاح المرخّص: موجود على هذا الجهاز" "Green" }
    else { Write-Line "مفتاح المرخّص: غير موجود (اصنعه مرة واحدة بالخيار 20)" "Yellow" }
    if ($status.License) { Write-Line ("ترخيص البرنامج: " + $status.License) "Green" }
    else { Write-Line "ترخيص البرنامج: غير مسطّب على هذا الجهاز" "Yellow" }
    Write-Line ""
    Write-Line "20) اصنع مفتاح المرخّص (مرة واحدة)"
    Write-Line "21) أصدر ترخيصًا لعميل"
    Write-Line "22) اقرأ بصمة هذا الجهاز"
    Write-Line "23) وضع الترخيص: ترخيص أو بدون" "White"
    Write-Line "0) رجوع" "White"
    $choice = Read-Host "اختر رقمًا"
    switch ($choice) {
        "20" { $null = Invoke-LicenseTool -Action Keygen }
        "21" { $null = Invoke-LicenseTool -Action Issue }
        "22" { $null = Invoke-LicenseTool -Action Fingerprint }
        "23" { Set-LicenseModeMenu }
        "0" { return }
        default { Write-Line "اختيار غير معروف." "Yellow"; return }
    }
}

function Update-InstallMenu {
    <# تحديث البرنامج لإصدار جديد أو الرجوع لإصدار سابق — بلا فقدان بيانات العميل #>
    Write-Line ""
    Write-Line "=== التحديث والرجوع ===" "Cyan"
    $history = Get-ErpUpgradeHistory
    Write-Line ("التثبيت: " + (Get-AppRoot))
    Write-Line ("مجلد الإصدارات: " + $history.root)
    Write-Line ("اللقطات المحفوظة: " + $history.count + " — الحد: " + (Get-ErpVersionKeep))
    foreach ($version in $history.versions) {
        $detail = ""
        if ($version.meta) { $detail = ([string]$version.meta.label + " — " + [string]$version.meta.version) }
        Write-Line ("  • " + $version.name + "  " + $detail)
    }
    Write-Line "1) تحديث من حزمة جديدة"
    Write-Line "2) الرجوع لآخر لقطة إصدار"
    Write-Line "3) تغيير عدد الإصدارات المحفوظة"
    Write-Line "0) رجوع" "White"
    $pick = Read-Host "اختر رقمًا"
    switch ($pick) {
        "1" {
            $package = Read-Host "مسار الحزمة الجديدة (ملف ZIP أو مجلد فيه backend\manage.py)"
            if ([string]::IsNullOrWhiteSpace($package)) { return }
            try { $resolved = Resolve-ErpPackageSource -Source $package } catch { Write-Line $_.Exception.Message "Red"; return }
            $package = if ($resolved.Kind -eq "zip") { [string]$resolved.Path } else { [string]$resolved.Root }
            if ($resolved.Note) { Write-Line ([string]$resolved.Note) "Yellow" }
            Write-Line ("الحزمة: " + $package)
            if (-not (Connect-AdminConsole)) { return }
            $answer = Read-Host "قبل التحديث: نسخة قاعدة ولقطة إصدار. اكتب «تحديث» للمتابعة"
            if ($answer -ne "تحديث") { Write-Line "أُلغي." "Yellow"; return }
            $result = Update-ErpInstall -Target (Get-AppRoot) -Source $package -PgAdminPassword $script:PgAdminPassword -OnLine { param($l) Write-Line $l }
            Write-Line ("اكتمل التحديث. الإصدار: " + $result.Version) "Green"
            Write-Line ("نسخة القاعدة: " + $result.Backup)
            Write-Line ("لقطة الرجوع: " + $result.Snapshot)
        }
        "2" {
            if ($history.count -lt 1) { Write-Line "لا توجد لقطة إصدار للرجوع." "Yellow"; return }
            $latest = $history.versions[0]
            if (-not (Connect-AdminConsole)) { return }
            $answer = Read-Host ("هيتم الرجوع إلى " + $latest.name + " (الكود والقاعدة معًا). اكتب «رجوع» للمتابعة")
            if ($answer -ne "رجوع") { Write-Line "أُلغي." "Yellow"; return }
            $result = Undo-ErpInstall -Target (Get-AppRoot) -Version $latest.path -PgAdminPassword $script:PgAdminPassword -OnLine { param($l) Write-Line $l }
            Write-Line ("تم الرجوع. القاعدة: " + $result.Database + " — السابقة محفوظة باسم: " + $result.SetAsideDb) "Green"
        }
        "3" {
            $text = Read-Host ("عدد الإصدارات المحفوظة [" + (Get-ErpVersionKeep) + "]")
            $value = 0
            if ([int]::TryParse($text, [ref]$value) -and $value -ge 1) {
                Write-Line ("حُفظ: " + (Set-ErpVersionKeep -Keep $value)) "Green"
            } else {
                Write-Line "رقم غير صالح." "Red"
            }
        }
        default { }
    }
}

$running = $true

# قفل كلمة السر: قبل أي قائمة. لو اتلغى أو غلط ٥ مرات، مفيش أي اختيار متاح.
if (-not (Invoke-OwnerGate -Ui Console)) {
    Write-ToolkitLog "لم تُدخل كلمة سر أداة المالك — أُغلقت نسخة الطرفية." "WARN"
    exit 3
}

while ($running) {
    Write-Line ""
    Write-Line "1) حالة البرنامج" "White"
    Write-Line "2) تشغيل البرنامج وفتح المتصفح"
    Write-Line "3) إيقاف البرنامج"
    Write-Line "4) فحص شامل"
    Write-Line "5) الإعداد الأول"
    Write-Line "6) قائمة قواعد البيانات"
    Write-Line "7) نسخة احتياطية الآن"
    Write-Line "8) بناء الواجهة"
    Write-Line "9) قائمة النسخ الاحتياطية"
    Write-Line "10) استعادة نسخة إلى قاعدة جديدة"
    Write-Line "11) فحص المتطلبات"
    Write-Line "12) فتح مجلد السجلات"
    Write-Line "13) تثبيت Python تلقائيًا" "White"
    Write-Line "14) تثبيت Node.js تلقائيًا"
    Write-Line "15) تثبيت كل المتطلبات (Python + Node)"
    Write-Line "16) قاعدة البيانات على خادم آخر في الشبكة"
    Write-Line "17) استخدام PostgreSQL المحلي"
    Write-Line "18) بناء حزمة عميل (بدون سورس)" "White"
    Write-Line "19) املا البرنامج ببيانات تجريبية (للعرض)"
    Write-Line "20) الترخيص ووضعه (ترخيص / بدون ترخيص / مفتاح المرخّص / إصدار ترخيص)" "White"
    Write-Line "21) تحديث البرنامج لإصدار جديد أو الرجوع لإصدار سابق" "White"
    Write-Line "22) كلمة سر أداة المالك (تغييرها / رمز استرجاع جديد)" "White"
    Write-Line "0) خروج" "White"
    $choice = Read-Host "اختر رقمًا"
    try {
        switch ($choice) {
            "1" { Show-Status }
            "2" { Start-Server }
            "3" { Stop-ErpServer -OnLine { param($l) Write-Line $l }; Write-Line "تم الإيقاف." "Green" }
            "4" { Show-Doctor }
            "5" { Invoke-SetupWizard }
            "6" { Show-Databases }
            "7" { Backup-Now }
            "8" { Build-FrontendMenu }
            "9" { Show-Backups }
            "10" { Restore-Backup }
            "11" { Show-Requirements }
            "12" { Start-Process (Join-Path (Get-ToolkitStateRoot) "logs") | Out-Null }
            "13" { Install-PythonMenu }
            "14" { Install-NodeMenu }
            "15" { Install-AllMenu }
            "16" { Set-RemoteDatabaseMenu }
            "17" { Use-LocalDatabaseMenu }
            "18" { New-PackageMenu }
            "19" { New-DemoDataMenu }
            "20" { New-LicenseMenu }
            "21" { Update-InstallMenu }
            "22" { [void](Invoke-OwnerGateChangePassword -Ui Console) }
            "0" { $running = $false }
            default { Write-Line "اختيار غير معروف." "Yellow" }
        }
    } catch {
        Write-Line ("خطأ: " + $_.Exception.Message) "Red"
        Write-ToolkitLog ("خطأ في نسخة الطرفية: " + $_.Exception.Message) "ERROR"
    }
    if ($running -and $choice -ne "0") { [void](Read-Host "اضغط Enter للمتابعة") }
}
