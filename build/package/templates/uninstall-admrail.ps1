#requires -Version 5.1
<#
  إلغاء تثبيت Admrail ERP v3 — من جهاز العميل.

  القاعدة الأولى: **البرنامج يُزال، والبيانات لا تُمس** إلا بطلب صريح مكتوب.
  إلغاء التثبيت الافتراضي لا يلمس قاعدة البيانات، ولا مجلد النسخ الاحتياطية،
  ولا ملف الترخيص، ولا ملف .env. السبب: هذه الأربعة هي الطريق الوحيد للرجوع
  إلى بيانات العميل بعد إزالة البرنامج.

  ما يُزال افتراضيًا (البرنامج وحده):
    * إيقاف البرنامج لو كان يعمل.
    * مهمة النسخ المجدولة "ERP-v3 Scheduled Backups" لو موجودة.
    * قاعدة جدار الحماية "ERP-v3 (TCP <المنفذ>)" لو موجودة.
    * ملفات البرنامج: backend، frontend، static، media، logs، إلخ.

  ما يبقى دائمًا:
    * backups\\        (النسخ الاحتياطية — لا تُحذف في أي حال)
    * license\\        (الترخيص)
    * .env             (فيه مفتاح النسخ الاحتياطي؛ بلا هذا الملف لا تُستعاد النسخ)
    * هذا الملف وملف التشغيل Uninstall-Admrail.cmd

  حذف قاعدة البيانات: خيار منفصل -DropDatabase، ولا يعمل إلا بكتابة اسم قاعدة
  البيانات نفسه، وبعد التأكد من وجود نسخة احتياطية في مجلد backups.

  الاستخدام:
    Uninstall-Admrail.cmd                      (برنامج فقط، بأسئلة تأكيد)
    Uninstall-Admrail.cmd -Silent              (برنامج فقط، بلا أسئلة)
    Uninstall-Admrail.cmd -DropDatabase        (برنامج + قاعدة البيانات، بتأكيد مكتوب)
#>
param(
    [string]$Root = "",
    [switch]$DropDatabase,
    [switch]$Silent
)

$ErrorActionPreference = "Stop"

# ---------------------------------------------------------------- الترميز
try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
} catch { }

$TaskName = "ERP-v3 Scheduled Backups"

function Say([string]$Text) { Write-Host $Text }
function Warn([string]$Text) { Write-Host $Text -ForegroundColor Yellow }
function Fail([string]$Text) {
    Write-Host ""
    Write-Host ("توقف إلغاء التثبيت: " + $Text) -ForegroundColor Red
    exit 1
}

function Read-Confirmation([string]$Prompt) {
    <# كلمة تأكيد تُكتب حرفًا حرفًا. الكلمات إنجليزية لأن كتابة العربية في نافذة
       الأوامر غير موثوقة (نفس مشكلة الترميز)، والشرح نفسه بالعربية. #>
    Write-Host ""
    Write-Host $Prompt -ForegroundColor Yellow
    Write-Host -NoNewline "> "
    $answer = Read-Host
    return ("$answer").Trim()
}

function Get-EnvValue([string]$Path, [string]$Key) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return "" }
    foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        $text = $line.Trim()
        if (-not $text -or $text.StartsWith("#")) { continue }
        $index = $text.IndexOf("=")
        if ($index -lt 1) { continue }
        if ($text.Substring(0, $index).Trim() -eq $Key) {
            $value = $text.Substring($index + 1).Trim()
            if ($value.Length -ge 2) {
                $first = $value.Substring(0, 1)
                $last = $value.Substring($value.Length - 1, 1)
                if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                    $value = $value.Substring(1, $value.Length - 2)
                }
            }
            return $value
        }
    }
    return ""
}

function Get-DatabaseInfo([string]$Url) {
    <# اسم القاعدة والمستخدم وكلمة السر والمضيف والمنفذ من DATABASE_URL. #>
    if ([string]::IsNullOrWhiteSpace($Url)) { return $null }
    $m = [regex]::Match($Url, '^postgres(?:ql)?://(?<user>[^:@/]*)(?::(?<pass>[^@/]*))?@(?<host>[^:/?]+)(?::(?<port>\d+))?/(?<db>[^?]+)')
    if (-not $m.Success) { return $null }
    $port = 5432
    if ($m.Groups["port"].Success) { $port = [int]$m.Groups["port"].Value }
    return @{
        User = [uri]::UnescapeDataString($m.Groups["user"].Value)
        Password = [uri]::UnescapeDataString($m.Groups["pass"].Value)
        Host = $m.Groups["host"].Value
        Port = $port
        Database = [uri]::UnescapeDataString($m.Groups["db"].Value)
    }
}

function Test-BackupExists([string]$BackupDir) {
    <# نسخة احتياطية مقروءة = ملف غير فارغ غير ملف الشرح. #>
    if (-not (Test-Path -LiteralPath $BackupDir -PathType Container)) { return $false }
    $files = Get-ChildItem -LiteralPath $BackupDir -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne "README-AR.txt" -and $_.Length -gt 0 }
    return ($files.Count -gt 0)
}

function Stop-RunningProgram([string]$PackageRoot) {
    <# يوقف erp-backend الذي يعمل من هذا المجلد تحديدًا. #>
    $stopped = 0
    $processes = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like "erp-backend*" }
    foreach ($process in $processes) {
        $path = ""
        try { $path = [string]$process.Path } catch { }
        if ($path -and -not $path.StartsWith($PackageRoot, [System.StringComparison]::OrdinalIgnoreCase)) { continue }
        try {
            Stop-Process -Id $process.Id -Force -ErrorAction Stop
            $stopped++
        } catch {
            Warn ("تعذّر إيقاف العملية " + $process.Id + " — أغلقها يدويًا ثم أعد المحاولة.")
        }
    }
    return $stopped
}

# ---------------------------------------------------------------- البداية
if ([string]::IsNullOrWhiteSpace($Root)) {
    if ($PSScriptRoot) { $Root = $PSScriptRoot } else { $Root = (Get-Location).Path }
}
$Root = (Resolve-Path -LiteralPath $Root).Path
if (-not (Test-Path -LiteralPath (Join-Path $Root "backend") -PathType Container)) {
    Fail ("هذا ليس مجلد تثبيت Admrail — لازم يكون فيه مجلد backend. المسار: " + $Root)
}

$envPath = Join-Path $Root ".env"
$backupDir = Join-Path $Root "backups"
$licenseDir = Join-Path $Root "license"
$port = 8000
$portText = Get-EnvValue $envPath "PORT"
if ($portText -and [int]::TryParse($portText, [ref]$port) -eq $false) { $port = 8000 }
$databaseUrl = Get-EnvValue $envPath "DATABASE_URL"
$database = Get-DatabaseInfo $databaseUrl

Say ""
Say "  إلغاء تثبيت Admrail ERP v3"
Say "  ----------------------------------------"
Say ("  المجلد: " + $Root)
Say ""
Say "  ما سيُزال:"
Say "    * إيقاف البرنامج إن كان يعمل"
Say ("    * مهمة النسخ المجدولة: " + $TaskName + " (إن وُجدت)")
Say ("    * قاعدة جدار الحماية: ERP-v3 (TCP " + $port + ") (إن وُجدت)")
Say "    * ملفات البرنامج (backend، frontend، static، media، logs ...)"
Say ""
Say "  ما سيبقى دائمًا:"
Say ("    * النسخ الاحتياطية: " + $backupDir)
Say ("    * الترخيص: " + $licenseDir)
Say "    * ملف .env (فيه مفتاح النسخ الاحتياطي — بدونه لا تُستعاد النسخ)"
Say ""

if ($DropDatabase -and $Silent) {
    Fail "لا يمكن حذف قاعدة البيانات بلا تأكيد مكتوب. شغّل بدون -Silent."
}
if ($DropDatabase -and -not (Test-BackupExists $backupDir)) {
    Fail ("لا توجد نسخة احتياطية مقروءة في " + $backupDir + ". " +
          "لن أحذف قاعدة بيانات لا نسخة لها. خُذ نسخة أولًا (Start-Admrail.cmd ← النسخ الاحتياطي) ثم أعد المحاولة.")
}

if (-not $Silent) {
    $answer = Read-Confirmation "لإلغاء تثبيت البرنامج (بدون قاعدة البيانات) اكتب: UNINSTALL"
    if ($answer -ne "UNINSTALL") { Fail "لم تُكتب الكلمة المطلوبة — لم يُحذف شيء." }
}

# ---------- 1) إيقاف البرنامج ----------
$stopped = Stop-RunningProgram $Root
if ($stopped -gt 0) { Say ("أُوقف البرنامج: " + $stopped + " عملية.") } else { Say "البرنامج غير مشغّل." }

# ---------- 2) مهمة النسخ المجدولة ----------
$taskRemoved = $false
try {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        try {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
            $taskRemoved = $true
            Say ("أُزيلت مهمة النسخ المجدولة: " + $TaskName)
        } catch {
            Warn ("مهمة النسخ موجودة ولم أستطع إزالتها (تحتاج صلاحية مدير). شغّل كمسؤول: Unregister-ScheduledTask -TaskName '" + $TaskName + "' -Confirm:`$false")
        }
    } else {
        Say "لا توجد مهمة نسخ مجدولة على هذا الجهاز."
    }
} catch {
    Warn "تعذّر فحص مهام النسخ المجدولة (تحتاج صلاحية مدير غالبًا)."
}

# ---------- 3) قاعدة جدار الحماية ----------
$ruleName = "ERP-v3 (TCP " + $port + ")"
try {
    $rule = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
    if ($rule) {
        try {
            Remove-NetFirewallRule -DisplayName $ruleName -ErrorAction Stop
            Say ("أُزيلت قاعدة جدار الحماية: " + $ruleName)
        } catch {
            Warn ("قاعدة الجدار موجودة ولم أستطع إزالتها (تحتاج صلاحية مدير). شغّل كمسؤول: Remove-NetFirewallRule -DisplayName '" + $ruleName + "'")
        }
    } else {
        Say "لا توجد قاعدة جدار حماية لهذا المنفذ."
    }
} catch {
    Warn "تعذّر فحص قواعد جدار الحماية (تحتاج صلاحية مدير غالبًا)."
}

# ---------- 4) قاعدة البيانات: خيار صريح فقط ----------
if ($DropDatabase) {
    if (-not $database) {
        Fail ("لم أستطع قراءة اسم قاعدة البيانات من .env (DATABASE_URL). " +
              "لو أردت حذفها، احذفها يدويًا بـpsql بعد أخذ نسخة احتياطية.")
    }
    Say ""
    Warn "  تحذير — حذف قاعدة البيانات:"
    Warn ("    اسم القاعدة: " + $database.Database + " على " + $database.Host + ":" + $database.Port)
    Warn "    البيانات ستضيع نهائيًا. الطريق الوحيد للرجوع هو النسخ الاحتياطية:"
    Warn ("    " + $backupDir)
    Warn "    الترخيص وملف .env سيبقيان، لكن بلا قاعدة البيانات لا يوجد ما يُستعاد إلا من نسخة."
    $typed = Read-Confirmation ("للمتابعة اكتب اسم قاعدة البيانات نفسه (" + $database.Database + "):")
    if ($typed -ne $database.Database) {
        Fail "اسم قاعدة البيانات غير مطابق — لم تُحذف قاعدة البيانات، وبقيت ملفات البرنامج كما هي."
    }

    $psql = Get-Command psql.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $psql) { $psql = Get-Command psql -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if (-not $psql) {
        Warn "أداة psql غير موجودة على هذا الجهاز، فلا أستطيع حذف قاعدة البيانات من هنا."
        Warn "نفّذ الأمرين التاليين من جهاز فيه psql (أو من pgAdmin):"
        Warn ("  SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '" + $database.Database + "';")
        Warn ("  DROP DATABASE """ + $database.Database + """;")
        Warn "قاعدة البيانات لم تُحذف. سأكمل إزالة ملفات البرنامج. النسخ الاحتياطية باقية في: " + $backupDir
    }

    $previousPassword = $env:PGPASSWORD
    try {
        if ($database.Password) { $env:PGPASSWORD = $database.Password }
        $target = @("-h", $database.Host, "-p", [string]$database.Port, "-U", $database.User, "-d", "postgres")
        & $psql.Source @target "-v" "ON_ERROR_STOP=1" "-c" ("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '" + $database.Database + "';") | Out-Null
        if ($LASTEXITCODE -ne 0) { Warn "تعذّر قطع الاتصالات بقاعدة البيانات — قد تكون مفتوحة من برنامج آخر." }
        & $psql.Source @target "-v" "ON_ERROR_STOP=1" "-c" ("DROP DATABASE """ + $database.Database + """;") | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Say ("حُذفت قاعدة البيانات: " + $database.Database)
            Say "المستخدم (role) لم يُحذف: قد يكون مستخدمًا في قاعدة أخرى. لحذفه يدويًا: DROP ROLE ..."
        } else {
            Warn "فشل حذف قاعدة البيانات — راجع الرسالة أعلاه. النسخ الاحتياطية باقية."
        }
    } finally {
        $env:PGPASSWORD = $previousPassword
    }
} else {
    Say ""
    Say "قاعدة البيانات لم تُمس (وهذا هو الافتراضي). لحذفها: Uninstall-Admrail.cmd -DropDatabase"
}

# ---------- 5) ملفات البرنامج ----------
$keep = @(
    (Join-Path $Root "backups"),
    (Join-Path $Root "license"),
    (Join-Path $Root ".env"),
    (Join-Path $Root "uninstall-admrail.ps1"),
    (Join-Path $Root "Uninstall-Admrail.cmd")
)
$removed = 0
$failed = 0
foreach ($item in (Get-ChildItem -LiteralPath $Root -Force)) {
    $isKept = $false
    foreach ($path in $keep) {
        if ($item.FullName -eq $path) { $isKept = $true; break }
    }
    if ($isKept) { continue }
    try {
        Remove-Item -LiteralPath $item.FullName -Recurse -Force -ErrorAction Stop
        $removed++
    } catch {
        $failed++
        Warn ("تعذّر حذف: " + $item.Name)
    }
}
Say ""
Say ("أُزيل: " + $removed + " عنصرًا من ملفات البرنامج.")
if ($failed -gt 0) { Warn ("بقي " + $failed + " عنصرًا لم يُحذف — أغلق أي برنامج يستخدمها وأعد المحاولة.") }
Say ""
Say "بقي في المجلد (لا تحذفه):"
Say ("  * " + $backupDir)
Say ("  * " + $licenseDir)
Say ("  * " + $envPath)
Say ""
Say "بعد التأكد من حفظ النسخ الاحتياطية خارج الجهاز، يمكنك حذف المجلد نفسه يدويًا:"
Say ("  " + $Root)
Say ""
exit 0
