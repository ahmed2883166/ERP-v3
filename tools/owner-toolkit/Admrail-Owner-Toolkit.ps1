#requires -Version 5.1
<#
    Admrail ERP v3 — Owner Toolkit
    أداة المالك لويندوز: تشغيل/إيقاف البرنامج، الإعداد الأول، مدير قاعدة
    البيانات، الأدوار والصلاحيات، النسخ الاحتياطي، والتشخيص — بواجهة عربية.

    التشغيل: انقر مرتين على Start-Owner-Toolkit.cmd
    بلا واجهة:  -StartServer  (تشغيل وفتح المتصفح)
                -StopServer   (إيقاف)
                -SelfTest     (فحص سريع في الطرفية)
#>
[CmdletBinding()]
param(
    [switch]$StartServer,
    [switch]$StopServer,
    [switch]$SelfTest
)

$ErrorActionPreference = "Stop"

# ============================================================================
# سطر البداية: يُكتب على الديسك قبل أي كود آخر، ولو المسار الأساسي فشل نكتب في TEMP.
# الغرض: لو الأداة وقعت في أي لحظة يكون عندنا أثر مكتوب.
# ============================================================================
$script:ToolkitLogPath = $null
try {
    $logBase = $env:LOCALAPPDATA
    if ([string]::IsNullOrWhiteSpace($logBase)) { $logBase = $env:TEMP }
    $logDir = Join-Path $logBase "Admrail ERP v3\OwnerToolkit\logs"
    if (-not (Test-Path -LiteralPath $logDir -PathType Container)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
    $script:ToolkitLogPath = Join-Path $logDir ("owner-toolkit-" + (Get-Date -Format "yyyyMMdd") + ".log")
    Add-Content -LiteralPath $script:ToolkitLogPath -Value ("[{0}] START أداة المالك — PowerShell {1} — {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $PSVersionTable.PSVersion, [Environment]::OSVersion.VersionString) -Encoding UTF8
} catch {
    try {
        $script:ToolkitLogPath = Join-Path $env:TEMP ("owner-toolkit-" + (Get-Date -Format "yyyyMMdd") + ".log")
        Add-Content -LiteralPath $script:ToolkitLogPath -Value ("[{0}] START (مسار احتياطي في TEMP)" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss")) -Encoding UTF8
    } catch { }
}
if ($script:ToolkitLogPath) { Write-Host ("السجل: " + $script:ToolkitLogPath) }
$ToolkitRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-ActiveDb.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-BackupKeyNote.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-ClientKeys.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Setup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-PgReset.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Doctor.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Package.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Upgrade.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Client.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-License.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-LicenseMode.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-OwnerGate.ps1")

# تنظيف السجلات القديمة من أي سر مكتوب (مرة عند التشغيل).
try { Remove-SecretsFromLogs -Directory (Split-Path -Parent $script:ToolkitLogPath) } catch { }

$script:Busy = $false
$script:PgAdminPassword = $null
$script:PgAppRole = ""
$script:LogBox = $null
$script:LogLast = $null
$script:LogGroup = $null
$script:LogToggle = $null
$script:SetupStatusText = $null
$script:LogRowStyle = $null
$script:Form = $null
$script:StatusText = $null
$script:UrlText = $null
$script:DbGrid = $null
$script:DbStack = $null
$script:ActiveDbNameLabel = $null
$script:ActiveDbCountsLabel = $null
$script:RoleGrid = $null
$script:BackupGrid = $null
$script:DoctorGrid = $null
$script:PrereqGrid = $null
$script:InstallGrid = $null
$script:PgStatusText = $null

function Write-Ui {
    param([string]$Text, [string]$Level = "INFO")
    Write-ToolkitLog $Text $Level
    if ($script:LogBox) {
        $stamp = Get-Date -Format "HH:mm:ss"
        $script:LogBox.AppendText("[$stamp] $Text" + [Environment]::NewLine)
        $script:LogBox.SelectionStart = $script:LogBox.TextLength
        $script:LogBox.ScrollToCaret()
        [System.Windows.Forms.Application]::DoEvents()
    }
    if ($script:LogLast) {
        $script:LogLast.Text = ("[" + (Get-Date -Format "HH:mm:ss") + "] " + $Text)
    }
}

function Get-StatusWord {
    <# كلمة الحالة كما يراها المستخدم — عربي دائمًا، بلا OK/WARN/FAIL. #>
    param([string]$Status)
    switch ($Status) {
        "OK" { return "جاهز" }
        "WARN" { return "تحذير" }
        "FAIL" { return "مشكلة" }
        default { return "غير معروف" }
    }
}

function ConvertTo-ArabicError {
    <#
      يترجم أشهر أخطاء PowerShell/ويندوز إلى جملة عربية يفهمها المستخدم.
      النص الإنجليزي الأصلي يُعرض كتفصيل تقني منفصل، لا كبديل عن الشرح.
    #>
    param([string]$Message)
    if ([string]::IsNullOrWhiteSpace($Message)) { return "خطأ غير معروف." }
    # رسائلنا العربية تُعرض كما هي. تحويلها إلى «حدث خطأ غير متوقع» كان يخفي
    # السبب الحقيقي عن المالك — ده اللي حصل فعلًا في خطوة اختيار الحزمة.
    if ($Message -match "[\u0600-\u06FF]") { return $Message.Trim() }
    $rules = @(
        @{ Pattern = 'Cannot overwrite variable (\S+) because it is read-only or constant'; Arabic = 'تعذّر تخصيص قيمة لمتغيّر محجوز في PowerShell باسم {0}؛ المتغيّر ده داخلي للقراءة فقط.' },
        @{ Pattern = "The property '([^']+)' cannot be found on this object"; Arabic = 'الخاصية {0} غير موجودة على هذا العنصر في هذه النسخة من ويندوز.' },
        @{ Pattern = "Cannot find path '([^']+)'"; Arabic = 'المسار غير موجود: {0}' },
        @{ Pattern = "Access to the path '([^']+)' is denied"; Arabic = 'الوصول مرفوض إلى المسار: {0}. شغّل الأداة كمسؤول أو غيّر المجلد.' },
        @{ Pattern = "The term '([^']+)' is not recognized"; Arabic = 'الأمر {0} غير معروف على هذا الجهاز أو غير مثبّت.' },
        @{ Pattern = "is not recognized as an internal or external command"; Arabic = 'أحد الأوامر المطلوبة غير مثبّت على هذا الجهاز.' },
        @{ Pattern = 'Cannot connect to the server'; Arabic = 'تعذّر الاتصال بالخادم. تأكد أن الخدمة تعمل وأن اسم المضيف والمنفذ صحيحان.' },
        @{ Pattern = 'password authentication failed'; Arabic = 'كلمة السر غير صحيحة. راجع بيانات الدخول وأعد المحاولة.' },
        @{ Pattern = 'does not exist'; Arabic = 'العنصر المطلوب غير موجود.' }
    )
    foreach ($rule in $rules) {
        $match = [regex]::Match($Message, $rule.Pattern)
        if ($match.Success) {
            $name = ""
            if ($match.Groups.Count -gt 1) { $name = $match.Groups[1].Value }
            return ($rule.Arabic -f $name)
        }
    }
    return "حدث خطأ غير متوقع. التفصيل التقني في السجل."
}

function Show-UiError {
    param([string]$Message, [string]$Title = "تعذّر إتمام العملية")
    $arabic = ConvertTo-ArabicError $Message
    Write-Ui ($Title + ": " + $arabic) "ERROR"
    $shown = $arabic
    if ($arabic -ne $Message) { $shown = $arabic + [Environment]::NewLine + [Environment]::NewLine + "تفصيل تقني (للإبلاغ): " + $Message }
    [void][System.Windows.Forms.MessageBox]::Show($shown, $Title, [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
}

function Show-UiInfo {
    param([string]$Message, [string]$Title = "تم", [switch]$NoLog)
    if ($NoLog) { Write-ToolkitLog ("نافذة معلومات: " + $Title + " (المحتوى غير مسجّل لأنه يحمل سرًا)") }
    else { Write-Ui $Message }
    [void][System.Windows.Forms.MessageBox]::Show($Message, $Title, [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Information, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
}

function Confirm-Ui {
    param([string]$Message, [string]$Title = "تأكيد")
    $answer = [System.Windows.Forms.MessageBox]::Show($Message, $Title, [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning, [System.Windows.Forms.MessageBoxDefaultButton]::Button2, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
    return ($answer -eq [System.Windows.Forms.DialogResult]::Yes)
}

function Invoke-Ui {
    <# تنفيذ عملية طويلة مع مؤشر انتظار ومنع النقر المزدوج #>
    param([scriptblock]$Action)
    if ($script:Busy) { return }
    $script:Busy = $true
    if ($script:Form) { $script:Form.Cursor = [System.Windows.Forms.Cursors]::WaitCursor }
    try {
        & $Action
    } catch {
        Show-UiError $_.Exception.Message
    } finally {
        $script:Busy = $false
        if ($script:Form) { $script:Form.Cursor = [System.Windows.Forms.Cursors]::Default }
        Update-UiStatus
    }
}

# ----------------------------------------------------------------------------
# أدوات بناء الواجهة
# ----------------------------------------------------------------------------

function Set-UiProp {
    <# يضبط خاصية فقط إن كانت موجودة فعلًا على الكائن.

       السبب: خاصية غير موجودة على عنصر WinForms تُسقط بناء النافذة كله، وأحمد
       لا يستطيع تشغيل الأداة حينها. هنا تُتخطى وتُسجَّل، وتبقى النافذة تفتح.
    #>
    param($Object, [string]$Name, $Value)
    if (-not $Object) { return $false }
    $match = $null
    try { $match = $Object.PSObject.Properties.Match($Name) } catch { return $false }
    if (-not $match -or $match.Count -eq 0) {
        try { Write-ToolkitLog ("خاصية غير متاحة على " + $Object.GetType().Name + ": " + $Name + " — تم تجاهلها") "WARN" } catch { }
        return $false
    }
    try { $Object.$Name = $Value; return $true } catch {
        try { Write-ToolkitLog ("تعذّر ضبط " + $Object.GetType().Name + "." + $Name + ": " + $_.Exception.Message) "WARN" } catch { }
        return $false
    }
}

function New-FormRow {
    <#
      صف واحد: الليبل من اليمين والخانة جنبه في نفس السطر.
      الصف نفسه هو «عنصر واحد» في العمود، فمافيش عنصرين متجاورين على مستوى الصفحة.
    #>
    param([string]$Label, $InputBox, [int]$LabelWidth = 0, [int]$InputWidth = 0, [int]$Height = 0)
    if ($LabelWidth -le 0) { $LabelWidth = Get-UiScale "LabelWidth" }
    if ($InputWidth -le 0) { $InputWidth = Get-UiScale "FieldWidth" }
    if ($Height -le 0) { $Height = Get-UiScale "RowHeight" }
    $row = New-Object System.Windows.Forms.TableLayoutPanel
    $row.ColumnCount = 2
    $row.RowCount = 1
    $row.Width = $LabelWidth + $InputWidth + 8
    $row.Tag = "natural"
    $row.Height = $Height
    $row.Margin = New-Object System.Windows.Forms.Padding(0)
    [void](Set-UiProp $row 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    [void]$row.ColumnStyles.Add((New-Object System.Windows.Forms.ColumnStyle([System.Windows.Forms.SizeType]::Absolute, $LabelWidth)))
    [void]$row.ColumnStyles.Add((New-Object System.Windows.Forms.ColumnStyle([System.Windows.Forms.SizeType]::Absolute, $InputWidth)))
    $lbl = New-UiLabel -Text $Label -X 0 -Y 0 -W $LabelWidth -H $Height
    $lbl.Dock = [System.Windows.Forms.DockStyle]::Fill
    [void](Set-UiProp $lbl 'TextAlign' ([System.Drawing.ContentAlignment]::MiddleRight))
    $lbl.Margin = New-Object System.Windows.Forms.Padding(0, 0, 8, 0)
    if ($InputBox) {
        $InputBox.Width = $InputWidth
        $InputBox.Height = Get-UiScale "FieldHeight"
        $InputBox.Margin = New-Object System.Windows.Forms.Padding(0)
        $InputBox.Dock = [System.Windows.Forms.DockStyle]::Fill
    }
    $row.Controls.Add($lbl, 0, 0)
    if ($InputBox) { $row.Controls.Add($InputBox, 1, 0) }
    return $row
}

function New-GroupHeader {
    <# عنوان مجموعة داخل الصفحة: عريض وأغمق، ويفصله خط رقيق عن ما قبله. #>
    param([string]$Text, [int]$Width = 1040)
    $panel = New-Object System.Windows.Forms.Panel
    $panel.Width = $Width
    $panel.Height = 38
    $panel.Margin = New-Object System.Windows.Forms.Padding(0)
    $title = New-UiLabel -Text $Text -X 0 -Y 6 -W $Width -H 26 -Size (Get-UiScale "GroupTitleSize") -Bold -Color "#1f3a5f"
    $title.Dock = [System.Windows.Forms.DockStyle]::Fill
    $panel.Controls.Add($title)
    $line = New-Object System.Windows.Forms.Panel
    $line.Dock = [System.Windows.Forms.DockStyle]::Bottom
    $line.Height = 1
    $line.BackColor = [System.Drawing.Color]::FromArgb(200, 208, 218)
    $panel.Controls.Add($line)
    return $panel
}

function New-StackPanel {
    <#
      حاوية عمود واحد: كل عنصر تحت الذي قبله، والتمرير تلقائي لو طال المحتوى.
      لا عرض ثابت في أي عنصر: العرض يُحسب من عرض الحاوية ويُعاد مع كل تغيير حجم.
    #>
    param([string]$Key = "")
    $panel = New-Object System.Windows.Forms.Panel
    $panel.Dock = [System.Windows.Forms.DockStyle]::Fill
    $panel.AutoScroll = $true
    [void](Set-UiProp $panel 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $panel.Padding = New-Object System.Windows.Forms.Padding(0)
    $panel.Tag = $Key
    $panel.Add_Resize({
        param($sender, $eventArgs)
        try {
            if ($null -eq $sender) { return }
            $key = ""
            try { $key = [string]$sender.Tag } catch { return }
            if ([string]::IsNullOrEmpty($key)) { return }
            Reflow-Stack -Key $key -StackHost $sender
        } catch {
            try { Write-ToolkitLog ("خطأ أثناء إعادة الرصّ: " + $_.Exception.Message) "ERROR" } catch { }
        }
    })
    return $panel
}

# ----------------------------------------------------------------------------
# نظام المقاسات: كل مقاس في الأداة يأتي من هنا — ممنوع رقم مكتوب مباشرة في الكود.
# ----------------------------------------------------------------------------
$script:UiScale = @{
    FieldHeight     = 28
    ButtonHeight    = 36
    RowHeight       = 28
    Gap             = 8
    GroupGap        = 20
    LabelWidth      = 200
    FieldWidth      = 360
    FontSize        = 9
    GroupTitleSize  = 11
    WindowTitleSize = 14
    Margin          = 16
    MinButtonWidth  = 120
    ButtonPadding   = 48
    BottomBarHeight = 56
    ButtonPaddingX  = 18
}

function Get-UiScale {
    param([string]$Name)
    if ($script:UiScale.ContainsKey($Name)) { return $script:UiScale[$Name] }
    return 0
}

$script:StackCursors = @{}
$script:StackItems = @{}
$script:StackLastWidth = @{}
$script:StackBusy = @{}
$script:StackHosts = @{}

function Reset-Stack {
    param([string]$Key)
    $script:StackCursors[$Key] = (Get-UiScale "Margin")
    $script:StackItems[$Key] = @()
    $script:StackLastWidth[$Key] = -1
    $script:StackBusy[$Key] = $false
}

function Get-StackAvailableWidth {
    <# العرض المتاح داخل الحاوية: عرضها ناقص هامش 12 يمين و12 شمال. #>
    param($StackHost)
    $available = 0
    try { $available = [int]$StackHost.ClientSize.Width } catch { $available = 0 }
    if ($available -le 0) { $available = 900 }
    return [Math]::Max(240, $available - (2 * (Get-UiScale "Margin")))
}

function Reflow-Stack {
    <#
      يرصّ عناصر العمود من أعلى لأسفل بالعرض المتاح. كل عنصر يأخذ عرضه من الحاوية:
      له حد أقصى صريح فيُحترم، وإلا يملأ العرض. فلا يوجد عرض ثابت أكبر من الشاشة.
    #>
    param([string]$Key, $StackHost, [switch]$Force)
    if (-not $script:StackItems.ContainsKey($Key)) { return }
    # حارس ضد حلقة لا نهائية: تغيير عرض عنصر قد يُطلق Resize على الحاوية،
    # فنعيد الرصّ مرة واحدة فقط عند تغيّر العرض فعلًا، وبلا إعادة دخول.
    if ($script:StackBusy.ContainsKey($Key) -and $script:StackBusy[$Key]) { return }
    $available = Get-StackAvailableWidth $StackHost
    if (-not $Force -and $script:StackLastWidth.ContainsKey($Key) -and $script:StackLastWidth[$Key] -eq $available) { return }
    $script:StackBusy[$Key] = $true
    try {
        $script:StackLastWidth[$Key] = $available
        $y = (Get-UiScale "Margin")
        $maxContentWidth = 0
        foreach ($item in $script:StackItems[$Key]) {
            if ($null -eq $item) { continue }
            $control = $item.Control
            if ($null -eq $control) { continue }
            try {
                $width = $available
                if ($item.MaxWidth -gt 0) { $width = $item.MaxWidth }
                elseif ($item.NaturalWidth -gt 0) { $width = $item.NaturalWidth }
                $x = (Get-UiScale "Margin") + [Math]::Max(0, $available - $width)
                $control.Location = New-Object System.Drawing.Point($x, $y)
                $control.Width = $width
                if ($width -gt $maxContentWidth) { $maxContentWidth = $width }
                if ($control.GetType().Name -eq "Label" -and $control.AutoSize) {
                    $control.MaximumSize = New-Object System.Drawing.Size($width, 0)
                }
                $y = $y + $control.Height + $item.Gap
            } catch {
                Write-ToolkitLog ("تعذّر رصّ عنصر: " + $_.Exception.Message) "WARN"
            }
        }
        $scrollWidth = 0
        if ($maxContentWidth -gt $available) { $scrollWidth = $maxContentWidth + (2 * (Get-UiScale "Margin")) }
        $StackHost.AutoScrollMinSize = New-Object System.Drawing.Size($scrollWidth, ($y + (Get-UiScale "Margin")))
        $script:StackCursors[$Key] = $y
    } finally {
        $script:StackBusy[$Key] = $false
    }
}

function Add-StackItem {
    <#
      يضيف عنصرًا إلى العمود ثم يعيد الرصّ: العرض من الحاوية، والارتفاع من العنصر.
      الإضافة إلى الحاوية (Controls.Add) هي ما يجعل العنصر ظاهرًا فعلًا؛ بدونها
      تُبنى العناصر وتبقى التبويبات فارغة — وده كان عيبًا حقيقيًا.
    #>
    param([string]$Key, $StackHost, $Control, [int]$Width = 0, [int]$Gap = 0)
    if ($Gap -le 0) { $Gap = Get-UiScale "Gap" }
    if (-not $StackHost -or -not $Control) {
        Write-ToolkitLog ("عنصر لم يُضف: حاوية أو عنصر فارغ في تبويب " + $Key) "ERROR"
        return
    }
    try {
        if (-not $script:StackItems.ContainsKey($Key)) { Reset-Stack $Key }
        $naturalWidth = 0
        if ([string]$Control.Tag -eq "natural") { $naturalWidth = [int]$Control.Width }
        $script:StackItems[$Key] += [pscustomobject]@{ Control = $Control; MaxWidth = $Width; NaturalWidth = $naturalWidth; Gap = $Gap }
        $script:StackHosts[$Key] = $StackHost
        $StackHost.Controls.Add($Control)
        Reflow-Stack -Key $Key -StackHost $StackHost -Force
    } catch {
        Write-ToolkitLog ("تعذّر إضافة عنصر إلى العمود في تبويب " + $Key + ": " + $_.Exception.Message) "ERROR"
    }
}

function Write-StackDiagnostics {
    <# يسجّل بعد البناء عدد عناصر كل تبويب وأبعاد حاويته — أي تبويب بعدده صفر = عيب. #>
    $total = 0
    foreach ($key in $script:StackItems.Keys) {
        $count = @($script:StackItems[$key]).Count
        $total = $total + $count
        $size = "غير معروفة"
        if ($script:StackHosts.ContainsKey($key) -and $script:StackHosts[$key]) {
            try { $size = ([int]$script:StackHosts[$key].Width).ToString() + "x" + ([int]$script:StackHosts[$key].Height).ToString() } catch { }
        }
        $level = "INFO"
        if ($count -eq 0) { $level = "ERROR" }
        Write-ToolkitLog ("تبويب " + $key + ": " + $count + " عنصرًا — الحاوية " + $size) $level
    }
    Write-ToolkitLog ("إجمالي عناصر التبويبات: " + $total)
}

function New-UiLabel {
    param([string]$Text, [int]$X, [int]$Y, [int]$W = 200, [int]$H = 24, [int]$Size = 0, [switch]$Bold, [string]$Color = "", [switch]$Grow)
    if ($Size -le 0) { $Size = Get-UiScale "FontSize" }
    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Text
    $label.Location = New-Object System.Drawing.Point($X, $Y)
    $label.Size = New-Object System.Drawing.Size($W, $H)
    $label.Font = New-Object System.Drawing.Font("Segoe UI", $Size, $(if ($Bold) { [System.Drawing.FontStyle]::Bold } else { [System.Drawing.FontStyle]::Regular }))
    # الافتراضي ثابت الحجم: النص يلتف داخل الصندوق ولا ينمو فيتراكب مع ما تحته.
    # داخل خلايا TableLayoutPanel يُمرَّر -Grow فينمو رأسيًا والصف يتكفّل به.
    [void](Set-UiProp $label 'AutoSize' $false)
    if ($Grow) {
        [void](Set-UiProp $label 'AutoSize' $true)
        [void](Set-UiProp $label 'MaximumSize' (New-Object System.Drawing.Size($W, 0)))
    }
    [void](Set-UiProp $label 'TextAlign' ([System.Drawing.ContentAlignment]::MiddleRight))
    [void](Set-UiProp $label 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    if ($Color) { $label.ForeColor = [System.Drawing.ColorTranslator]::FromHtml($Color) }
    return $label
}

function New-UiButton {
    <# زر بمقاس موحّد: ارتفاع 36، خط 9، والعرض على قد النص + 48 وبحد أدنى 120 حتى لا يُقصّ العربي. #>
    param([string]$Text, [int]$X, [int]$Y, [int]$W = 0, [int]$H = 0, [scriptblock]$OnClick, [string]$BackColor = "")
    $button = New-Object System.Windows.Forms.Button
    $button.Text = $Text
    $button.Location = New-Object System.Drawing.Point($X, $Y)
    $button.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $height = Get-UiScale "ButtonHeight"
    $width = Get-UiScale "MinButtonWidth"
    try {
        $measured = [System.Windows.Forms.TextRenderer]::MeasureText($Text, $button.Font).Width
        $width = [Math]::Max((Get-UiScale "MinButtonWidth"), ($measured + (Get-UiScale "ButtonPadding")))
    } catch { }
    # العرض والارتفاع الممرّران من مواضع قديمة لا يغيّران المقاس الموحّد.
    $button.Size = New-Object System.Drawing.Size($width, $height)
    $button.Padding = New-Object System.Windows.Forms.Padding((Get-UiScale "ButtonPaddingX"), 0, (Get-UiScale "ButtonPaddingX"), 0)
    $button.Margin = New-Object System.Windows.Forms.Padding(0)
    $button.Tag = "natural"
    [void](Set-UiProp $button 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $button.UseVisualStyleBackColor = $true
    if ($BackColor) { $button.BackColor = [System.Drawing.ColorTranslator]::FromHtml($BackColor) }
    if ($OnClick) { $button.Add_Click($OnClick) }
    return $button
}

function New-UiTextBox {
    <# حقل بمقاس موحّد: ارتفاع 28 وعرض 360، خط 9. #>
    param([int]$X, [int]$Y, [int]$W = 0, [int]$H = 0, [string]$Text = "", [switch]$Password)
    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point($X, $Y)
    $fieldWidth = Get-UiScale "FieldWidth"
    $box.Size = New-Object System.Drawing.Size($fieldWidth, (Get-UiScale "FieldHeight"))
    $box.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $box.Margin = New-Object System.Windows.Forms.Padding(0)
    [void](Set-UiProp $box 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $box.Text = $Text
    if ($Password) { $box.UseSystemPasswordChar = $true }
    return $box
}

function New-UiGrid {
    param([int]$X, [int]$Y, [int]$W, [int]$H, [string[]]$Columns, [string]$KeyColumn = "")
    $grid = New-Object System.Windows.Forms.DataGridView
    $grid.Location = New-Object System.Drawing.Point($X, $Y)
    $grid.Size = New-Object System.Drawing.Size($W, $H)
    $grid.ReadOnly = $true
    $grid.AllowUserToAddRows = $false
    $grid.AllowUserToDeleteRows = $false
    $grid.AllowUserToResizeRows = $false
    $grid.MultiSelect = $false
    $grid.SelectionMode = [System.Windows.Forms.DataGridViewSelectionMode]::FullRowSelect
    [void](Set-UiProp $grid 'AutoSizeColumnsMode' ([System.Windows.Forms.DataGridViewAutoSizeColumnsMode]::Fill))
    $grid.RowHeadersVisible = $false
    # الخلية تلتف بدل أن يُقطع النص أو يخرج عن الجدول، وارتفاع الصف يتمدد معه.
    # كل خاصية هنا محمية: أي اختلاف في إصدار WinForms يُتخطى ولا يُسقط النافذة.
    try {
        if ($grid.DefaultCellStyle) {
            [void](Set-UiProp $grid.DefaultCellStyle 'WrapMode' ([System.Windows.Forms.DataGridViewTriState]::True))
            [void](Set-UiProp $grid.DefaultCellStyle 'Alignment' ([System.Windows.Forms.DataGridViewContentAlignment]::MiddleRight))
        }
        [void](Set-UiProp $grid 'AutoSizeRowsMode' ([System.Windows.Forms.DataGridViewAutoSizeRowsMode]::DisplayedCells))
        if ($grid.RowTemplate) {
            [void](Set-UiProp $grid.RowTemplate 'MinimumHeight' 24)
        }
        [void](Set-UiProp $grid 'ScrollBars' ([System.Windows.Forms.ScrollBars]::Vertical))
        [void](Set-UiProp $grid 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
        if ($grid.ColumnHeadersDefaultCellStyle) {
            [void](Set-UiProp $grid.ColumnHeadersDefaultCellStyle 'Alignment' ([System.Windows.Forms.DataGridViewContentAlignment]::MiddleRight))
            [void](Set-UiProp $grid.ColumnHeadersDefaultCellStyle 'WrapMode' ([System.Windows.Forms.DataGridViewTriState]::True))
        }
    } catch {
        Write-ToolkitLog ("تنسيق الجدول: " + $_.Exception.Message) "WARN"
    }
    $grid.BackgroundColor = [System.Drawing.Color]::White
    $grid.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $grid.ColumnHeadersDefaultCellStyle.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"), [System.Drawing.FontStyle]::Bold)
    foreach ($column in $Columns) {
        $item = New-Object System.Windows.Forms.DataGridViewTextBoxColumn
        $item.Name = $column
        $item.HeaderText = $column
        $item.ReadOnly = $true
        [void]$grid.Columns.Add($item)
    }
    return $grid
}

function New-PrereqGrid {
    <#
      جدول المتطلبات: ثلاثة أعمدة (البند · الحالة · التفصيل/المسار).
      صف واحد لكل بند، وخط واحد لكل صف بارتفاع ثابت، فلا يمكن أن يركب صف على الذي بعده.
      النص الأطول من العمود يُقصّ بـEllipsis، والكامل في tooltip.
    #>
    param([int]$X, [int]$Y, [int]$W = 1060, [int]$H = 300)
    $grid = New-UiGrid -X $X -Y $Y -W $W -H $H -Columns @("البند", "الحالة", "التفصيل / المسار")
    try {
        if ($grid.DefaultCellStyle) {
            [void](Set-UiProp $grid.DefaultCellStyle 'WrapMode' ([System.Windows.Forms.DataGridViewTriState]::False))
        }
        [void](Set-UiProp $grid 'AutoSizeRowsMode' ([System.Windows.Forms.DataGridViewAutoSizeRowsMode]::None))
        if ($grid.RowTemplate) { [void](Set-UiProp $grid.RowTemplate 'Height' 30) }
        if ($grid.Columns.Count -ge 3) {
            $grid.Columns[0].FillWeight = 22
            $grid.Columns[1].FillWeight = 8
            $grid.Columns[2].FillWeight = 70
            foreach ($col in $grid.Columns) {
                if ($col.DefaultCellStyle) {
                    [void](Set-UiProp $col.DefaultCellStyle 'Alignment' ([System.Windows.Forms.DataGridViewContentAlignment]::MiddleRight))
                }
            }
        }
        [void](Set-UiProp $grid 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
        [void](Set-UiProp $grid 'ShowCellToolTips' $true)
        $grid.AllowUserToResizeRows = $false
        # العرض يأتي من التخطيط (Fill + Anchor يمين/يسار)، لا من طول أطول مسار.
        $grid.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
        $grid.Margin = New-Object System.Windows.Forms.Padding(0)
    } catch {
        Write-ToolkitLog ("تنسيق جدول المتطلبات: " + $_.Exception.Message) "WARN"
    }
    return $grid
}

function New-PrereqDisplayText {
    <#
      نص الخلية: يبدأ من أول المسار ويُقصّ من نهايته مع «…»، فلا يضيع أول المسار.
      في RTL كان الرسم يبدأ من آخر النص فيظهر ذيل المسار فقط — القصّ هنا يمنع ذلك قطعيًا.
    #>
    param([string]$Text, [int]$Max = 90)
    if ([string]::IsNullOrEmpty($Text)) { return "" }
    $flat = ($Text -replace "\r?\n", " ").Trim()
    if ($flat.Length -le $Max) { return $flat }
    return ($flat.Substring(0, $Max) + "…")
}

function Set-PrereqGridRows {
    <# يملأ جدول المتطلبات من تقرير الفحص: علامة ملوّنة في عمود الحالة، والتفصيل كاملًا في tooltip. #>
    param($Grid, $Report)
    if (-not $Grid) { return }
    try {
        $Grid.SuspendLayout()
        $Grid.Rows.Clear()
        foreach ($item in $Report) {
            $mark = switch ($item.Status) { "OK" { "✔" } "WARN" { "!" } default { "✗" } }
            $detail = [string]$item.Detail
            $tooltip = $detail
            if ($item.Hint) { $detail = $detail + " — " + [string]$item.Hint; $tooltip = $tooltip + [Environment]::NewLine + [string]$item.Hint }
            if ($item.Link) { $tooltip = $tooltip + [Environment]::NewLine + "رابط التنزيل: " + [string]$item.Link }
            $index = $Grid.Rows.Add([string]$item.Name, $mark, (New-PrereqDisplayText -Text $detail))
            $row = $Grid.Rows[$index]
            $statusCell = $row.Cells[1]
            $statusCell.Style.ForeColor = switch ($item.Status) {
                "OK" { [System.Drawing.Color]::FromArgb(26, 127, 55) }
                "WARN" { [System.Drawing.Color]::FromArgb(176, 120, 0) }
                default { [System.Drawing.Color]::FromArgb(170, 34, 34) }
            }
            $statusCell.Style.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "GroupTitleSize"), [System.Drawing.FontStyle]::Bold)
            $statusCell.Style.Alignment = [System.Windows.Forms.DataGridViewContentAlignment]::MiddleCenter
            $row.Cells[2].ToolTipText = $tooltip
            $row.Cells[0].ToolTipText = [string]$item.Name
        }
        $Grid.ResumeLayout()
    } catch {
        Write-ToolkitLog ("تعذّر تحديث جدول المتطلبات: " + $_.Exception.Message) "WARN"
    }
}

function Show-InputDialog {
    <# نافذة إدخال بعمود واحد: الليبل يمين الحقل، والأزرار تحت بعضها. #>
    param([string]$Title, [string]$Prompt, [string]$Default = "", [switch]$Password, [string]$Note = "")
    $dialog = New-Object System.Windows.Forms.Form
    $dialog.Text = $Title
    $dialog.ClientSize = New-Object System.Drawing.Size(604, $(if ($Note) { 224 } else { 176 }))
    $dialog.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $dialog.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $dialog.MaximizeBox = $false
    $dialog.MinimizeBox = $false
    $dialog.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $dialog.RightToLeftLayout = $true
    $dialog.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))

    $layout = New-Object System.Windows.Forms.TableLayoutPanel
    $layout.Dock = [System.Windows.Forms.DockStyle]::Fill
    $layout.ColumnCount = 1
    $layout.RowCount = $(if ($Note) { 4 } else { 3 })
    $layout.Padding = New-Object System.Windows.Forms.Padding(16)
    [void](Set-UiProp $layout 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))

    $inputBox = New-UiTextBox -X 0 -Y 0 -Text $Default -Password:$Password
    $layout.Controls.Add((New-FormRow -Label $Prompt -InputBox $inputBox), 0, 0)
    $row = 1
    if ($Note) {
        $noteLabel = New-UiLabel -Text $Note -X 0 -Y 0 -W 568 -H 40 -Size 9 -Color "#555555"
        $noteLabel.Dock = [System.Windows.Forms.DockStyle]::Fill
        $noteLabel.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
        $layout.Controls.Add($noteLabel, 0, $row)
        $row++
    }
    $script:__inputResult = $null
    $ok = New-UiButton -Text "موافق" -X 0 -Y 0
    $ok.Anchor = [System.Windows.Forms.AnchorStyles]::Right
    $ok.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $ok.Add_Click({ $script:__inputResult = $inputBox.Text; $dialog.Close() })
    $layout.Controls.Add($ok, 0, $row)
    $row++
    $cancel = New-UiButton -Text "إلغاء" -X 0 -Y 0
    $cancel.Anchor = [System.Windows.Forms.AnchorStyles]::Right
    $cancel.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $cancel.Add_Click({ $script:__inputResult = $null; $dialog.Close() })
    $layout.Controls.Add($cancel, 0, $row)
    $dialog.Controls.Add($layout)
    $dialog.AcceptButton = $ok
    $dialog.CancelButton = $cancel
    [void]$dialog.ShowDialog($script:Form)
    $dialog.Dispose()
    return $script:__inputResult
}

function Show-PackagePicker {
    <#
      اختيار حزمة التحديث بالنقر لا بالكتابة: خانة مسار + «اختار ملف ZIP…»
      (OpenFileDialog) + «اختار مجلد…» (FolderBrowserDialog)، والمسار يتكتب
      في الخانة تلقائيًا. نفس خط ونفس اتجاه واجهة الأداة.
    #>
    param([string]$Title = "تحديث البرنامج", [string]$Default = "")
    $dialog = New-Object System.Windows.Forms.Form
    $dialog.Text = $Title
    $dialog.ClientSize = New-Object System.Drawing.Size(660, 260)
    $dialog.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $dialog.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $dialog.MaximizeBox = $false
    $dialog.MinimizeBox = $false
    $dialog.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $dialog.RightToLeftLayout = $true
    $dialog.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))

    $layout = New-Object System.Windows.Forms.TableLayoutPanel
    $layout.Dock = [System.Windows.Forms.DockStyle]::Fill
    $layout.ColumnCount = 1
    $layout.RowCount = 4
    $layout.Padding = New-Object System.Windows.Forms.Padding(16)
    [void](Set-UiProp $layout 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))

    $pathBox = New-UiTextBox -X 0 -Y 0 -Text $Default
    $layout.Controls.Add((New-FormRow -Label "مسار الحزمة (ZIP أو مجلد مفكوك):" -InputBox $pathBox), 0, 0)

    $pickers = New-Object System.Windows.Forms.FlowLayoutPanel
    $pickers.Dock = [System.Windows.Forms.DockStyle]::Fill
    $pickers.Height = 52
    $pickers.FlowDirection = [System.Windows.Forms.FlowDirection]::RightToLeft
    $pickers.WrapContents = $false
    $pickers.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $pickFile = New-UiButton -Text "اختار ملف ZIP…" -X 0 -Y 0 -W 200 -H 40 -BackColor "#d8f0d8"
    $pickFile.Margin = New-Object System.Windows.Forms.Padding(0, 0, 8, 0)
    $pickFile.Add_Click({
            $browser = New-Object System.Windows.Forms.OpenFileDialog
            $browser.Title = "اختر حزمة التحديث (ZIP)"
            $browser.Filter = "حزمة التحديث (*.zip)|*.zip|كل الملفات (*.*)|*.*"
            if ($browser.ShowDialog($dialog) -eq [System.Windows.Forms.DialogResult]::OK) { $pathBox.Text = $browser.FileName }
        })
    $pickFolder = New-UiButton -Text "اختار مجلد…" -X 0 -Y 0 -W 200 -H 40
    $pickFolder.Add_Click({
            $browser = New-Object System.Windows.Forms.FolderBrowserDialog
            $browser.Description = "اختر مجلد الحزمة (الذي فيه backend\manage.py)"
            if ($browser.ShowDialog($dialog) -eq [System.Windows.Forms.DialogResult]::OK) { $pathBox.Text = $browser.SelectedPath }
        })
    $pickers.Controls.Add($pickFile)
    $pickers.Controls.Add($pickFolder)
    $layout.Controls.Add($pickers, 0, 1)

    $noteLabel = New-UiLabel -Text "الحزمة الجديدة لا تحتاج .env ولا ترخيصًا — بيانات التثبيت الحالي تبقى كما هي. أول خطوة في التحديث: نسخة مشفرة من قاعدة البيانات." -X 0 -Y 0 -W 620 -H 44 -Size 9 -Color "#555555"
    $noteLabel.Dock = [System.Windows.Forms.DockStyle]::Fill
    $noteLabel.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $layout.Controls.Add($noteLabel, 0, 2)

    $script:__packageResult = $null
    $buttons = New-Object System.Windows.Forms.FlowLayoutPanel
    $buttons.Dock = [System.Windows.Forms.DockStyle]::Fill
    $buttons.FlowDirection = [System.Windows.Forms.FlowDirection]::RightToLeft
    $buttons.WrapContents = $false
    $buttons.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $ok = New-UiButton -Text "تحديث" -X 0 -Y 0 -W 140 -H 40 -BackColor "#d8f0d8"
    $ok.Margin = New-Object System.Windows.Forms.Padding(0, 0, 8, 0)
    $ok.Add_Click({ $script:__packageResult = $pathBox.Text; $dialog.Close() })
    $cancel = New-UiButton -Text "إلغاء" -X 0 -Y 0 -W 140 -H 40
    $cancel.Add_Click({ $script:__packageResult = $null; $dialog.Close() })
    $buttons.Controls.Add($ok)
    $buttons.Controls.Add($cancel)
    $layout.Controls.Add($buttons, 0, 3)

    $dialog.Controls.Add($layout)
    $dialog.AcceptButton = $ok
    $dialog.CancelButton = $cancel
    [void]$dialog.ShowDialog($script:Form)
    $dialog.Dispose()
    return $script:__packageResult
}

function Show-BackupKeyNoteUi {
    <#
      نافذة ملاحظة مفتاح النسخ: النص كامل (المفتاح + التحذير) في مربع للقراءة فقط،
      وزر «نسخ» وزر «حفظ في ملف». القيمة لا تُكتب في السجل — المسار فقط.
    #>
    param([string]$Key)
    if ([string]::IsNullOrWhiteSpace($Key)) { $Key = Get-BackupKeyForNote }
    $script:__backupKeyNote = $Key
    $noteText = New-BackupKeyNoteText -Key $Key
    $dialog = New-Object System.Windows.Forms.Form
    $dialog.Text = "مفتاح النسخ الاحتياطي"
    $dialog.ClientSize = New-Object System.Drawing.Size(640, 480)
    $dialog.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $dialog.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $dialog.MaximizeBox = $false
    $dialog.MinimizeBox = $false
    $dialog.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $dialog.RightToLeftLayout = $true
    $dialog.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))

    $layout = New-Object System.Windows.Forms.TableLayoutPanel
    $layout.Dock = [System.Windows.Forms.DockStyle]::Fill
    $layout.ColumnCount = 1
    # صف لكل زر: العمود واحد هنا، فأي إضافتين في نفس الخلية بيتراكبوا فوق بعض.
    $layout.RowCount = 6
    $layout.Padding = New-Object System.Windows.Forms.Padding(16)
    [void](Set-UiProp $layout 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))

    $warning = "المفتاح ده بيفك كل النسخ الاحتياطية. الملاحظة اللي على سطح المكتب مفيش فيها المفتاح نفسه — فيها مكانه وخطوات الاستعادة. احفظ المفتاح في ملف بره مجلد البرنامج وبره مجلد النسخ."
    $warnLabel = New-UiLabel -Text $warning -X 0 -Y 0 -W 580 -H 44 -Size 9 -Color "#a33"
    $warnLabel.Dock = [System.Windows.Forms.DockStyle]::Fill
    $layout.Controls.Add($warnLabel, 0, 0)

    $box = New-Object System.Windows.Forms.TextBox
    $box.Multiline = $true
    $box.ReadOnly = $true
    $box.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $box.WordWrap = $true
    $box.Dock = [System.Windows.Forms.DockStyle]::Fill
    $box.Font = New-Object System.Drawing.Font("Consolas", (Get-UiScale "FontSize"))
    [void](Set-UiProp $box 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $box.Text = $noteText
    $layout.Controls.Add($box, 0, 1)

    $copy = New-UiButton -Text "نسخ" -X 0 -Y 0
    $copy.Anchor = [System.Windows.Forms.AnchorStyles]::Right
    $copy.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $copy.Add_Click({
        try {
            Set-Clipboard -Value $script:__backupKeyNoteText
            Write-Ui "نُسخ نص الملاحظة إلى الحافظة (القيمة غير مسجّلة في السجل)."
        } catch {
            Show-UiError $_.Exception.Message "نسخ الملاحظة"
        }
    })
    $layout.Controls.Add($copy, 0, 2)

    $save = New-UiButton -Text "حفظ في ملف" -X 0 -Y 0
    $save.Anchor = [System.Windows.Forms.AnchorStyles]::Right
    $save.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $save.Add_Click({
        try {
            $saved = Save-BackupKeyNote -Key $script:__backupKeyNote
            Write-Ui ("حُفظت الملاحظة في: " + $saved)
            Show-UiInfo ("حُفظت الملاحظة في:" + [Environment]::NewLine + $saved + [Environment]::NewLine + [Environment]::NewLine + "الصلاحيات مقصورة على حساب ويندوز الحالي.") "ملاحظة المفتاح"
        } catch {
            Show-UiError $_.Exception.Message "ملاحظة المفتاح"
        }
    })
    $layout.Controls.Add($save, 0, 3)

    # المفتاح نفسه يتكتب مرة واحدة في مسار يختاره المستخدم، والتحقق بعده فعلي:
    # قراءة الملف ومقارنة محتواه بالمفتاح، مش checkbox.
    $saveKey = New-UiButton -Text "حفظ المفتاح في مكان أختاره" -X 0 -Y 0
    $saveKey.Anchor = [System.Windows.Forms.AnchorStyles]::Right
    $saveKey.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $saveKey.Add_Click({
        try {
            # الافتراضي لازم يعدّي نفس حارس الحفظ، وإلا أول ضغطة تترفض
            $default = Get-BackupKeySuggestedPath
            $target = Show-InputDialog -Title "مكان حفظ مفتاح النسخ" -Prompt "مسار ملف المفتاح:" -Default $default -Note "لازم يكون بره مجلد البرنامج وبره مجلد النسخ (فلاشة أو مجلد مستندات منفصل). الملف ده بيفك كل النسخ — خد منه نسخة على فلاشة."
            if ([string]::IsNullOrWhiteSpace($target)) { return }
            $savedKey = Save-BackupKeyToUserPath -Path $target.Trim() -Key $script:__backupKeyNote
            $null = Set-EnvValues -Values @{ BACKUP_ENCRYPTION_KEY_FILE = $savedKey }
            $script:__backupKeyNoteText = New-BackupKeyNoteText -Key $script:__backupKeyNote -KeyFilePath $savedKey
            if ($box) { $box.Text = $script:__backupKeyNoteText }
            Write-Ui ("حُفظ المفتاح في: " + $savedKey + " — والمسار اتسجل في .env. اتأكدنا إن الملف موجود ومقروء ومحتواه هو المفتاح.")
            Show-UiInfo ("حُفظ المفتاح في:" + [Environment]::NewLine + $savedKey + [Environment]::NewLine + [Environment]::NewLine + "الملف ده هو اللي بيفك كل النسخ، والنسخ مش هتشتغل من غيره." + [Environment]::NewLine + "خد نسخة منه على فلاشة أو مكان تاني.") "مفتاح النسخ"
        } catch {
            Show-UiError $_.Exception.Message "حفظ مفتاح النسخ"
        }
    })
    $layout.Controls.Add($saveKey, 0, 4)

    $close = New-UiButton -Text "إغلاق" -X 0 -Y 0
    $close.Anchor = [System.Windows.Forms.AnchorStyles]::Right
    $close.Margin = New-Object System.Windows.Forms.Padding(0, 8, 0, 0)
    $close.Add_Click({ $dialog.Close() })
    $layout.Controls.Add($close, 0, 5)

    $script:__backupKeyNoteText = $noteText
    $dialog.Controls.Add($layout)
    $dialog.AcceptButton = $close
    $dialog.CancelButton = $close
    [void]$dialog.ShowDialog($script:Form)
    $dialog.Dispose()
}

function Invoke-PgPasswordResetUi {
    <# إعادة تعيين كلمة سر postgres: تحذير مكتوب، تأكيد صريح، كلمة سر جديدة مرتين #>
    $warning = "إعادة تعيين كلمة سر postgres`n`n" +
        "استخدمها فقط لو PostgreSQL ده جديد أو مش مشترك مع برامج تانية. الخطوات بتفتح الاتصال المحلي بدون كلمة سر لثوانٍ معدودة، وأي برنامج تاني على نفس الجهاز يقدر يدخل في الفترة دي." + "`n`n" +
        "اللي هيحصل: نسخة احتياطية من pg_hba.conf ← trust مؤقت لـ127.0.0.1 و ::1 ← إعادة تشغيل الخدمة ← تعيين كلمة السر ← إرجاع الملف الأصلي وإعادة التشغيل مرة تانية، حتى لو فشل أي شيء في النص." + "`n`n" +
        "لو PostgreSQL ده بيخدم برامج تانية، أوقف هنا واستخدم pgAdmin."
    if (-not (Confirm-Ui $warning "إعادة تعيين كلمة سر postgres")) { return $false }
    $newPassword = Show-InputDialog -Title "كلمة سر postgres الجديدة" -Prompt "اكتب كلمة السر الجديدة لمستخدم postgres:" -Password
    if ([string]::IsNullOrEmpty($newPassword)) { return $false }
    $again = Show-InputDialog -Title "تأكيد كلمة السر" -Prompt "اكتب نفس كلمة السر مرة أخرى:" -Password
    if ($again -ne $newPassword) {
        Show-UiError "الكلمتان غير متطابقتين — لم يتغيّر شيء." "إعادة تعيين كلمة سر postgres"
        return $false
    }
    $script:pgResetSucceeded = $false
    Invoke-Ui {
        $result = Reset-PgAdminPassword -NewPassword $newPassword -Confirm -OnLine { param($line) Write-Ui $line }
        if ($result.Ok) {
            $script:PgAdminPassword = $newPassword
            $script:pgResetSucceeded = $true
            Write-Ui ("تم تغيير كلمة سر postgres والتحقق منها. النسخة الاحتياطية: " + $result.BackupPath)
            Show-UiInfo ("تم تغيير كلمة سر postgres وتم التحقق منها." + "`n`n" + "نسخة pg_hba.conf محفوظة في:" + "`n" + $result.BackupPath) "إعادة تعيين كلمة سر postgres"
        } else {
            Show-UiError ("تعيين كلمة السر تم لكن التحقق فشل — راجع السجل. النسخة الاحتياطية في: " + $result.BackupPath) "إعادة تعيين كلمة سر postgres"
        }
    }
    return $script:pgResetSucceeded
}

function Get-PgAdminFromUi {
    <# يطلب كلمة سر مدير PostgreSQL إن لم تكن في الذاكرة ويتحقق منها #>
    # اكتشاف المنفذ أولًا: الاختبار على 5432 دائمًا يرفض كلمة السر الصحيحة لو التثبيت على منفذ آخر.
    try {
        $localPostgres = Get-PostgresLocalStatus
        if ($localPostgres.Port -gt 0) { Set-PgEndpoint -Port $localPostgres.Port }
    } catch { }
    if (-not [string]::IsNullOrEmpty($script:PgAdminPassword)) {
        Set-PgAdminCredential -Password $script:PgAdminPassword
        if (Test-PgAdminCredential) { return $true }
    }
    $password = Show-InputDialog -Title "دخول مدير PostgreSQL" -Prompt "كلمة سر مستخدم postgres (مدير قاعدة البيانات):" -Password
    if ([string]::IsNullOrEmpty($password)) { return $false }
    Set-PgAdminCredential -Password $password
    if (-not (Test-PgAdminCredential)) {
        Clear-PgAdminCredential
        $script:PgAdminPassword = $null
        $endpoint = Get-PgEndpoint
        Show-UiError ("كلمة سر مدير PostgreSQL غير صحيحة — جرّبنا المستخدم «postgres» على " + $endpoint.HostName + ":" + $endpoint.Port + ". اكتب كلمة السر التي اخترتها وقت تثبيت PostgreSQL.") "دخول غير ناجح"
        if (Confirm-Ui "نسيت كلمة سر postgres؟ ممكن نعملها إعادة تعيين من الأداة." "دخول غير ناجح") {
            if (Invoke-PgPasswordResetUi) { return $true }
        }
        return $false
    }
    $script:PgAdminPassword = $password
    Write-Ui "تم الاتصال بمدير PostgreSQL."
    return $true
}

function Get-ActiveDatabaseName {
    $values = Read-EnvFile -Path (Get-EnvFilePath)
    if ($values.Contains("DATABASE_URL") -and $values["DATABASE_URL"]) {
        try { return (Get-DatabaseUrlParts -Url $values["DATABASE_URL"]).Database } catch { return "" }
    }
    return ""
}

function Get-SelectedRowValue {
    param($Grid, [string]$Column)
    if (-not $Grid -or $Grid.SelectedRows.Count -eq 0) { return $null }
    $cell = $Grid.SelectedRows[0].Cells[$Column]
    if (-not $cell) { return $null }
    return [string]$cell.Value
}

# ----------------------------------------------------------------------------
# الحالة
# ----------------------------------------------------------------------------

function Update-UiStatus {
    try {
        $status = Get-ErpStatus
        $script:PgAppRole = ""
        $values = Read-EnvFile -Path (Get-EnvFilePath)
        if ($values.Contains("POSTGRES_PORT") -and $values["POSTGRES_PORT"]) {
            try { Set-PgEndpoint -Port ([int]$values["POSTGRES_PORT"]) } catch { }
        }
        if ($values.Contains("DATABASE_URL") -and $values["DATABASE_URL"]) {
            try { $script:PgAppRole = (Get-DatabaseUrlParts -Url $values["DATABASE_URL"]).User } catch { }
        }
        $parts = @()
        if ($status.BackendRunning -and $status.FrontendRunning) { $parts += "البرنامج يعمل" }
        elseif ($status.BackendRunning) { $parts += "الخلفية تعمل فقط" }
        elseif ($status.FrontendRunning) { $parts += "الواجهة تعمل فقط" }
        else { $parts += "البرنامج متوقف" }
        # سطر واحد يقول القاعدة الشغالة بالاسم — من .env — وأعدادها،
        # حتى يبان من نظرة واحدة إن البرنامج على قاعدة فاضية.
        $snapshot = $null
        try { $snapshot = Get-ActiveDatabaseSnapshot } catch { $snapshot = $null }
        if ($snapshot) {
            # القرار نفسه داخل Format-ActiveDatabaseStatusLine: نجاح الأعداد = متصلة
            $parts += (Format-ActiveDatabaseStatusLine -Info $snapshot.Info -Contents $snapshot.Contents -Connected ([bool]$status.DatabaseOk))
        } elseif ($status.DatabaseOk) { $parts += ("قاعدة " + $status.DatabaseName + " متصلة") }
        elseif ($status.EnvFile) { $parts += "قاعدة البيانات غير متصلة" }
        else { $parts += "لم يُنفّذ الإعداد الأول" }
        if ($snapshot -and $script:ActiveDbNameLabel) {
            $script:ActiveDbNameLabel.Text = Format-ActiveDatabaseLine -Info $snapshot.Info
        }
        if ($snapshot -and $script:ActiveDbCountsLabel) {
            $countLine = Format-ActiveDatabaseContentsLine -Info $snapshot.Info -Contents $snapshot.Contents
            $script:ActiveDbCountsLabel.Text = $countLine.Text
            try { $script:ActiveDbCountsLabel.ForeColor = [System.Drawing.ColorTranslator]::FromHtml($countLine.Color) } catch { }
        }
        if ($snapshot -and $script:DbStack) {
            try { Reflow-Stack -Key 'db' -StackHost $script:DbStack -Force } catch { }
        }
        if (-not $status.FrontendBuilt) { $parts += "الواجهة غير مبنية" }
        try {
            $licenseState = Get-LicenseMode
            if ($licenseState.EnvExists) {
                if ($licenseState.Mode -eq "none") { $parts += "الترخيص: بدون" } else { $parts += "الترخيص: مفتاح" }
            }
        } catch { }
        if ($script:StatusText) { $script:StatusText.Text = "الحالة: " + ($parts -join " — ") }
        if ($script:UrlText) {
            if ($status.FrontendRunning) { $script:UrlText.Text = "الرابط: " + $status.Url }
            else { $script:UrlText.Text = "الرابط بعد التشغيل: " + $status.Url }
        }
    } catch {
        if ($script:StatusText) { $script:StatusText.Text = "الحالة: تعذّر الفحص — " + $_.Exception.Message }
    }
}

# ----------------------------------------------------------------------------
# عمليات التبويبات
# ----------------------------------------------------------------------------

function Invoke-StartErp {
    Invoke-Ui {
        $status = Get-ErpStatus
        if (-not $status.EnvFile) { throw "لم يُنفّذ الإعداد الأول بعد — افتح تبويب «الإعداد الأول»." }
        if (-not $status.DatabaseOk) { throw ("قاعدة البيانات غير متصلة: " + $status.DatabaseError) }
        if (-not $status.FrontendBuilt) { throw "الواجهة غير مبنية — اضغط «بناء الواجهة» أولًا." }
        # الترحيلات قبل التشغيل: تشغيل كود جديد على مخطط قديم كان بيرجع ٥٠٠ في
        # أول تحميل («تعذّر تحميل بعض البيانات») والحل كان زرار migrate يدوي.
        # المشغّل المترجم بيعمل migrate في كل تشغيل؛ الأداة تعمل نفس الحاجة.
        Write-Ui "تحديث قاعدة البيانات قبل التشغيل ..."
        $migrate = Invoke-ErpManage -Arguments @("migrate", "--noinput") -OnLine { param($line) Write-Ui $line } -TimeoutSec 3600
        if ($migrate.ExitCode -ne 0) {
            throw "فشل تحديث قاعدة البيانات (migrate) — البرنامج لن يشتغل على مخطط قديم. راجع السطور فوق، أو تاب «التشخيص» → «فحص شامل»."
        }
        Start-ErpBackend -OnLine { param($line) Write-Ui $line }
        Start-ErpFrontend -OnLine { param($line) Write-Ui $line }
        $url = Open-ErpBrowser
        Write-Ui ("البرنامج يعمل الآن: " + $url)
        foreach ($ip in (Get-LocalIPv4)) {
            Write-Ui ("من أي جهاز على الشبكة: http://" + $ip + ":" + (Get-ToolkitConfig).FrontendPort + "/")
        }
    }
}

function Invoke-StopErp {
    Invoke-Ui {
        Stop-ErpServer -OnLine { param($line) Write-Ui $line }
        Write-Ui "تم إيقاف البرنامج."
    }
}

function Set-SetupStatus([string]$Text, [string]$Color) {
    <# حالة الإعداد في تبويب «الإعداد»: جاهز أو الخطأ، بلون واضح #>
    if (-not $script:SetupStatusText) { return }
    if ($script:SetupStatusText) { $script:SetupStatusText.Text = $Text }
    if ($Color) { $script:SetupStatusText.ForeColor = [System.Drawing.ColorTranslator]::FromHtml($Color) }
}

function Invoke-FullSetupUi {
    <# إعداد كامل بضغطة واحدة: بايثون + المكتبات + الواجهة + تحقق نهائي #>
    Invoke-Ui {
        Set-SetupStatus "الإعداد يعمل الآن... لا تقفل النافذة (قد يأخذ دقائق)." "#555555"
        $summary = $null
        try {
            $summary = Install-ErpFullSetup -OnLine { param($line) Write-Ui $line }
        } catch {
            $summary = [pscustomobject]@{ Ok = $false; Items = @(); Postgres = $null; Message = ("عطل غير متوقع: " + $_.Exception.Message) }
        }
        $lines = @()
        foreach ($item in $summary.Items) { $lines += (Format-InstallResultLine $item.Name $item.Result) }
        $lines += ""
        $lines += $summary.Message
        if ($summary.Postgres) { $lines += (Get-PostgresGuidanceText -Status $summary.Postgres) }
        if ($summary.Ok) {
            Set-SetupStatus ("جاهز — " + $summary.Message) "#1a7f37"
        } else {
            Set-SetupStatus ("غير جاهز — " + $summary.Message) "#a33"
        }
        try { Update-InstallTabText } catch { }
        try { Update-PrereqText } catch { }
        try { Update-UiStatus } catch { }
        Show-UiInfo ($lines -join [Environment]::NewLine) $(if ($summary.Ok) { "الإعداد اكتمل — جاهز" } else { "الإعداد لم يكتمل" })
    }
}

function Invoke-Doctor {
    if (-not $script:DoctorGrid) { Write-ToolkitLog "جدول التشخيص غير جاهز — تخطي الفحص" "WARN"; return }
    Invoke-Ui {
        Write-Ui "بدء الفحص الشامل ..."
        $report = Get-ErpDoctorReport -OnLine { param($line) Write-Ui $line }
        $script:DoctorGrid.Rows.Clear()
        foreach ($row in $report) {
            $index = $script:DoctorGrid.Rows.Add($row.Check, (Get-StatusWord $row.Status), $row.Detail, $row.Hint)
            $cell = $script:DoctorGrid.Rows[$index].Cells["الحالة"]
            switch ($row.Status) {
                "OK" { $cell.Style.BackColor = [System.Drawing.Color]::FromArgb(226, 245, 226) }
                "WARN" { $cell.Style.BackColor = [System.Drawing.Color]::FromArgb(255, 246, 214) }
                "FAIL" { $cell.Style.BackColor = [System.Drawing.Color]::FromArgb(253, 226, 226) }
            }
        }
        $failures = @($report | Where-Object { $_.Status -eq "FAIL" }).Count
        if ($failures -eq 0) { Write-Ui "الفحص انتهى: لا مشاكل حاجزة." }
        else { Write-Ui ("الفحص انتهى: " + $failures + " مشكلة تحتاج انتباهًا.") "WARN" }
    }
}

function Update-ActiveDbPanel {
    <#
      لوحة «القاعدة الشغالة الآن» في تبويب قاعدة البيانات: اسم القاعدة والبورت
      والمستخدم من .env، وأعداد الشركات والمستخدمين من القاعدة نفسها.
      -Refresh يتجاوز الحفظ المؤقت (بعد تبديل القاعدة أو الترحيل أو زر التحديث).
    #>
    param([switch]$Refresh)
    if (-not $script:ActiveDbNameLabel -and -not $script:ActiveDbCountsLabel) { return }
    $snapshot = Get-ActiveDatabaseSnapshot -Refresh:$Refresh
    if ($script:ActiveDbNameLabel) {
        $script:ActiveDbNameLabel.Text = Format-ActiveDatabaseLine -Info $snapshot.Info
    }
    if ($script:ActiveDbCountsLabel) {
        $line = Format-ActiveDatabaseContentsLine -Info $snapshot.Info -Contents $snapshot.Contents
        $script:ActiveDbCountsLabel.Text = $line.Text
        try { $script:ActiveDbCountsLabel.ForeColor = [System.Drawing.ColorTranslator]::FromHtml($line.Color) } catch { }
    }
    # النص العربي الطويل يلتف ويتمدّد: إعادة الرصّ تحفظ العناصر تحت اللوحة في مكانها
    if ($script:DbStack) {
        try { Reflow-Stack -Key 'db' -StackHost $script:DbStack -Force } catch { }
    }
}

function Update-DbGrid {
    if (-not $script:DbGrid) { Write-ToolkitLog "جدول القواعد غير جاهز — تخطي التحديث" "WARN"; return }
    Invoke-Ui {
        if (-not (Get-PgAdminFromUi)) { return }
        $active = Get-ActiveDatabaseName
        $list = Get-PgDatabaseList -ActiveDatabase $active
        $endpoint = Get-PgEndpoint
        $script:DbGrid.Rows.Clear()
        foreach ($db in $list) {
            $flags = @()
            if ($db.Active) { $flags += "القاعدة الشغالة الآن" }
            if ($db.IsErp) {
                $flags += "جداول البرنامج"
                # عدد الشركات في كل قاعدة فيها جداول البرنامج: يبان على الطول
                # اللي فيها شغل المالك، حتى لو البرنامج فاتح على قاعدة فاضية.
                $counts = Get-DatabaseTableCounts -Database $db.Name -User $script:PgAdminUser -Password $script:PgAdminPassword -HostName $endpoint.HostName -Port $endpoint.Port
                if ($counts.Ok) { $flags += ("الشركات: " + $counts.Companies + " — المستخدمون: " + $counts.Users) }
            }
            $index = $script:DbGrid.Rows.Add($db.Name, $db.Owner, $db.Size, ($flags -join " — "))
            if ($db.Active) {
                # الصف الشغال عريض وأخضر: ما ينفعش يتلخبط مع قاعدة تانية في نفس السيرفر
                $row = $script:DbGrid.Rows[$index]
                foreach ($cell in $row.Cells) {
                    $cell.Style.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"), [System.Drawing.FontStyle]::Bold)
                    $cell.Style.ForeColor = [System.Drawing.Color]::FromArgb(26, 127, 55)
                }
            }
        }
        $line = "عدد قواعد البيانات: " + $list.Count
        if ($active) { $line += " — الشغالة: " + $active }
        Write-Ui $line
    }
}

function Update-RoleGrid {
    if (-not $script:RoleGrid) { Write-ToolkitLog "جدول الأدوار غير جاهز — تخطي التحديث" "WARN"; return }
    Invoke-Ui {
        if (-not (Get-PgAdminFromUi)) { return }
        $roles = Get-PgRoleList
        $script:RoleGrid.Rows.Clear()
        foreach ($role in $roles) {
            $flags = @()
            if ($role.Superuser) { $flags += "مدير" }
            if ($role.CreateDb) { $flags += "ينشئ قواعد" }
            $null = $script:RoleGrid.Rows.Add($role.Name, $(if ($role.Login) { "نعم" } else { "لا" }), ($flags -join " — "), $role.Sessions)
        }
        Write-Ui ("عدد الأدوار: " + $roles.Count)
    }
}

function Update-BackupGrid {
    if (-not $script:BackupGrid) { Write-ToolkitLog "جدول النسخ غير جاهز — تخطي التحديث" "WARN"; return }
    $list = Get-BackupFileList
    $script:BackupGrid.Rows.Clear()
    foreach ($file in $list) {
        $null = $script:BackupGrid.Rows.Add($file.Name, $file.Date, $file.Size, $file.Path)
    }
}

function Invoke-BackupNow {
    Invoke-Ui {
        if (-not (Get-PgAdminFromUi)) { return }
        $active = Get-ActiveDatabaseName
        if (-not $active) { throw "لا توجد قاعدة برنامج مضبوطة في .env." }
        $path = New-ErpBackup -Database $active -OnLine { param($line) Write-Ui $line }
        Update-BackupGrid
        Show-UiInfo ("تم إنشاء نسخة مشفرة:`n" + $path) "نسخة احتياطية"
    }
}

function Invoke-RestoreBackup {
    Invoke-Ui {
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = "اختر ملف النسخة الاحتياطية"
        $dialog.Filter = "نسخ ERP-v3 (*.dump)|*.dump|كل الملفات (*.*)|*.*"
        $dialog.InitialDirectory = Get-BackupDirectory
        if ($dialog.ShowDialog($script:Form) -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $file = $dialog.FileName
        $target = Show-InputDialog -Title "قاعدة الاستعادة" -Prompt "اسم قاعدة جديدة للاستعادة (لن تُلمس القاعدة الحالية):" -Default ("erp_restore_" + (Get-Date -Format "HHmmss")) -Note "بعد نجاح الاستعادة يمكنك تحويل البرنامج إلى القاعدة الجديدة من زر «استخدام هذه القاعدة»."
        if ([string]::IsNullOrWhiteSpace($target)) { return }
        if (-not (Get-PgAdminFromUi)) { return }
        $active = Get-ActiveDatabaseName
        $restored = Restore-ErpBackup -File $file -TargetDatabase $target.Trim() -ActiveDatabase $active -OnLine { param($line) Write-Ui $line }
        Update-DbGrid
        Show-UiInfo ("تمت الاستعادة إلى قاعدة: " + $restored + "`nيمكنك الآن تحويل البرنامج إليها من «استخدام هذه القاعدة».") "استعادة"
    }
}

function Set-ActiveDatabase {
    param([string]$Database)
    Invoke-Ui {
        $envPath = Get-EnvFilePath
        $values = Read-EnvFile -Path $envPath
        $parts = Get-DatabaseUrlParts -Url $values["DATABASE_URL"]
        $url = New-DatabaseUrl -User $parts.User -Password $parts.Password -HostName $parts.Host -Port $parts.Port -Database $Database
        Set-EnvValues -Path $envPath -Values ([ordered]@{ DATABASE_URL = $url; POSTGRES_DB = $Database })
        Write-Ui ("قاعدة البرنامج الحالية أصبحت: " + $Database)
        Write-Ui "أعد تشغيل البرنامج ليأخذ التغيير."
        # اللوحة تاخد القاعدة الجديدة فورًا — وشريط الحالة يتحدّث في نهاية Invoke-Ui
        Reset-ActiveDatabaseCache
        Update-ActiveDbPanel -Refresh
        Show-UiInfo ("تم تحويل البرنامج إلى قاعدة: " + $Database + "`nأعد التشغيل من تبويب «الحالة والتشغيل».")
    }
}

function Invoke-UpdateInstallUi {
    <#
      تحديث بضغطة واحدة: نسخة قاعدة إجبارية ← لقطة إصدار ← كود جديد ← فحص ←
      migrate ← بناء الواجهة ← إعادة تشغيل. أي فشل يقول الخطوة بالاسم ويعرض
      الرجوع فورًا (كود + .env + ترخيص + قاعدة البيانات من نسخة ما قبل التحديث).
    #>
    Invoke-Ui {
        $package = Show-PackagePicker -Title "تحديث البرنامج"
        if ([string]::IsNullOrWhiteSpace($package)) { return }
        # المسار كما اختاره المالك قد يكون مجلد `backend` أو عليه علامات تنصيص
        # من «نسخ كمسار». يُفسَّر مرة واحدة (بايثون، مختبَر) ويُعرض الجذر الصح
        # قبل التأكيد — بدل رفضه بـ«المجلد غير موجود».
        $resolved = Resolve-ErpPackageSource -Source $package
        $packagePath = if ($resolved.Kind -eq "zip") { [string]$resolved.Path } else { [string]$resolved.Root }
        $detected = ""
        if ($resolved.Note) { $detected = "`n(" + [string]$resolved.Note + ")" }
        if (-not (Confirm-Ui ("هيتعمل تحديث البرنامج من:`n" + $packagePath + $detected + "`n`nأول خطوة: نسخة مشفرة من قاعدة البيانات — ولو فشلت، التحديث مش هيكمل.`nبعدها: كود جديد ← فحص ← ترحيلات ← بناء الواجهة ← إعادة التشغيل.`nالبرنامج هيقف أثناء التحديث، وبياناتك (.env والترخيص والمرفقات والنسخ) مش هتتلمس.`n`nنكمّل؟") "تحديث البرنامج")) { return }
        if (-not (Get-PgAdminFromUi)) { return }
        $state = [pscustomobject]@{ Step = ""; Snapshot = ""; Backup = ""; Ok = $false; Error = ""; Restarted = $false }
        $result = $null
        try {
            $result = Update-ErpInstall -Target (Get-AppRoot) -Source $packagePath -PgAdminPassword $script:PgAdminPassword -State ([ref]$state) -OnLine { param($line) Write-Ui $line }
        } catch {
            $reason = $_.Exception.Message
            $where = if ($state.Step) { $state.Step } else { "بداية التحديث" }
            Write-Ui ("توقف التحديث في خطوة: " + $where)
            Show-UiError ($reason) ("التحديث وقف في خطوة: " + $where)
            if ($state.Snapshot) {
                $answer = Confirm-Ui ("تحب ترجع للنسخة السابقة الآن؟`n`nالكود و.env والترخيص هيرجعوا من: " + $state.Snapshot + "`nوقاعدة البيانات من النسخة اللي اتاخدت قبل التحديث." + $(if ($state.Backup) { "`n" + $state.Backup } else { "" })) "رجوع للنسخة السابقة"
                if ($answer) {
                    try {
                        $undo = Undo-ErpInstall -Target (Get-AppRoot) -Version $state.Snapshot -PgAdminPassword $script:PgAdminPassword -OnLine { param($line) Write-Ui $line }
                        Update-VersionsText
                        Show-UiInfo ("تم الرجوع للنسخة السابقة.`n`nقاعدة البيانات: " + $undo.Database + "`nالقاعدة السابقة محفوظة باسم: " + $undo.SetAsideDb + "`n`nشغّل البرنامج من تبويب «الحالة والتشغيل».") "رجوع تم"
                    } catch {
                        Show-UiError ($_.Exception.Message) "الرجوع لم يكتمل"
                    }
                }
            } else {
                Show-UiInfo "التحديث وقف قبل أي تغيير في البرنامج — مفيش حاجة محتاجة رجوع." "مفيش تغيير"
            }
            return
        }
        Update-VersionsText
        $lines = @(
            "اكتمل التحديث.",
            "",
            ("الإصدار: " + $result.Version),
            ("ملفات تغيّرت: " + $result.Copied),
            ("الواجهة: " + $(if ($result.FrontendBuilt) { "اتبنيت الآن" } else { "مبنية داخل الحزمة — لا بناء" })),
            $(if ($result.Migrations) { [string]$result.Migrations.Line } else { "الترحيلات: تعذّر قراءة العدد" }),
            ("ميزان المراجعة: " + $(if ($result.TrialBalance -and $result.TrialBalance.Available) { $result.TrialBalance.Detail } else { "لم تتوفر المقارنة" })),
            ("التشغيل: " + $(if ($result.Restarted) { "البرنامج شغال الآن" } else { "البرنامج واقف — شغّله من «الحالة والتشغيل»" })),
            ("نسخة قاعدة البيانات: " + $result.Backup),
            ("لقطة الرجوع: " + $result.Snapshot)
        )
        if ($result.LogPath) { $lines += ("لوج التحديث: " + $result.LogPath) }
        if ($result.TrialBalance -and $result.TrialBalance.Available -and $result.TrialBalance.Changed) {
            $lines += ""
            $lines += "تحذير: أرقام الميزان تغيّرت — راجعها قبل تسليم العميل (الرجوع متاح من نفس التبويب)."
        }
        Show-UiInfo ($lines -join "`n") "تحديث البرنامج"
    }
}

function Show-LastUpdateReportUi {
    <# تقرير آخر تحديث من الملف المحفوظ في مجلد الإصدارات — بلا فتح تبويب آخر #>
    Invoke-Ui {
        $entry = Get-LastUpdateReport
        if (-not $entry) {
            Show-UiInfo "مفيش تحديث محفوظ لسه. أول تحديث هيكتب تقريره هنا تلقائيًا." "آخر تحديث"
            return
        }
        Show-UiInfo (Format-UpdateReport -Entry $entry) "آخر تحديث"
    }
}

function Invoke-UndoInstallUi {
    <# الرجوع: الكود و.env والترخيص وقاعدة البيانات من لقطة الإصدار معًا #>
    Invoke-Ui {
        $history = Get-ErpUpgradeHistory
        if ($history.count -lt 1) { Show-UiInfo "لا توجد لقطة إصدار للرجوع إليها بعد." "الرجوع لإصدار سابق"; return }
        $latest = $history.versions[0]
        $label = ""
        if ($latest.meta) { $label = ([string]$latest.meta.label + " — " + [string]$latest.meta.version) }
        if (-not (Confirm-Ui ("هيتم الرجوع إلى:`n" + $latest.name + "`n" + $label + "`n`nالكود و.env والترخيص وقاعدة البيانات هيرجعوا معًا.`nالقاعدة الحالية هتتحفظ باسم جديد للمراجعة، مش هتتمسح.`n`nنكمّل؟") "الرجوع لإصدار سابق")) { return }
        if (-not (Get-PgAdminFromUi)) { return }
        $result = Undo-ErpInstall -Target (Get-AppRoot) -Version $latest.path -PgAdminPassword $script:PgAdminPassword -OnLine { param($line) Write-Ui $line }
        Update-VersionsText
        Show-UiInfo ("تم الرجوع إلى: " + $latest.name + "`n`nقاعدة البيانات: " + $result.Database + "`nالقاعدة السابقة محفوظة باسم: " + $result.SetAsideDb + "`nلقطة الحالة قبل الرجوع: " + $result.Snapshot) "الرجوع لإصدار سابق"
    }
}

function Invoke-RecoverInterruptedUi {
    <#
      استرجاع تحديث انقطع في منتصف النسخ. قبل كده كان الحل الوحيد سطر أوامر
      بايثون يدوي (apply بيرفض ويطلب `erp_upgrade.py recover`) — طريق مسدود
      للمالك. هنا زرار واحد: نقرأ السجل، نعرض اللقطة، ونرجّع الكود منها.
    #>
    Invoke-Ui {
        $layout = Get-ErpTargetLayout -Target (Get-AppRoot)
        $journal = Get-ErpUpdateJournal -Layout $layout
        if (-not $journal) { Show-UiInfo "مفيش تحديث منقطع في هذا التثبيت — مفيش سجل تحديث محفوظ." "استرجاع تحديث انقطع"; return }
        $state = [string]$journal.state
        if ($state -eq "done" -or $state -eq "recovered") { Show-UiInfo ("آخر تحديث حالته «" + $state + "» — مفيش حاجة تسترجعها.") "استرجاع تحديث انقطع"; return }
        if (-not (Confirm-Ui ("فيه تحديث انقطع في منتصف النسخ (الحالة: " + $state + ").`n`nهرجّع الكود من اللقطة:`n" + [string]$journal.snapshot + "`n`nبياناتك (.env والترخيص والمرفقات والنسخ) مش هتتلمس.`n`nنكمّل؟") "استرجاع تحديث انقطع")) { return }
        $result = Repair-ErpInterruptedUpdate -Layout $layout -OnLine { param($line) Write-Ui $line }
        if (-not $result) { Show-UiInfo "مفيش حاجة اتغيرت." "استرجاع تحديث انقطع"; return }
        Show-UiInfo ("اترجّع الكود من اللقطة." + "`n`nملفات مستعادة: " + $result.restored + "`nملفات محذوفة: " + $result.removed_count + "`n`nالبرنامج مشتغلش لوحده — ابدأه من زرار «تشغيل».") "استرجاع تحديث انقطع"
    }
}

function Update-VersionsText {
    <# عرض لقطات الإصدارات المتاحة للرجوع #>
    try {
        $history = Get-ErpUpgradeHistory
        $lines = @(
            ("مجلد الإصدارات: " + $history.root),
            ("اللقطات المحفوظة: " + $history.count + " — الحد: " + (Get-ErpVersionKeep)),
            ""
        )
        if ($history.count -eq 0) {
            $lines += "لا توجد لقطات بعد. أول تحديث ينشئ واحدة تلقائيًا قبل أي تغيير."
        }
        foreach ($version in $history.versions) {
            $detail = ""
            if ($version.meta) { $detail = ([string]$version.meta.label + " — " + [string]$version.meta.version) }
            if ($version.meta -and $version.meta.db_backup) { $detail = $detail + " — معها نسخة قاعدة" }
            $lines += ("• " + $version.name + "  " + $detail)
        }
        if ($script:VersionsText) { $script:VersionsText.Text = ($lines -join "`r`n") }
    } catch {
        if ($script:VersionsText) { $script:VersionsText.Text = ("تعذّرت قراءة اللقطات: " + $_.Exception.Message) }
    }
}

function Save-VersionKeepUi {
    <# حفظ عدد الإصدارات المحفوظة للرجوع #>
    Invoke-Ui {
        $text = $script:VersionKeepBox.Text.Trim()
        $value = 0
        if (-not [int]::TryParse($text, [ref]$value) -or $value -lt 1) { throw "اكتب رقمًا صحيحًا 1 أو أكثر." }
        $saved = Set-ErpVersionKeep -Keep $value
        Update-VersionsText
        Write-Ui ("عدد الإصدارات المحفوظة: " + $saved)
    }
}

# ----------------------------------------------------------------------------
# بناء النافذة
# ----------------------------------------------------------------------------

function Invoke-SeedDemoUi {
    Invoke-Ui {
        $name = Show-InputDialog -Title "بيانات تجريبية" -Prompt "اسم الشركة:" -Default "شركة تجريبية للعرض" -Note "تشتغل على قاعدة فاضية فقط. لو فيه شركة أو قيود، ترفض ولا تلمس شيء."
        if ([string]::IsNullOrWhiteSpace($name)) { return }
        # كلمة سر العرض لا تُكتب في الملف أبدًا: تُقرأ من ADMRAIL_OWNER_PASSWORD
        # إن كانت مضبوطة، وإلا يكتبها المستخدم في النافذة الآن (حقل مخفي، بلا قيمة
        # افتراضية). قيمة ثابتة هنا كانت تعني أن كلمة سر حقيقية تُوزّع مع المستودع.
        $password = Show-InputDialog -Title "بيانات تجريبية" -Prompt "كلمة سر مستخدمي العرض:" -Default $env:ADMRAIL_OWNER_PASSWORD -Password -Note "تُقرأ من ADMRAIL_OWNER_PASSWORD إن كانت مضبوطة. لا تُحفظ في أي ملف."
        if ([string]::IsNullOrWhiteSpace($password)) { return }
        $result = Invoke-ErpManage -Arguments @("seed_demo", "--name", $name.Trim(), "--password", $password) -OnLine { param($line) Write-Ui $line }
        if ($result.ExitCode -ne 0) {
            $detail = ($result.Error + " " + $result.Output).Trim()
            Write-Ui "الزرع لم يكتمل. لا شيء نصف مكتوب: كل شيء يُلغى معًا." "ERROR"
            Write-Ui $detail
            throw $detail
        }
        Show-UiInfo (($result.Output).Trim() + "`n`nالدخول: owner أو sales. كلمة السر: " + $password) "بيانات تجريبية"
        Update-DbGrid
    }
}

function Invoke-UpdateDefaultChartUi {
    <# تحديث الدليل الافتراضي للشركات القائمة: معاينة أولًا، والتنفيذ بعد موافقة المستخدم #>
    Invoke-Ui {
        Write-Ui "معاينة تحديث الدليل الافتراضي (الخطوة دي مابتكتبش أي حاجة) ..."
        $preview = Invoke-ErpManage -Arguments @("update_default_chart") -OnLine { param($line) Write-Ui $line }
        if ($preview.ExitCode -ne 0) {
            $detail = ($preview.Error + " " + $preview.Output).Trim()
            Write-Ui "المعاينة لم تكتمل — مفيش أي تغيير اتعمل." "ERROR"
            Write-Ui $detail
            throw $detail
        }
        $previewText = ($preview.Output).Trim()
        if ([string]::IsNullOrWhiteSpace($previewText)) { $previewText = "مفيش شركات تحتاج تحديثًا." }
        # المعاينة في نافذة مستقلة: المستخدم يقرأها كاملة قبل أي قرار.
        [void][System.Windows.Forms.MessageBox]::Show(
            ($previewText + [Environment]::NewLine + [Environment]::NewLine + "دي معاينة بس — مفيش أي تغيير اتعمل. التنفيذ بيحتاج موافقتك في الخطوة اللي بعدها."),
            "معاينة تحديث الدليل الافتراضي",
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Information,
            [System.Windows.Forms.MessageBoxDefaultButton]::Button1,
            [System.Windows.Forms.MessageBoxOptions]::RtlReading)
        $question = "تنفيذ تحديث الدليل الافتراضي الآن؟" + [Environment]::NewLine + [Environment]::NewLine + "هيضيف الحسابات الغائبة بس، ويربط فئات الأصول الناقصة. مفيش حساب موجود هيتغيّر اسمه أو كوده أو يتمسح، ومفيش ربط يدوي هيتلمس."
        if (-not (Confirm-Ui $question "تحديث الدليل الافتراضي")) {
            Write-Ui "أُلغي التحديث — مفيش أي تغيير."
            return
        }
        $result = Invoke-ErpManage -Arguments @("update_default_chart", "--apply") -OnLine { param($line) Write-Ui $line }
        if ($result.ExitCode -ne 0) {
            $detail = ($result.Error + " " + $result.Output).Trim()
            Write-Ui "التحديث لم يكتمل. الشركة اتلغى تعديلها مع بعضه (معاملة واحدة)، والدليل زي ما كان." "ERROR"
            Write-Ui $detail
            throw $detail
        }
        Show-UiInfo (($result.Output).Trim()) "تحديث الدليل الافتراضي"
    }
}

function Invoke-BuildPackageUi {
    Invoke-Ui {
        $buildDir = Find-ClientBuildDir -RepoRoot (Get-AppRoot)
        if (-not $buildDir) {
            $buildDir = Show-InputDialog -Title "بناء حزمة عميل" -Prompt "مسار مخرج بناء Nuitka (المجلد الذي فيه erp-backend.exe):"
            if ([string]::IsNullOrWhiteSpace($buildDir)) { return }
        }
        $customer = Show-InputDialog -Title "بناء حزمة عميل" -Prompt "اسم العميل (يظهر في VERSION.txt فقط):" -Default "بدون"
        $defaultOut = Join-Path ([Environment]::GetFolderPath("MyDocuments")) ("ERP-Client-" + (Get-Date -Format "yyyyMMdd-HHmm"))
        $parentDir = Show-InputDialog -Title "مكان حفظ الحزمة" -Prompt "المجلد الأب للحزمة:" -Default $defaultOut -Note "هيُنشأ داخله مجلد جديد للحزمة باسم العميل. المجلد اللي تختاره نفسه لا يُمسح."
        if ([string]::IsNullOrWhiteSpace($parentDir)) { return }
        $folderName = Get-PackageFolderName -Customer $customer
        $outDir = Join-Path $parentDir.Trim().Trim('"') $folderName
        if (Test-Path -LiteralPath $outDir -PathType Container) {
            $typed = Show-InputDialog -Title "تأكيد إعادة البناء" -Prompt ("المجلد ده موجود وهيتم مسحه وإعادة بنائه:`n" + $outDir + "`n`nاكتب اسم المجلد للتأكيد:") -Note ("اكتب بالحرف: " + $folderName)
            if ($typed -cne $folderName) { Show-UiInfo "أُلغي — لم يُمسح شيء." "بناء حزمة عميل"; return }
        }
        $dbPassword = New-StrongPassword -Length 24
        Write-Ui ("كلمة سر مستخدم قاعدة البيانات لهذا العميل: " + (Hide-Secret $dbPassword) + " — الكاملة تظهر في نافذة النتيجة فقط.")
        $result = New-ErpClientPackage -BuildDir $buildDir -OutDir $outDir -Customer $customer -DbPassword $dbPassword -Zip -OnLine { param($line) Write-Ui $line }
        $lines = @(
            ("الحزمة: " + $result.Path),
            ("عدد الملفات: " + $result.Files + " - الحجم: " + $result.SizeMb + " ميجابايت"),
            ("كلمة سر قاعدة البيانات لهذا العميل: " + $dbPassword),
            "احفظ كلمة السر دي الآن، مش هتظهر تاني."
        )
        if ($result.Zip) { $lines += ("الملف المضغوط: " + $result.Zip) }
        if ($result.Problems -and $result.Problems.Count -gt 0) { $lines += ("مشاكل: " + ($result.Problems -join " | ")) }
        Show-UiInfo ($lines -join [Environment]::NewLine) "حزمة العميل" -NoLog
    }
}

function Invoke-LicenseActionUi {
    param([string]$Action, [string]$Title)
    Invoke-Ui {
        if (-not (Test-LicenseToolAvailable)) { throw "محرك الترخيص غير موجود (license-tool.ps1) بجوار الأداة. أعد تركيب حزمة الأدوات." }
        $code = Invoke-LicenseTool -Action $Action
        if ($code -eq 0) {
            Show-UiInfo ("انتهى محرك الترخيص (" + $Action + ") بنجاح.") $Title
        } else {
            Show-UiError ("انتهى محرك الترخيص (" + $Action + ") بكود " + $code + ". راجع الرسالة التي ظهرت في نافذته.") $Title
        }
        Update-LicenseStatusText
    }
}

function Update-LicenseStatusText {
    if (-not $script:LicenseStatusText) { return }
    $status = Get-LicenseStatusSummary
    $lines = @()
    # الوضع المختار أولًا: هو أول ما يهم المالك — البرنامج يفتح بترخيص ولا بدونه.
    $lines += (Get-LicenseModeSummary)
    $lines += ""
    if ($status.PrivateKey) { $lines += "مفتاح المرخّص: موجود على هذا الجهاز" } else { $lines += "مفتاح المرخّص: غير موجود (اصنعه مرة واحدة بالزر الأول)" }
    if ($status.License) { $lines += ("ترخيص البرنامج: " + $status.License) } else { $lines += "ترخيص البرنامج: غير مسطّب على هذا الجهاز" }
    $lines += ""
    $lines += "المفتاح الخاص ميتطبعش ولا يتشارك. خليه على جهازك بس."
    if ($script:LicenseStatusText) { $script:LicenseStatusText.Text = ($lines -join [Environment]::NewLine) }
}

function Invoke-LicenseModeUi {
    <# اختيار المالك: «ترخيص» أو «بدون» — يُكتب في .env ويُقرأ عند التشغيل #>
    param([Parameter(Mandatory = $true)][ValidateSet("license", "none")][string]$Mode)
    Invoke-Ui {
        $state = Get-LicenseMode
        if (-not $state.EnvExists) { throw "ملف الإعداد .env غير موجود — نفّذ «الإعداد الأول» أولًا." }
        if ($Mode -eq $state.Mode -and $state.Configured) {
            Write-Ui ("وضع الترخيص كما هو: " + (Get-LicenseModeLabel $state))
            Update-LicenseStatusText
            return
        }
        if ($Mode -eq "license" -and -not $state.LicenseFile) {
            $question = "مفيش ملف ترخيص على هذا الجهاز." + [Environment]::NewLine + [Environment]::NewLine + "لو فعّلت «ترخيص» البرنامج هيرفض يفتح لحد ما تحط مفتاحًا سليمًا في مجلد license. تكمل؟"
            if (-not (Confirm-Ui $question "تأكيد وضع الترخيص")) { Write-Ui "أُلغي — الوضع كما هو."; return }
            $state = Set-LicenseMode -Mode $Mode -AllowMissingLicense
        } else {
            $state = Set-LicenseMode -Mode $Mode
        }
        Update-LicenseStatusText
        Write-Ui ("وضع الترخيص الآن: " + (Get-LicenseModeLabel $state))
        $text = "اتغيّر وضع الترخيص إلى «" + (Get-LicenseModeLabel $state) + "»." + [Environment]::NewLine + [Environment]::NewLine + (Get-LicenseModeSummary $state) + [Environment]::NewLine + [Environment]::NewLine + "أعد تشغيل البرنامج ليأخذ الوضع الجديد."
        Show-UiInfo $text "وضع الترخيص"
    }
}

function Request-LicenseModeIfUnset {
    <#
      سؤال المالك مرة واحدة: ترخيص ولا بدون؟ يُسأل فقط بعد وجود .env وقبل أول
      اختيار؛ بعدها الاختيار محفوظ ولا يُسأل تاني (يتغيّر من تبويب الترخيص).
    #>
    $state = Get-LicenseMode
    if (-not $state.EnvExists -or $state.Configured) { return }
    $message = "تحب البرنامج يشتغل على الجهاز ده إزاي؟" + [Environment]::NewLine + [Environment]::NewLine +
        "نعم = ترخيص: مفتاح موقّع مطلوب، وحدود الأنشطة والفروع والمستخدمين حسب المفتاح (زي نسخ العملاء)." + [Environment]::NewLine +
        "لا = بدون ترخيص: كل الأنشطة، والفروع والمستخدمون بلا حد، بلا مفتاح ولا مدة — على الجهاز ده بس." + [Environment]::NewLine + [Environment]::NewLine +
        "إلغاء = أسيبها لحد ما تقرر (الافتراضي ترخيص)."
    $answer = [System.Windows.Forms.MessageBox]::Show($message, "وضع الترخيص", [System.Windows.Forms.MessageBoxButtons]::YesNoCancel, [System.Windows.Forms.MessageBoxIcon]::Question, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
    $mode = ""
    if ($answer -eq [System.Windows.Forms.DialogResult]::Yes) { $mode = "license" }
    if ($answer -eq [System.Windows.Forms.DialogResult]::No) { $mode = "none" }
    if (-not $mode) { Write-Ui "وضع الترخيص لم يُحدَّد بعد — اختره من تبويب «الترخيص»."; return }
    Invoke-LicenseModeUi -Mode $mode
}

function Save-BackupDirFromUi {
    param($Box)
    $previous = Get-BackupDirectory
    try {
        $full = Set-BackupDirectory -Path $Box.Text -Confirm { param($question) Confirm-Ui $question "مجلد النسخ" }
    } catch {
        $Box.Text = $previous
        Show-UiError $_.Exception.Message "مجلد النسخ"
        return
    }
    $Box.Text = $full
    Write-Ui ("مجلد النسخ: " + $full)
    Update-BackupGrid
}

function Save-KeyDirFromUi {
    param($Box)
    $previous = Get-KeyDirectory
    try {
        $full = Set-KeyDirectory -Path $Box.Text -BackupDir (Get-BackupDirectory)
    } catch {
        $Box.Text = $previous
        Show-UiError $_.Exception.Message "مجلد المفاتيح"
        return
    }
    $Box.Text = $full
    Write-Ui ("مجلد المفاتيح: " + $full)
}

function Build-ToolkitWindowCore {
    [System.Windows.Forms.Application]::EnableVisualStyles()
    # أي خطأ غير متوقع داخل الواجهة يُلتقط هنا: يُسجّل ويُعرض بالعربي بدل نافذة ويندوز الإنجليزية.
    try {
        [System.Windows.Forms.Application]::SetUnhandledExceptionMode([System.Windows.Forms.UnhandledExceptionMode]::CatchException)
        [System.Windows.Forms.Application]::add_ThreadException({
            param($sender, $eventArgs)
            $raw = ""
            $where = ""
            try { $raw = $eventArgs.Exception.Message } catch { }
            try { $where = $eventArgs.Exception.ToString() } catch { }
            try { if ($eventArgs.Exception.InnerException) { $where = $where + " | " + $eventArgs.Exception.InnerException.Message } } catch { }
            # تتبّع PowerShell نفسه: يعطي اسم الملف ورقم السطر — أهم من تتبّع .NET
            try {
                $record = $eventArgs.Exception.ErrorRecord
                if ($record) {
                    $where = $where + " | السطر: " + $record.InvocationInfo.ScriptName + ":" + $record.InvocationInfo.ScriptLineNumber
                    $where = $where + " | تتبّع: " + $record.ScriptStackTrace
                }
            } catch { }
            try { Write-ToolkitLog ("خطأ غير متوقع في الواجهة: " + $raw + " | " + $where) "ERROR" } catch { }
            $arabic = "حدث خطأ غير متوقع في الواجهة، لكن الأداة ما زالت تعمل."
            try { $arabic = ConvertTo-ArabicError $raw } catch { }
            try {
                $shown = $arabic + [Environment]::NewLine + [Environment]::NewLine + "التفصيل التقني في السجل: " + $raw
                [void][System.Windows.Forms.MessageBox]::Show($shown, "خطأ غير متوقع", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Warning, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
            } catch { }
        })
    } catch { }
    $form = New-Object System.Windows.Forms.Form
    $form.Text = "Admrail ERP v3 — أداة المالك"
    # الحجم من الشاشة نفسها: لا نافذة أعرض من مساحة العمل، فمافيش عنصر يخرج برة.
    $formWidth = 1120
    $formHeight = 780
    try {
        $workArea = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
        $formWidth = [Math]::Min(1120, [Math]::Max(640, $workArea.Width - 40))
        $formHeight = [Math]::Min(780, [Math]::Max(520, $workArea.Height - 40))
    } catch { }
    $form.Size = New-Object System.Drawing.Size($formWidth, $formHeight)
    $form.MinimumSize = New-Object System.Drawing.Size([Math]::Min(680, $formWidth), [Math]::Min(560, $formHeight))
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $form.RightToLeftLayout = $true
    $form.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $form.BackColor = [System.Drawing.Color]::FromArgb(248, 249, 251)
    $script:Form = $form

    $title = New-UiLabel -Text "أداة المالك — Admrail ERP v3" -X 20 -Y 12 -W 700 -H 34 -Size (Get-UiScale "WindowTitleSize") -Bold
    $appLabel = New-UiLabel -Text "" -X 20 -Y 46 -W 900 -H 22 -Size 9 -Color "#555555"
    try { $appLabel.Text = "مجلد البرنامج: " + (Get-AppRoot) } catch { $appLabel.Text = "مجلد البرنامج: غير محدد" }

    $tabs = New-Object System.Windows.Forms.TabControl
    $tabs.Location = New-Object System.Drawing.Point(20, 74)
    $tabs.Size = New-Object System.Drawing.Size(640, 420)
    [void](Set-UiProp $tabs 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))

    # ---------------- تبويب 1: الحالة والتشغيل ----------------
    $tabRun = New-Object System.Windows.Forms.TabPage
    $tabRun.Text = "الحالة والتشغيل"
    [void](Set-UiProp $tabRun 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    
    $tabs.Controls.Add($tabRun)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackRun = New-StackPanel -Key 'run'
    $tabRun.Controls.Add($stackRun)
    Reset-Stack 'run'

    $script:StatusText = New-UiLabel -Text "الحالة: جارٍ الفحص ..." -X 20 -Y 20 -W 900 -H 30 -Size (Get-UiScale "FontSize") -Bold
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-GroupHeader -Text "الحالة"))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ($script:StatusText)
    $script:UrlText = New-UiLabel -Text "" -X 20 -Y 54 -W 900 -H 26 -Size (Get-UiScale "FontSize") -Color "#0b5ed7"
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ($script:UrlText)

    Add-StackItem -Key 'run' -StackHost $stackRun -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "التشغيل"))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "تشغيل البرنامج وفتح المتصفح" -X 880 -Y 100 -W 220 -H 46 -BackColor "#d8f0d8" -OnClick { Invoke-StartErp }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "إيقاف البرنامج" -X 660 -Y 100 -W 200 -H 46 -BackColor "#f6dcdc" -OnClick { Invoke-StopErp }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "فتح البرنامج في المتصفح" -X 880 -Y 156 -W 220 -H 40 -OnClick { Invoke-Ui { [void](Open-ErpBrowser) } }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "تحديث الحالة" -X 660 -Y 156 -W 200 -H 40 -OnClick { Invoke-Ui { Update-UiStatus; Write-Ui "حُدّثت الحالة." } }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "تشغيل خدمة PostgreSQL" -X 880 -Y 206 -W 220 -H 40 -OnClick {
        Invoke-Ui {
            $name = Start-PgServiceIfStopped
            Write-Ui ("خدمة PostgreSQL تعمل: " + $name)
        }
    }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "فتح مجلد السجلات" -X 660 -Y 206 -W 200 -H 40 -OnClick {
        Invoke-Ui { Start-Process (Join-Path (Get-ToolkitStateRoot) "logs") | Out-Null }
    }))
    $note = New-UiLabel -Text ("البرنامج يعمل محليًا على هذا الجهاز، ويمكن لأي جهاز على نفس الشبكة فتحه من عنوان الجهاز.`nلا حاجة لإنترنت. إيقاف البرنامج لا يمسح أي بيانات.") -X 20 -Y 270 -W 620 -H 60 -Size 9 -Color "#555555"
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ($note)

    # مفتاح التشفير وبصمة الجهاز: الاتنين ظاهرين هنا. المفتاح بدونه لا تُفتح
    # أي نسخة، والبصمة عليها يُصدر الترخيص — وكانا مبثوثين في تبويبات مختلفة.
    Add-StackItem -Key 'run' -StackHost $stackRun -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "مفتاح التشفير وبصمة الجهاز"))
    $keyStatusText = ""
    try { $keyStatusText = Get-OwnerBackupKeyStatusText } catch { $keyStatusText = "مفتاح التشفير: تعذّر فحص المسار." }
    $script:BackupKeyStatusLabel = New-UiLabel -Text $keyStatusText -X 20 -Y 0 -W 900 -H 44 -Size 9 -Color "#555555"
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ($script:BackupKeyStatusLabel)
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "تصدير مفتاح التشفير إلى ملف" -X 880 -Y 0 -W 220 -H 44 -BackColor "#fdf3d8" -OnClick {
        Invoke-Ui {
            $key = Get-BackupKeyForNote
            $dialog = New-Object System.Windows.Forms.SaveFileDialog
            $dialog.Title = "مكان حفظ مفتاح التشفير (فلاشة أو مجلد آمن)"
            $dialog.Filter = "ملف مفتاح (*.key;*.txt)|*.key;*.txt|كل الملفات (*.*)|*.*"
            $dialog.FileName = "backup-encryption.key"
            if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
            $saved = Save-BackupKeyToUserPath -Path $dialog.FileName -Key $key
            if ($script:BackupKeyStatusLabel) { $script:BackupKeyStatusLabel.Text = (Get-OwnerBackupKeyStatusText) }
            Show-UiInfo ("حُفظ المفتاح في:" + [Environment]::NewLine + $saved + [Environment]::NewLine + [Environment]::NewLine + "احتفظ به بعيدًا عن الجهاز — بدونه لا تُفتح أي نسخة.") "تصدير مفتاح التشفير" -NoLog
        }
    }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "مفاتيح العملاء" -X 660 -Y 0 -W 200 -H 44 -OnClick { Show-ClientKeysUi }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "تصدير مفتاح عميل إلى ملف" -X 880 -Y 0 -W 220 -H 44 -OnClick { Export-ClientKeyUi }))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "تسجيل مفتاح عميل من ملف" -X 660 -Y 0 -W 200 -H 44 -OnClick { Register-ClientKeyUi }))
    $script:DeviceFingerprintLabel = New-UiLabel -Text ("بصمة الجهاز: " + (Get-SafeMachineFingerprint)) -X 20 -Y 0 -W 620 -H 30 -Size 9 -Color "#0b5ed7"
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ($script:DeviceFingerprintLabel)
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "انسخ بصمة الجهاز" -X 880 -Y 0 -W 220 -H 40 -OnClick { Copy-DeviceFingerprintUi }))

    Add-StackItem -Key 'run' -StackHost $stackRun -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "منافذ التشغيل"))
    $script:runFrontPort = New-UiTextBox -X 0 -Y 0 -Text ([string](Get-ToolkitConfig).FrontendPort)
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-FormRow -Label "منفذ الواجهة:" -InputBox $script:runFrontPort))
    $script:runBackPort = New-UiTextBox -X 0 -Y 0 -Text ([string](Get-ToolkitConfig).BackendPort)
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-FormRow -Label "منفذ الخلفية:" -InputBox $script:runBackPort))
    Add-StackItem -Key 'run' -StackHost $stackRun -Control ((New-UiButton -Text "حفظ المنافذ" -X 200 -Y 336 -W 160 -H 64 -OnClick {
        Invoke-Ui {
            $front = 0; $back = 0
            if (-not [int]::TryParse($script:runFrontPort.Text.Trim(), [ref]$front) -or $front -lt 1 -or $front -gt 65535) { throw "منفذ الواجهة غير صالح." }
            if (-not [int]::TryParse($script:runBackPort.Text.Trim(), [ref]$back) -or $back -lt 1 -or $back -gt 65535) { throw "منفذ الخلفية غير صالح." }
            if ($front -eq $back) { throw "لا يمكن استخدام نفس المنفذ للواجهة والخلفية." }
            $config = Get-ToolkitConfig
            $config.FrontendPort = $front
            $config.BackendPort = $back
            Save-ToolkitConfig -Config $config
            Write-Ui ("حُفظت المنافذ: الواجهة " + $front + " — الخلفية " + $back + ". أعد تشغيل البرنامج لتطبيقها.")
            Update-UiStatus
        }
    }))

    # ---------------- تبويب 2: الإعداد الأول ----------------
    $tabSetup = New-Object System.Windows.Forms.TabPage
    $tabSetup.Text = "الإعداد الأول"
    [void](Set-UiProp $tabSetup 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabSetup)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackSetup = New-StackPanel -Key 'setup'
    $tabSetup.Controls.Add($stackSetup)
    Reset-Stack 'setup'

    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-UiLabel -Text "الإعداد الأول ينشئ مستخدم قاعدة البيانات وقاعدتها، ويولّد المفاتيح، ويكتب ملف الإعداد، ويجهّز الجداول — بلا أي أوامر." -X 0 -Y 0 -W 900 -H 26 -Size 9 -Color "#555555"))

    # ---- مجموعة 1: قاعدة البيانات ----
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "قاعدة البيانات"))
    $script:setupDb = New-UiTextBox -X 0 -Y 0  -Text "erp_v3"
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-FormRow -Label "اسم قاعدة البيانات:" -InputBox $script:setupDb))
    $script:setupRole = New-UiTextBox -X 0 -Y 0  -Text "erp"
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-FormRow -Label "مستخدم قاعدة البيانات:" -InputBox $script:setupRole))
    $script:setupAdmin = New-UiTextBox -X 0 -Y 0  -Password
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-FormRow -Label "كلمة سر مدير PostgreSQL:" -InputBox $script:setupAdmin))

    # ---- مجموعة 2: حساب المدير ----
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "حساب المدير"))

    $script:chkSuper = New-Object System.Windows.Forms.CheckBox
    $script:chkSuper.Text = "إنشاء حساب مدير للنظام (للدخول إلى /admin/ ولإدارة المستخدمين)"
    $script:chkSuper.Location = New-Object System.Drawing.Point(640, 152)
    $script:chkSuper.Size = New-Object System.Drawing.Size(568, 28)
    $script:chkSuper.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    [void](Set-UiProp $script:chkSuper 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    [void](Set-UiProp $script:chkSuper 'TextAlign' ([System.Drawing.ContentAlignment]::MiddleRight))
    $script:chkSuper.Checked = $true
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($script:chkSuper)

    $script:setupUserName = New-UiTextBox -X 0 -Y 0  -Text "owner"
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-FormRow -Label "اسم حساب المدير:" -InputBox $script:setupUserName))
    $script:setupUserPass = New-UiTextBox -X 0 -Y 0  -Password
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-FormRow -Label "كلمة سر حساب المدير:" -InputBox $script:setupUserPass))
    $script:setupUserMail = New-UiTextBox -X 0 -Y 0  -Text "owner@localhost"
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-FormRow -Label "بريد حساب المدير:" -InputBox $script:setupUserMail))

    $script:chkBuild = New-Object System.Windows.Forms.CheckBox
    $script:chkBuild.Text = "بناء الواجهة بعد الإعداد (يحتاج Node.js)"
    $script:chkBuild.Location = New-Object System.Drawing.Point(640, 286)
    $script:chkBuild.Size = New-Object System.Drawing.Size(568, 28)
    $script:chkBuild.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    [void](Set-UiProp $script:chkBuild 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    [void](Set-UiProp $script:chkBuild 'TextAlign' ([System.Drawing.ContentAlignment]::MiddleRight))
    $script:chkBuild.Checked = $true
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($script:chkBuild)

    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-UiButton -Text "ابدأ الإعداد الأول" -X 640 -Y 322 -W 440 -H 48 -BackColor "#d8f0d8" -OnClick {
        $backupDir = ""
        $keyDir = ""
        try {
            $backupDir = Initialize-BackupDirectory -Path (Get-BackupDirectory) -Confirm { param($question) Confirm-Ui $question "مجلد النسخ" }
            $keyDir = Initialize-KeyDirectory -Path (Get-KeyDirectory) -BackupDir $backupDir
        } catch {
            Show-UiError $_.Exception.Message "مجلدات النسخ والمفاتيح"
            return
        }
        $config = Get-ToolkitConfig
        $config.BackupDir = $backupDir
        $config.KeyDir = $keyDir
        if ([string]::IsNullOrWhiteSpace($config.CompanyName)) {
            $company = Show-InputDialog -Title "اسم الشركة" -Prompt "اسم الشركة (لملف مفتاح النسخ):" -Default $script:setupDb.Text.Trim()
            if (-not [string]::IsNullOrWhiteSpace($company)) { $config.CompanyName = $company.Trim() }
        }
        Save-ToolkitConfig -Config $config
        $summary = "سيُنشأ مستخدم قاعدة بيانات وقاعدة جديدة ومفاتيح، ثم تُجهَّز الجداول. متابعة؟`n`nمجلد النسخ: " + $backupDir + "`nمجلد المفاتيح: " + $keyDir + "`nاسم الشركة: " + $config.CompanyName
        if (-not (Confirm-Ui $summary "الإعداد الأول")) { return }
        Invoke-Ui {
            $result = Initialize-ErpInstallation -AdminPassword $script:setupAdmin.Text -DatabaseName $script:setupDb.Text.Trim() -RoleName $script:setupRole.Text.Trim() -CreateSuperuser:$script:chkSuper.Checked -SuperuserName $script:setupUserName.Text.Trim() -SuperuserEmail $script:setupUserMail.Text.Trim() -SuperuserPassword $script:setupUserPass.Text -BuildFrontend:$script:chkBuild.Checked -OnLine { param($line) Write-Ui $line }
            $script:PgAdminPassword = $script:setupAdmin.Text
            $script:setupAdmin.Text = ""
            $script:setupUserPass.Text = ""
            Update-UiStatus
            Show-UiInfo ("الإعداد الأول اكتمل.`nقاعدة البيانات: " + $result.Database + "`nملف الإعداد: " + $result.EnvPath) "الإعداد الأول"
            $notePath = ""
            try { $notePath = Save-BackupKeyNote -Key $result.BackupKey } catch { Write-ToolkitLog ("تعذّر حفظ ملاحظة مفتاح النسخ: " + $_.Exception.Message) "WARN" }
            if ($notePath) { Write-Ui ("ملاحظة مفتاح النسخ محفوظة في: " + $notePath) }
            Show-BackupKeyNoteUi -Key $result.BackupKey
        }
    }))

    # ---- مجموعة 3: المتطلبات على هذا الجهاز ----
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "المتطلبات على هذا الجهاز"))
    $script:PrereqGrid = New-PrereqGrid -X 0 -Y 0 -W 900 -H 300
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($script:PrereqGrid)
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-UiButton -Text "فحص المتطلبات" -X 0 -Y 0 -W 360 -H 36 -OnClick { Invoke-Ui { Update-PrereqText } }))
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-UiButton -Text "تثبيت متطلبات بايثون" -X 0 -Y 0 -W 360 -H 36 -OnClick { Invoke-Ui { Install-ErpPythonRequirements -OnLine { param($line) Write-Ui $line } } }))
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ((New-UiButton -Text "بناء الواجهة" -X 0 -Y 0 -W 360 -H 36 -OnClick { Invoke-Ui { Build-ErpFrontend -OnLine { param($line) Write-Ui $line }; Update-UiStatus } }))
    # الزر الأساسي في شريط سفلي ثابت: ظاهر دائمًا مهما طال المحتوى، ولا يُقصّ عند حد النافذة.
    $setupBar = New-Object System.Windows.Forms.Panel
    $setupBar.Dock = [System.Windows.Forms.DockStyle]::Bottom
    $setupBar.Height = Get-UiScale "BottomBarHeight"
    $setupBar.Padding = New-Object System.Windows.Forms.Padding((Get-UiScale "Margin"), (Get-UiScale "Gap"), (Get-UiScale "Margin"), (Get-UiScale "Gap"))
    $setupBar.BackColor = [System.Drawing.Color]::FromArgb(244, 247, 252)
    [void](Set-UiProp $setupBar 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $setupPrimary = New-UiButton -Text "إعداد كامل بضغطة واحدة" -X (Get-UiScale "Margin") -Y (Get-UiScale "Gap") -BackColor "#cfe4ff" -OnClick { Invoke-FullSetupUi }
    $setupPrimary.Dock = [System.Windows.Forms.DockStyle]::Right
    $setupBar.Controls.Add($setupPrimary)
    $tabSetup.Controls.Add($setupBar)

    $script:SetupStatusText = New-Object System.Windows.Forms.Label
    $script:SetupStatusText.Location = New-Object System.Drawing.Point(12, 12)
    $script:SetupStatusText.Size = New-Object System.Drawing.Size(900, 24)
    [void](Set-UiProp $script:SetupStatusText 'AutoSize' $true)
    $script:SetupStatusText.MaximumSize = New-Object System.Drawing.Size(900, 0)
    $script:SetupStatusText.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $script:SetupStatusText.ForeColor = [System.Drawing.ColorTranslator]::FromHtml("#555555")
    $script:SetupStatusText.Text = "اضغط «إعداد كامل بضغطة واحدة»: يثبّت Python والمكتبات ويتحقق من Django."
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "حالة الإعداد وروابط التنزيل"))
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($script:SetupStatusText)

    $linkPython = New-Object System.Windows.Forms.LinkLabel
    $linkPython.Text = "تنزيل Python"
    $linkPython.Location = New-Object System.Drawing.Point(12, 12)
    $linkPython.Size = New-Object System.Drawing.Size(220, 28)
    $linkPython.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $linkPython.Tag = "natural"
    $linkPython.Add_LinkClicked({ Start-Process $script:DownloadLinks.Python | Out-Null })
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($linkPython)
    $linkPg = New-Object System.Windows.Forms.LinkLabel
    $linkPg.Text = "تنزيل PostgreSQL 19"
    $linkPg.Location = New-Object System.Drawing.Point(12, 12)
    $linkPg.Size = New-Object System.Drawing.Size(220, 28)
    $linkPg.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $linkPg.Tag = "natural"
    $linkPg.Add_LinkClicked({ Start-Process $script:DownloadLinks.PostgreSQL | Out-Null })
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($linkPg)
    $linkNode = New-Object System.Windows.Forms.LinkLabel
    $linkNode.Text = "تنزيل Node.js"
    $linkNode.Location = New-Object System.Drawing.Point(12, 12)
    $linkNode.Size = New-Object System.Drawing.Size(220, 28)
    $linkNode.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $linkNode.Tag = "natural"
    $linkNode.Add_LinkClicked({ Start-Process $script:DownloadLinks.Node | Out-Null })
    Add-StackItem -Key 'setup' -StackHost $stackSetup -Control ($linkNode)

    # ---------------- تبويب 3: المتطلبات والتثبيت التلقائي ----------------
    $tabInstall = New-Object System.Windows.Forms.TabPage
    $tabInstall.Text = "المتطلبات والتثبيت"
    [void](Set-UiProp $tabInstall 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabInstall)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackInstall = New-StackPanel -Key 'install'
    $tabInstall.Controls.Add($stackInstall)
    Reset-Stack 'install'

    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiLabel -Text "بايثون وNode.js يُنزَّلان ويُثبَّتان من هنا بلا أي خطوة يدوية. PostgreSQL لا يُثبَّت تلقائيًا: يُستخدم الموجود، أو يُضبط خادم آخر في الشبكة." -X 20 -Y 12 -W 900 -H 30 -Size 9 -Color "#555555"))

    Add-StackItem -Key 'install' -StackHost $stackInstall -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "التثبيت التلقائي"))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "تثبيت Python تلقائيًا" -X 880 -Y 50 -W 220 -H 40 -BackColor "#d8f0d8" -OnClick {
        Invoke-Ui {
            $result = Install-PythonRuntime -OnLine { param($line) Write-Ui $line }
            Show-UiInfo (Format-InstallResultLine "Python" $result) "تثبيت Python"
            Update-InstallTabText
        }
    }))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "تثبيت Node.js تلقائيًا" -X 640 -Y 50 -W 220 -H 40 -BackColor "#d8f0d8" -OnClick {
        Invoke-Ui {
            $result = Install-NodeRuntime -OnLine { param($line) Write-Ui $line }
            Show-UiInfo (Format-InstallResultLine "Node.js" $result) "تثبيت Node.js"
            Update-InstallTabText
        }
    }))
    # نفس الزر الواحد: Python + المكتبات + الواجهة + تحقق نهائي، من أي تبويب.
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "إعداد كامل بضغطة واحدة" -X 400 -Y 50 -W 220 -H 40 -BackColor "#cfe4ff" -OnClick { Invoke-FullSetupUi }))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "بناء حزمة عميل (بدون سورس)" -X 160 -Y 98 -W 220 -H 34 -BackColor "#cfe4ff" -OnClick { Invoke-BuildPackageUi }))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "فحص المتطلبات" -X 880 -Y 98 -W 220 -H 34 -OnClick { Invoke-Ui { Update-InstallTabText; Write-Ui "حُدّث فحص المتطلبات." } }))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "فحص/إصلاح Python" -X 640 -Y 98 -W 220 -H 34 -OnClick {
        Invoke-Ui {
            $result = Install-PythonRuntime -OnLine { param($line) Write-Ui $line }
            Show-UiInfo (Format-InstallResultLine "Python" $result) "فحص Python"
            Update-InstallTabText
        }
    }))

    Add-StackItem -Key 'install' -StackHost $stackInstall -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "PostgreSQL على هذا الجهاز"))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiLabel -Text "PostgreSQL (اكتشاف فقط — بلا تثبيت)" -X 20 -Y 142 -W 560 -H 24 -Bold))
    $script:PgStatusText = New-Object System.Windows.Forms.TextBox
    $script:PgStatusText.Location = New-Object System.Drawing.Point(20, 168)
    $script:PgStatusText.Size = New-Object System.Drawing.Size(900, 54)
    $script:PgStatusText.Multiline = $true
    $script:PgStatusText.ReadOnly = $true
    $script:PgStatusText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:PgStatusText.WordWrap = $true
    $script:PgStatusText.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ($script:PgStatusText)

    Add-StackItem -Key 'install' -StackHost $stackInstall -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "قاعدة البيانات على خادم آخر في الشبكة"))
    $script:pgHostBox = New-UiTextBox -X 0 -Y 0 -Text ""
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-FormRow -Label "الخادم (اسم أو IP):" -InputBox $script:pgHostBox))
    $script:pgPortBox = New-UiTextBox -X 0 -Y 0 -Text "5432"
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-FormRow -Label "المنفذ:" -InputBox $script:pgPortBox))
    $script:pgUserBox = New-UiTextBox -X 0 -Y 0 -Text "erp"
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-FormRow -Label "المستخدم:" -InputBox $script:pgUserBox))
    $script:pgDbBox = New-UiTextBox -X 0 -Y 0 -Text "erp_v3"
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-FormRow -Label "القاعدة:" -InputBox $script:pgDbBox))
    $script:pgPassBox = New-UiTextBox -X 0 -Y 0 -Password
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-FormRow -Label "كلمة السر:" -InputBox $script:pgPassBox))

    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "اختبار الاتصال" -X 880 -Y 330 -W 220 -H 38 -OnClick {
        Invoke-Ui {
            $port = 0
            if (-not [int]::TryParse($script:pgPortBox.Text.Trim(), [ref]$port)) { throw "منفذ غير صالح." }
            $check = Test-ErpDatabaseConnection -HostName $script:pgHostBox.Text.Trim() -Port $port -User $script:pgUserBox.Text.Trim() -Password $script:pgPassBox.Text -Database $script:pgDbBox.Text.Trim()
            if ($check.Ok) {
                Show-UiInfo ("الاتصال ناجح.`nالخادم: " + $script:pgHostBox.Text.Trim() + ":" + $port + "`nقاعدة: " + $check.Database + "`nالمستخدم: " + $check.Role + "`nPostgreSQL " + $check.ServerVersion) "اختبار الاتصال"
            } else {
                Show-UiError ("تعذّر الاتصال.`n" + $check.Detail) "اختبار الاتصال"
            }
        }
    }))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "حفظ واستخدام هذا الخادم" -X 620 -Y 330 -W 250 -H 38 -BackColor "#cfe4ff" -OnClick {
        Invoke-Ui {
            $port = 0
            if (-not [int]::TryParse($script:pgPortBox.Text.Trim(), [ref]$port)) { throw "منفذ غير صالح." }
            $check = Test-ErpDatabaseConnection -HostName $script:pgHostBox.Text.Trim() -Port $port -User $script:pgUserBox.Text.Trim() -Password $script:pgPassBox.Text -Database $script:pgDbBox.Text.Trim()
            if (-not $check.Ok) {
                Show-UiError ("لم يُحفظ شيء: الاتصال فشل أولًا.`n" + $check.Detail) "حفظ خادم قاعدة البيانات"
                return
            }
            $saved = Set-ErpDatabaseTarget -HostName $script:pgHostBox.Text.Trim() -Port $port -User $script:pgUserBox.Text.Trim() -Password $script:pgPassBox.Text -Database $script:pgDbBox.Text.Trim()
            $script:pgPassBox.Text = ""
            Show-UiInfo $saved.Message "خادم قاعدة البيانات"
            Update-UiStatus
            Update-InstallTabText
        }
    }))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ((New-UiButton -Text "استخدام PostgreSQL المحلي" -X 380 -Y 330 -W 230 -H 38 -OnClick {
        Invoke-Ui {
            $local = Get-PostgresLocalStatus
            $values = Read-EnvFile -Path (Get-EnvFilePath)
            if (-not $values.Contains("DATABASE_URL")) { throw "لا يوجد DATABASE_URL في .env بعد — نفّذ «الإعداد الأول» أولًا." }
            $parts = Get-DatabaseUrlParts -Url $values["DATABASE_URL"]
            $saved = Set-ErpDatabaseTarget -HostName "127.0.0.1" -Port $local.Port -User $parts.User -Password $parts.Password -Database $parts.Database
            Show-UiInfo $saved.Message "قاعدة البيانات المحلية"
            Update-UiStatus
            Update-InstallTabText
        }
    }))

    $script:InstallGrid = New-PrereqGrid -X 20 -Y 376 -W 900 -H 110
    Add-StackItem -Key 'install' -StackHost $stackInstall -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "فحص المتطلبات"))
    Add-StackItem -Key 'install' -StackHost $stackInstall -Control ($script:InstallGrid)

    # ---------------- تبويب 4: قاعدة البيانات ----------------
    $tabDb = New-Object System.Windows.Forms.TabPage
    $tabDb.Text = "قاعدة البيانات"
    [void](Set-UiProp $tabDb 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabDb)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackDb = New-StackPanel -Key 'db'
    $tabDb.Controls.Add($stackDb)
    $script:DbStack = $stackDb
    Reset-Stack 'db'

    # القاعدة الشغالة الآن: أول ما يقع عليه النظر في التبويب — لأن الشاشات
    # الفاضية معناها غالبًا قاعدة غلط، مش بيانات ضاعت.
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-GroupHeader -Text "القاعدة الشغالة الآن"))
    $script:ActiveDbNameLabel = New-UiLabel -Text "القاعدة الشغالة: جارٍ القراءة من .env ..." -X 20 -Y 0 -W 900 -H 26 -Size 9 -Bold -Color "#1f3a5f" -Grow
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ($script:ActiveDbNameLabel)
    $script:ActiveDbCountsLabel = New-UiLabel -Text "عدد الشركات والمستخدمين: جارٍ العدّ ..." -X 20 -Y 0 -W 900 -H 26 -Size 9 -Color "#555555" -Grow
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ($script:ActiveDbCountsLabel)
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "تحديث القاعدة الشغالة" -X 660 -Y 0 -W 260 -H 36 -OnClick { Invoke-Ui { Update-ActiveDbPanel -Refresh; Write-Ui "حُدّثت حالة القاعدة الشغالة." } }))

    Add-StackItem -Key 'db' -StackHost $stackDb -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "قواعد البيانات"))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiLabel -Text "قواعد البيانات على هذا الجهاز (يتطلب كلمة سر postgres):" -X 20 -Y 12 -W 700 -H 24))
    $script:DbGrid = New-UiGrid -X 20 -Y 40 -W 900 -H 240 -Columns @("القاعدة", "المالك", "الحجم", "ملاحظات")
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ($script:DbGrid)

    Add-StackItem -Key 'db' -StackHost $stackDb -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "إجراءات قاعدة البيانات"))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "تحديث القائمة" -X 880 -Y 292 -W 200 -H 36 -OnClick { Update-DbGrid }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "إنشاء قاعدة جديدة" -X 660 -Y 292 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            if (-not (Get-PgAdminFromUi)) { return }
            $name = Show-InputDialog -Title "قاعدة جديدة" -Prompt "اسم القاعدة الجديدة:" -Default "erp_new"
            if ([string]::IsNullOrWhiteSpace($name)) { return }
            $owner = $script:PgAppRole
            if ([string]::IsNullOrWhiteSpace($owner)) { $owner = Show-InputDialog -Title "مالك القاعدة" -Prompt "اسم مستخدم قاعدة البيانات (المالك):" -Default "erp" }
            if ([string]::IsNullOrWhiteSpace($owner)) { return }
            $null = New-PgDatabase -Name $name.Trim() -Owner $owner.Trim()
            Update-DbGrid
            Show-UiInfo ("أُنشئت قاعدة فارغة: " + $name)
        }
    }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "إعادة تسمية" -X 880 -Y 336 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $selected = Get-SelectedRowValue -Grid $script:DbGrid -Column "القاعدة"
            if (-not $selected) { throw "اختر قاعدة من القائمة أولًا." }
            if (-not (Get-PgAdminFromUi)) { return }
            $active = Get-ActiveDatabaseName
            if ($selected -eq $active) { throw "لا يمكن إعادة تسمية قاعدة البرنامج الحالية وهي متصلة — أوقف البرنامج أولًا، أو استخدم قاعدة أخرى." }
            $newName = Show-InputDialog -Title "إعادة تسمية" -Prompt ("الاسم الجديد للقاعدة " + $selected + ":") -Default ($selected + "_2")
            if ([string]::IsNullOrWhiteSpace($newName)) { return }
            if (-not (Confirm-Ui ("سيتم أخذ نسخة احتياطية مشفرة أولًا، ثم إعادة تسمية " + $selected + " إلى " + $newName + ". متابعة؟") "إعادة تسمية")) { return }
            $backup = New-ErpBackup -Database $selected -OnLine { param($line) Write-Ui $line }
            Write-Ui ("نسخة أمان: " + $backup)
            $null = Rename-PgDatabase -OldName $selected -NewName $newName.Trim()
            Update-DbGrid
            Show-UiInfo ("تمت إعادة التسمية إلى: " + $newName)
        }
    }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "حذف قاعدة (بنسخة أولًا)" -X 660 -Y 336 -W 200 -H 36 -BackColor "#f6dcdc" -OnClick {
        Invoke-Ui {
            $selected = Get-SelectedRowValue -Grid $script:DbGrid -Column "القاعدة"
            if (-not $selected) { throw "اختر قاعدة من القائمة أولًا." }
            $active = Get-ActiveDatabaseName
            if ($selected -eq $active) { throw "لا يمكن حذف قاعدة البرنامج الحالية." }
            if (-not (Get-PgAdminFromUi)) { return }
            $backup = New-ErpBackup -Database $selected -OnLine { param($line) Write-Ui $line }
            Write-Ui ("نسخة أمان مشفرة: " + $backup)
            $typed = Show-InputDialog -Title "تأكيد الحذف" -Prompt ("اكتب اسم القاعدة بالحرف للحذف: " + $selected) -Note ("نسخة الأمان محفوظة في: " + $backup)
            if ($typed -cne $selected) { Write-Ui "أُلغي الحذف (الاسم غير مطابق)."; return }
            Remove-PgDatabase -Name $selected
            Update-DbGrid
            Show-UiInfo ("حُذفت القاعدة: " + $selected + "`nالنسخة الاحتياطية محفوظة: " + $backup)
        }
    }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "استخدام هذه القاعدة للبرنامج" -X 880 -Y 380 -W 200 -H 36 -OnClick {
        $selected = Get-SelectedRowValue -Grid $script:DbGrid -Column "القاعدة"
        if (-not $selected) { Show-UiError "اختر قاعدة من القائمة أولًا."; return }
        Set-ActiveDatabase -Database $selected
    }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "ترقية المخطط (migrate)" -X 660 -Y 380 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $active = Get-ActiveDatabaseName
            if (-not $active) { throw "لا توجد قاعدة مضبوطة." }
            if (-not (Get-PgAdminFromUi)) { return }
            $backup = New-ErpBackup -Database $active -OnLine { param($line) Write-Ui $line }
            Write-Ui ("نسخة أمان قبل الترقية: " + $backup)
            $result = Invoke-ErpManage -Arguments @("migrate", "--noinput") -OnLine { param($line) Write-Ui $line }
            if ($result.ExitCode -ne 0) { throw "فشلت الترقية — البيانات كما هي، والنسخة محفوظة." }
            Write-Ui "تمت ترقية المخطط."
            # بعد الترحيل تظهر جداول البرنامج: نعيد قراءة الأعداد بدل انتظار دقيقة
            Reset-ActiveDatabaseCache
            Update-ActiveDbPanel -Refresh
        }
    }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "استعادة نسخة إلى قاعدة جديدة" -X 660 -Y 424 -W 200 -H 36 -OnClick { Invoke-RestoreBackup }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "تغيير كلمة سر مستخدم قاعدة البيانات" -X 880 -Y 424 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $role = $script:PgAppRole
            if (-not $role) { $role = Show-InputDialog -Title "دور قاعدة البيانات" -Prompt "اسم المستخدم:" -Default "erp" }
            if ([string]::IsNullOrWhiteSpace($role)) { return }
            $newPassword = New-StrongPassword -Length 28
            if (-not (Get-PgAdminFromUi)) { return }
            Set-PgRolePassword -Name $role -Password $newPassword
            $envPath = Get-EnvFilePath
            $values = Read-EnvFile -Path $envPath
            $parts = Get-DatabaseUrlParts -Url $values["DATABASE_URL"]
            $url = New-DatabaseUrl -User $parts.User -Password $newPassword -HostName $parts.Host -Port $parts.Port -Database $parts.Database
            Set-EnvValues -Path $envPath -Values ([ordered]@{ POSTGRES_PASSWORD = $newPassword; DATABASE_URL = $url })
            Show-UiInfo ("تغيّرت كلمة السر وحُدّث ملف الإعداد.`nكلمة السر الجديدة: " + $newPassword + "`nاحفظها في مكان آمن — لن تُعرض مرة أخرى.") "كلمة سر جديدة"
        }
    }))

    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "إعادة تعيين كلمة سر postgres (نسيتها)" -X 660 -Y 468 -W 420 -H 36 -BackColor "#fdf0d5" -OnClick { Invoke-PgPasswordResetUi }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "البيانات التجريبية"))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "املا البرنامج ببيانات تجريبية" -X 20 -Y 292 -W 320 -H 36 -OnClick { Invoke-SeedDemoUi }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiLabel -Text "بيانات العرض تشتغل على قاعدة فاضية فقط. لو فيه شركة أو قيود، ترفض ولا تلمس شيء." -X 20 -Y 336 -W 420 -H 44 -Size 9 -Color "#555555"))
    Add-StackItem -Key 'db' -StackHost $stackDb -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "تحديث الدليل الافتراضي"))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiButton -Text "تحديث الدليل الافتراضي للشركات" -X 20 -Y 380 -W 340 -H 36 -OnClick { Invoke-UpdateDefaultChartUi }))
    Add-StackItem -Key 'db' -StackHost $stackDb -Control ((New-UiLabel -Text "الحسابات اللي اتضافت للقالب بعد إنشاء الشركة مش بتوصل للشركات القديمة، وفئات الأصول بتفضل بلا ربط فيرفض قيد الإهلاك. الزر بيعرض الناقص الأول (معاينة)، وبعد موافقتك يضيفه — بلا حذف وبلا تغيير لأي ربط يدوي." -X 20 -Y 424 -W 620 -H 60 -Size 9 -Color "#555555"))

    # ---------------- تبويب 4: الأدوار ----------------
    $tabRoles = New-Object System.Windows.Forms.TabPage
    $tabRoles.Text = "الأدوار والصلاحيات"
    [void](Set-UiProp $tabRoles 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabRoles)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackRoles = New-StackPanel -Key 'roles'
    $tabRoles.Controls.Add($stackRoles)
    Reset-Stack 'roles'
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-GroupHeader -Text "الأدوار"))
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-UiLabel -Text "أدوار PostgreSQL (مستخدمون على مستوى قاعدة البيانات، غير مستخدمي البرنامج):" -X 20 -Y 12 -W 800 -H 24))
    $script:RoleGrid = New-UiGrid -X 20 -Y 40 -W 900 -H 240 -Columns @("الدور", "دخول", "خصائص", "اتصالات")
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ($script:RoleGrid)
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "إجراءات الأدوار"))
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-UiButton -Text "تحديث القائمة" -X 880 -Y 292 -W 200 -H 36 -OnClick { Update-RoleGrid }))
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-UiButton -Text "إنشاء دور جديد" -X 660 -Y 292 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            if (-not (Get-PgAdminFromUi)) { return }
            $name = Show-InputDialog -Title "دور جديد" -Prompt "اسم الدور:" -Default "erp_user"
            if ([string]::IsNullOrWhiteSpace($name)) { return }
            $password = Show-InputDialog -Title "كلمة سر الدور" -Prompt "كلمة السر (12 حرفًا على الأقل):" -Password
            if ([string]::IsNullOrWhiteSpace($password)) { return }
            $null = New-PgRole -Name $name.Trim() -Password $password -CanCreateDatabase
            Update-RoleGrid
            Show-UiInfo ("أُنشئ الدور: " + $name)
        }
    }))
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-UiButton -Text "تعطيل / تشغيل الدخول" -X 660 -Y 336 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $selected = Get-SelectedRowValue -Grid $script:RoleGrid -Column "الدور"
            if (-not $selected) { throw "اختر دورًا من القائمة أولًا." }
            if (-not (Get-PgAdminFromUi)) { return }
            $current = Get-SelectedRowValue -Grid $script:RoleGrid -Column "دخول"
            $enable = ($current -ne "نعم")
            Set-PgRoleLogin -Name $selected -Enabled $enable
            Update-RoleGrid
            Write-Ui ("دور " + $selected + ": الدخول = " + $enable)
        }
    }))
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-UiButton -Text "تغيير كلمة سر الدور" -X 880 -Y 336 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $selected = Get-SelectedRowValue -Grid $script:RoleGrid -Column "الدور"
            if (-not $selected) { throw "اختر دورًا من القائمة أولًا." }
            $password = Show-InputDialog -Title "كلمة سر جديدة" -Prompt ("كلمة السر الجديدة للدور " + $selected + ":") -Password
            if ([string]::IsNullOrWhiteSpace($password)) { return }
            if (-not (Get-PgAdminFromUi)) { return }
            Set-PgRolePassword -Name $selected -Password $password
            Show-UiInfo ("تغيّرت كلمة سر الدور: " + $selected)
        }
    }))
    Add-StackItem -Key 'roles' -StackHost $stackRoles -Control ((New-UiButton -Text "حذف دور" -X 660 -Y 380 -W 200 -H 36 -BackColor "#f6dcdc" -OnClick {
        Invoke-Ui {
            $selected = Get-SelectedRowValue -Grid $script:RoleGrid -Column "الدور"
            if (-not $selected) { throw "اختر دورًا من القائمة أولًا." }
            if (-not (Confirm-Ui ("حذف الدور " + $selected + "؟ لن يُحذف إن كان يملك قواعد بيانات أو عليه اتصالات.") "حذف دور")) { return }
            if (-not (Get-PgAdminFromUi)) { return }
            Remove-PgRole -Name $selected -KeepRole $script:PgAppRole
            Update-RoleGrid
            Show-UiInfo ("حُذف الدور: " + $selected)
        }
    }))

    # ---------------- تبويب 5: النسخ الاحتياطي ----------------
    $tabBackup = New-Object System.Windows.Forms.TabPage
    $tabBackup.Text = "النسخ الاحتياطي"
    [void](Set-UiProp $tabBackup 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabBackup)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackBackup = New-StackPanel -Key 'backup'
    $tabBackup.Controls.Add($stackBackup)
    Reset-Stack 'backup'
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-GroupHeader -Text "المجلدات"))
    $script:backupDirBox = New-UiTextBox -X 0 -Y 0 -Text (Get-BackupDirectory)
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-FormRow -Label "مجلد النسخ:" -InputBox $script:backupDirBox))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "استعراض" -X 440 -Y 10 -W 110 -H 30 -OnClick {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = "اختر مجلد حفظ النسخ الاحتياطية (درايف مختلف عن درايف البرنامج)"
        if ($dialog.ShowDialog($script:Form) -eq [System.Windows.Forms.DialogResult]::OK) { $script:backupDirBox.Text = $dialog.SelectedPath }
    }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "حفظ مجلد النسخ" -X 310 -Y 10 -W 120 -H 30 -OnClick { Save-BackupDirFromUi -Box $script:backupDirBox }))

    $script:keyDirBox = New-UiTextBox -X 0 -Y 0 -Text (Get-KeyDirectory)
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-FormRow -Label "مجلد المفاتيح:" -InputBox $script:keyDirBox))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "استعراض" -X 440 -Y 48 -W 110 -H 30 -OnClick {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = "اختر مجلد مفاتيح النسخ (منفصل عن مجلد النسخ)"
        if ($dialog.ShowDialog($script:Form) -eq [System.Windows.Forms.DialogResult]::OK) { $script:keyDirBox.Text = $dialog.SelectedPath }
    }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "حفظ مجلد المفاتيح" -X 310 -Y 48 -W 120 -H 30 -OnClick { Save-KeyDirFromUi -Box $script:keyDirBox }))

    $script:BackupGrid = New-UiGrid -X 20 -Y 90 -W 900 -H 190 -Columns @("الملف", "التاريخ", "الحجم", "المسار")
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "النسخ الموجودة"))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ($script:BackupGrid)
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "إجراءات النسخ الاحتياطي"))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "نسخة الآن" -X 880 -Y 292 -W 200 -H 40 -BackColor "#d8f0d8" -OnClick { Invoke-BackupNow }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "استعادة نسخة" -X 660 -Y 292 -W 200 -H 40 -OnClick { Invoke-RestoreBackup }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "حفظ المفتاح في ملاحظة" -X 440 -Y 292 -W 200 -H 40 -OnClick {
        Invoke-Ui {
            $saved = Save-BackupKeyNoteFromEnv
            Write-Ui ("ملاحظة مفتاح النسخ: " + $saved)
            Show-BackupKeyNoteUi -Key (Get-BackupKeyForNote)
        }
    }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "فحص مفتاح التشفير" -X 880 -Y 340 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $result = Test-BackupEncryptionKey
            if ($result.Ok) { Show-UiInfo $result.Detail "مفتاح التشفير" } else { throw $result.Detail }
        }
    }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "فتح مجلد النسخ" -X 660 -Y 340 -W 200 -H 36 -OnClick {
        Invoke-Ui { Start-Process (Get-BackupDirectory) | Out-Null }
    }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "فتح مجلد المفاتيح" -X 440 -Y 340 -W 200 -H 36 -OnClick {
        Invoke-Ui { Start-Process (Get-KeyDirectory) | Out-Null }
    }))
    Add-StackItem -Key 'backup' -StackHost $stackBackup -Control ((New-UiButton -Text "تحديث القائمة" -X 220 -Y 340 -W 200 -H 36 -OnClick { Invoke-Ui { Update-BackupGrid; Write-Ui "حُدّثت قائمة النسخ." } }))

    # ---------------- تبويب 6: التشخيص ----------------
    $tabDoctor = New-Object System.Windows.Forms.TabPage
    $tabDoctor.Text = "التشخيص"
    [void](Set-UiProp $tabDoctor 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabDoctor)
    # تخطيط جدولي: صف أزرار بارتفاع تلقائي، وصف الجدول يملأ الباقي (Dock=Fill).
    # لا إحداثيات يدوية هنا، فمستحيل أن يخرج الجدول أو نصه عن حدود التبويب.
    $doctorDocked = $false
    try {
        $doctorLayout = New-Object System.Windows.Forms.TableLayoutPanel
        $doctorLayout.Dock = [System.Windows.Forms.DockStyle]::Fill
        $doctorLayout.ColumnCount = 1
        $doctorLayout.RowCount = 3
        $doctorLayout.Padding = New-Object System.Windows.Forms.Padding(12, 10, 12, 10)
        [void](Set-UiProp $doctorLayout 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
        [void]$doctorLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::AutoSize)))
        [void]$doctorLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::AutoSize)))
        [void]$doctorLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::Percent, 100)))

        # عنوان القسم: أكبر وأغمق، في صفّه، فالتسلسل البصري واضح من أول نظرة.
        $doctorHeading = New-UiLabel -Text "الفحص الشامل" -X 0 -Y 0 -W 900 -H 30 -Size (Get-UiScale "GroupTitleSize") -Bold -Grow
        $doctorHeading.Dock = [System.Windows.Forms.DockStyle]::Fill
        $doctorHeading.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, 6)
        $doctorLayout.Controls.Add($doctorHeading, 0, 0)

        $doctorButtons = New-Object System.Windows.Forms.TableLayoutPanel
        $doctorButtons.Dock = [System.Windows.Forms.DockStyle]::Fill
        [void](Set-UiProp $doctorButtons 'AutoSize' $true)
        $doctorButtons.ColumnCount = 1
        $doctorButtons.RowCount = 2
        [void](Set-UiProp $doctorButtons 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
        $doctorButtons.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, 6)
        $doctorRunButton = New-UiButton -Text "فحص شامل" -X 0 -Y 0 -OnClick { Invoke-Doctor }
        $doctorRunButton.Anchor = [System.Windows.Forms.AnchorStyles]::Right
        $doctorRunButton.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, (Get-UiScale "Gap"))
        $doctorButtons.Controls.Add($doctorRunButton, 0, 0)
        $doctorLogsButton = New-UiButton -Text "فتح مجلد السجلات" -X 0 -Y 0 -OnClick { Invoke-Ui { Start-Process (Join-Path (Get-ToolkitStateRoot) "logs") | Out-Null } }
        $doctorLogsButton.Anchor = [System.Windows.Forms.AnchorStyles]::Right
        $doctorButtons.Controls.Add($doctorLogsButton, 0, 1)
        $doctorLayout.Controls.Add($doctorButtons, 0, 1)

        $script:DoctorGrid = New-UiGrid -X 0 -Y 0 -W 900 -H 300 -Columns @("الفحص", "الحالة", "التفصيل", "ما يجب فعله")
        $script:DoctorGrid.Dock = [System.Windows.Forms.DockStyle]::Fill
        $script:DoctorGrid.Margin = New-Object System.Windows.Forms.Padding(0)
        try {
            if ($script:DoctorGrid.Columns.Count -ge 4) {
                $script:DoctorGrid.Columns[0].FillWeight = 16
                $script:DoctorGrid.Columns[1].FillWeight = 9
                $script:DoctorGrid.Columns[2].FillWeight = 46
                $script:DoctorGrid.Columns[3].FillWeight = 29
            }
        } catch { }
        $doctorLayout.Controls.Add($script:DoctorGrid, 0, 2)
        $tabDoctor.Controls.Add($doctorLayout)
        $doctorDocked = $true
    } catch {
        Write-ToolkitLog ("تعذّر تخطيط تبويب التشخيص الجديد — الرجوع للتخطيط القديم: " + $_.Exception.Message) "WARN"
    }
    if (-not $doctorDocked) {
        $script:DoctorGrid = New-UiGrid -X 20 -Y 56 -W 900 -H 400 -Columns @("الفحص", "الحالة", "التفصيل", "ما يجب فعله")
        $tabDoctor.Controls.Add($script:DoctorGrid)
        $tabDoctor.Controls.Add((New-UiButton -Text "فحص شامل" -X 880 -Y 12 -W 200 -H 36 -OnClick { Invoke-Doctor }))
        $tabDoctor.Controls.Add((New-UiButton -Text "فتح مجلد السجلات" -X 660 -Y 12 -W 200 -H 36 -OnClick { Invoke-Ui { Start-Process (Join-Path (Get-ToolkitStateRoot) "logs") | Out-Null } }))
    }

    # ---------------- تبويب 7: الترخيص ----------------
    $tabLicense = New-Object System.Windows.Forms.TabPage
    $tabLicense.Text = "الترخيص"
    [void](Set-UiProp $tabLicense 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabLicense)
    # عمود واحد: كل عنصر تحت الذي قبله، والعرض من الحاوية — مستحيل أن يتراكب عنصران.
    $stackLicense = New-StackPanel -Key 'license'
    $tabLicense.Controls.Add($stackLicense)
    Reset-Stack 'license'
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiLabel -Text "نفس محرك الترخيص المستخدم في نسخة الأرقام (RSA-2048). الترخيص ملف، والمفتاح الخاص يفضل على جهازك." -X 20 -Y 12 -W 900 -H 26 -Size 9 -Color "#555555"))
    $script:LicenseStatusText = New-Object System.Windows.Forms.TextBox
    $script:LicenseStatusText.Location = New-Object System.Drawing.Point(20, 48)
    $script:LicenseStatusText.Size = New-Object System.Drawing.Size(900, 90)
    $script:LicenseStatusText.Multiline = $true
    $script:LicenseStatusText.ReadOnly = $true
    $script:LicenseStatusText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:LicenseStatusText.WordWrap = $true
    $script:LicenseStatusText.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "حالة الترخيص"))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ($script:LicenseStatusText)
    Add-StackItem -Key 'license' -StackHost $stackLicense -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "إجراءات الترخيص"))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiButton -Text "اصنع مفتاح المرخّص" -X 860 -Y 160 -W 220 -H 44 -BackColor "#d8f0d8" -OnClick { Invoke-LicenseActionUi -Action Keygen -Title "مفتاح المرخّص" }))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiButton -Text "أصدر ترخيص لعميل" -X 860 -Y 216 -W 220 -H 44 -OnClick { Invoke-LicenseActionUi -Action Issue -Title "إصدار ترخيص" }))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiButton -Text "اقرا بصمة هذا الجهاز" -X 860 -Y 272 -W 220 -H 44 -OnClick { Invoke-LicenseActionUi -Action Fingerprint -Title "بصمة الجهاز" }))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiButton -Text "تحديث الحالة" -X 860 -Y 328 -W 220 -H 34 -OnClick { Invoke-Ui { Update-LicenseStatusText; Write-Ui "حُدّثت حالة الترخيص." } }))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "وضع التشغيل على هذا الجهاز: ترخيص أو بدون"))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiLabel -Text "«بدون ترخيص» يفتح البرنامج على هذا الجهاز بلا مفتاح ولا مدة، وكل الأنشطة، والفروع والمستخدمون بلا حد. «ترخيص» = نفس مسار العميل بالحرف." -X 20 -Y 150 -W 900 -H 44 -Size (Get-UiScale "FontSize")))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiButton -Text "بدون ترخيص (لهذا الجهاز)" -X 620 -Y 190 -W 250 -H 44 -BackColor "#d8f0d8" -OnClick { Invoke-LicenseModeUi -Mode none }))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiButton -Text "ترخيص" -X 620 -Y 246 -W 250 -H 44 -OnClick { Invoke-LicenseModeUi -Mode license }))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "تنبيه"))
    Add-StackItem -Key 'license' -StackHost $stackLicense -Control ((New-UiLabel -Text "المفتاح الخاص ميتطبعش ولا يتشارك. لو ضاع، مفيش ترخيص جديد يتعمل منه." -X 20 -Y 160 -W 800 -H 50 -Size (Get-UiScale "FontSize") -Bold -Color "#a33"))

    # ---------------- تبويب 8: التحديث والرجوع ----------------
    $tabUpgrade = New-Object System.Windows.Forms.TabPage
    $tabUpgrade.Text = "التحديث والرجوع"
    [void](Set-UiProp $tabUpgrade 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
    $tabs.Controls.Add($tabUpgrade)
    $stackUpgrade = New-StackPanel -Key 'upgrade'
    $tabUpgrade.Controls.Add($stackUpgrade)
    Reset-Stack 'upgrade'
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiLabel -Text "زرار واحد: نسخة قاعدة إجبارية ← كود جديد ← فحص ← ترحيلات ← بناء الواجهة ← إعادة تشغيل. التحديث يغيّر الكود فقط: .env والترخيص والمرفقات والنسخ تبقى في مكانها. لو فشل أي خطوة، الرسالة تقول فشلت فين، وزرار الرجوع يرجّع الكود و.env والترخيص وقاعدة البيانات من نسخة ما قبل التحديث. هيتطلب كلمة سر postgres قبل النسخة." -X 20 -Y 12 -W 900 -H 60 -Size 9 -Color "#555555"))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "تحديث البرنامج"))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiButton -Text "تحديث لإصدار جديد من حزمة" -X 800 -Y 60 -W 280 -H 44 -BackColor "#d8f0d8" -OnClick { Invoke-UpdateInstallUi }))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiButton -Text "الرجوع لآخر إصدار محفوظ" -X 800 -Y 110 -W 280 -H 44 -BackColor "#f6dcdc" -OnClick { Invoke-UndoInstallUi }))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiButton -Text "استرجاع تحديث انقطع" -X 500 -Y 110 -W 290 -H 44 -BackColor "#fdf3d8" -OnClick { Invoke-RecoverInterruptedUi }))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "الإصدارات المحفوظة"))
    $script:VersionsText = New-Object System.Windows.Forms.TextBox
    $script:VersionsText.Multiline = $true
    $script:VersionsText.ReadOnly = $true
    $script:VersionsText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:VersionsText.WordWrap = $true
    $script:VersionsText.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $script:VersionsText.Size = New-Object System.Drawing.Size(900, 120)
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ($script:VersionsText)
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiButton -Text "تحديث القائمة" -X 800 -Y 200 -W 220 -H 34 -OnClick { Invoke-Ui { Update-VersionsText; Write-Ui "حُدّثت قائمة الإصدارات." } }))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiButton -Text "آخر تحديث — عرض التقرير" -X 660 -Y 60 -W 280 -H 44 -OnClick { Show-LastUpdateReportUi }))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Gap (Get-UiScale "GroupGap") -Control ((New-GroupHeader -Text "الإعداد"))
    $script:VersionKeepBox = New-UiTextBox -X 0 -Y 0 -Text ([string](Get-ErpVersionKeep))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-FormRow -Label "عدد الإصدارات المحفوظة للرجوع:" -InputBox $script:VersionKeepBox))
    Add-StackItem -Key 'upgrade' -StackHost $stackUpgrade -Control ((New-UiButton -Text "حفظ العدد" -X 800 -Y 250 -W 180 -H 34 -OnClick { Save-VersionKeepUi }))

    # ---------------- السجل السفلي: سطر واحد مقفول، وزر يفتحه ----------------
    $script:LogLast = New-Object System.Windows.Forms.Label
    $script:LogLast.Location = New-Object System.Drawing.Point(0, 0)
    $script:LogLast.Size = New-Object System.Drawing.Size(800, 24)
    [void](Set-UiProp $script:LogLast 'AutoSize' $false)
    $script:LogLast.AutoEllipsis = $true
    $script:LogLast.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $script:LogLast.ForeColor = [System.Drawing.ColorTranslator]::FromHtml("#555555")
    $script:LogLast.Text = "آخر رسالة من السجل تظهر هنا."

    $script:LogGroup = New-Object System.Windows.Forms.GroupBox
    $script:LogGroup.Text = "سجل الأداة (كل ما يحدث يظهر هنا)"
    # داخل حدود الفورم دائمًا: المكان (0,0) والحجم من الحاوية، لا مقاس ثابت يتعدى الشاشة.
    $script:LogGroup.Location = New-Object System.Drawing.Point(0, 0)
    $script:LogGroup.Size = New-Object System.Drawing.Size(800, 120)
    $script:LogGroup.Visible = $true

    $script:LogBox = New-Object System.Windows.Forms.TextBox
    $script:LogBox.Multiline = $true
    $script:LogBox.ReadOnly = $true
    $script:LogBox.WordWrap = $true
    $script:LogBox.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:LogBox.Dock = [System.Windows.Forms.DockStyle]::Fill
    # سجل الأداة من اليسار لليمين: السطور تبدأ بوقت ومسارات لاتينية
    $script:LogBox.RightToLeft = [System.Windows.Forms.RightToLeft]::No
    $script:LogBox.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $script:LogBox.BackColor = [System.Drawing.Color]::White
    $script:LogGroup.Controls.Add($script:LogBox)

    $script:LogToggle = New-UiButton -Text "قفل السجل ▼" -X 0 -Y 0
    $script:LogToggle.Add_Click({
        $script:LogGroup.Visible = -not $script:LogGroup.Visible
        if ($script:LogGroup.Visible) {
            if ($script:LogRowStyle) { $script:LogRowStyle.Height = 140 }
            $script:LogToggle.Text = "قفل السجل ▼"
        } else {
            if ($script:LogRowStyle) { $script:LogRowStyle.Height = 0 }
            $script:LogToggle.Text = "فتح السجل ▲"
        }
    })

    # ---------------- تخطيط الجذر: صفوف لا تتراكب، والسجل صف مستقل ----------------
    # كل عنصر في خلية جدول: العنوان، سطر مجلد البرنامج، التبويبات (تتمدد)، ثم
    # شريط السجل (سطر واحد مقفول) وصندوقه (ارتفاعه صفر وهو مقفول).
    $shellDocked = $false
    try {
        $rootLayout = New-Object System.Windows.Forms.TableLayoutPanel
        $rootLayout.Dock = [System.Windows.Forms.DockStyle]::Fill
        $rootLayout.ColumnCount = 1
        $rootLayout.RowCount = 5
        $rootLayout.Padding = New-Object System.Windows.Forms.Padding(14, 10, 14, 10)
        [void](Set-UiProp $rootLayout 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
        [void]$rootLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::AutoSize)))
        [void]$rootLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::AutoSize)))
        [void]$rootLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::AutoSize)))
        [void]$rootLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::Absolute, 140)))
        [void]$rootLayout.RowStyles.Add((New-Object System.Windows.Forms.RowStyle([System.Windows.Forms.SizeType]::Percent, 100)))

        $title.Dock = [System.Windows.Forms.DockStyle]::Fill
        $title.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, 2)
        $rootLayout.Controls.Add($title, 0, 0)

        $appLabel.Dock = [System.Windows.Forms.DockStyle]::Fill
        $appLabel.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, 8)
        $rootLayout.Controls.Add($appLabel, 0, 1)

        $tabs.Dock = [System.Windows.Forms.DockStyle]::Fill
        $tabs.Margin = New-Object System.Windows.Forms.Padding(0)
        $rootLayout.Controls.Add($tabs, 0, 4)

        $logStrip = New-Object System.Windows.Forms.TableLayoutPanel
        $logStrip.Dock = [System.Windows.Forms.DockStyle]::Fill
        [void](Set-UiProp $logStrip 'AutoSize' $true)
        $logStrip.ColumnCount = 1
        $logStrip.RowCount = 2
        $logStrip.Margin = New-Object System.Windows.Forms.Padding(0, 6, 0, 4)
        [void](Set-UiProp $logStrip 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))
        [void]$logStrip.ColumnStyles.Add((New-Object System.Windows.Forms.ColumnStyle([System.Windows.Forms.SizeType]::Percent, 100)))
        $script:LogLast.Dock = [System.Windows.Forms.DockStyle]::Fill
        $script:LogLast.Margin = New-Object System.Windows.Forms.Padding(0, 0, 6, 0)
        $script:LogToggle.Anchor = [System.Windows.Forms.AnchorStyles]::Right
        $script:LogToggle.Margin = New-Object System.Windows.Forms.Padding(0)
        $logStrip.Controls.Add($script:LogLast, 0, 0)
        $logStrip.Controls.Add($script:LogToggle, 0, 1)
        $rootLayout.Controls.Add($logStrip, 0, 2)

        $script:LogRowStyle = $rootLayout.RowStyles[3]
        $script:LogGroup.Dock = [System.Windows.Forms.DockStyle]::Fill
        $script:LogGroup.Margin = New-Object System.Windows.Forms.Padding(0, 2, 0, 0)
        $script:LogGroup.Visible = $true
        $rootLayout.Controls.Add($script:LogGroup, 0, 3)

        $form.Controls.Add($rootLayout)
        $shellDocked = $true
    } catch {
        Write-ToolkitLog ("تعذّر تخطيط النافذة الجديد — الرجوع للتخطيط القديم: " + $_.Exception.Message) "WARN"
    }
    if (-not $shellDocked) {
        $fallbackWidth = [Math]::Max(320, $form.ClientSize.Width - 28)
        $title.Size = New-Object System.Drawing.Size($fallbackWidth, 34)
        $appLabel.Size = New-Object System.Drawing.Size($fallbackWidth, 22)
        $script:LogLast.Location = New-Object System.Drawing.Point(14, 74)
        $script:LogLast.Size = New-Object System.Drawing.Size($fallbackWidth, 24)
        $script:LogToggle.Location = New-Object System.Drawing.Point(14, 102)
        $script:LogGroup.Location = New-Object System.Drawing.Point(14, 146)
        $script:LogGroup.Size = New-Object System.Drawing.Size($fallbackWidth, 120)
        $tabs.Location = New-Object System.Drawing.Point(14, 274)
        $tabs.Size = New-Object System.Drawing.Size($fallbackWidth, [Math]::Max(180, $form.ClientSize.Height - 288))
        $form.Controls.Add($title)
        $form.Controls.Add($appLabel)
        $form.Controls.Add($tabs)
        $form.Controls.Add($script:LogLast)
        $form.Controls.Add($script:LogGroup)
        $form.Controls.Add($script:LogToggle)
    }

    $form.Add_Shown({
        # كل خطوة معزولة: خطأ في واحدة لا يمنع الباقي، ويُسجَّل بتتبّع كامل يحدد السطر.
        $steps = @(
            @{ Name = "الحالة"; Action = { Update-UiStatus } },
            @{ Name = "القاعدة الشغالة"; Action = { Update-ActiveDbPanel } },
            @{ Name = "المتطلبات"; Action = { Update-PrereqText } },
            @{ Name = "تبويب التثبيت"; Action = { Update-InstallTabText } },
            @{ Name = "جدول النسخ"; Action = { Update-BackupGrid } },
            @{ Name = "حالة الترخيص"; Action = { Update-LicenseStatusText } },
            @{ Name = "سؤال وضع الترخيص"; Action = { Request-LicenseModeIfUnset } }
        )
        try { Write-Ui "أداة المالك جاهزة." } catch { }
        foreach ($step in $steps) {
            try { & $step.Action } catch {
                try { Write-ToolkitLog ("خطأ عند بدء التشغيل — خطوة «" + $step.Name + "»: " + $_.Exception.Message + " | السطر: " + $_.InvocationInfo.ScriptName + ":" + $_.InvocationInfo.ScriptLineNumber + " | التتبّع: " + $_.ScriptStackTrace) "ERROR" } catch { }
            }
        }
    })
    # تشخيص بعد البناء: عدد عناصر كل تبويب وأبعاد حاويته — يُكتب في السجل دائمًا.
    try { Write-StackDiagnostics } catch { Write-ToolkitLog ("تعذّر تسجيل تشخيص التبويبات: " + $_.Exception.Message) "WARN" }
    return $form
}


function New-FallbackWindow {
    <# نافذة بسيطة تفتح دائمًا وتعرض سبب فشل الواجهة الكاملة في السجل #>
    param($ErrorRecord)
    $form = New-Object System.Windows.Forms.Form
    $form.Text = "Admrail ERP v3 — أداة المالك (وضع آمن)"
    $fallbackWidth = 900
    $fallbackHeight = 520
    try {
        $workArea = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
        $fallbackWidth = [Math]::Min(900, [Math]::Max(480, $workArea.Width - 40))
        $fallbackHeight = [Math]::Min(520, [Math]::Max(360, $workArea.Height - 40))
    } catch { }
    $form.Size = New-Object System.Drawing.Size($fallbackWidth, $fallbackHeight)
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $form.RightToLeftLayout = $true
    $box = New-Object System.Windows.Forms.TextBox
    $box.Multiline = $true
    $box.ReadOnly = $true
    $box.WordWrap = $true
    $box.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $box.Dock = [System.Windows.Forms.DockStyle]::Fill
    $box.Font = New-Object System.Drawing.Font("Segoe UI", (Get-UiScale "FontSize"))
    $reason = ""
    $technical = ""
    try {
        $technical = $ErrorRecord.Exception.Message
        $reason = ConvertTo-ArabicError $technical
    } catch { $reason = "حدث خطأ غير متوقع أثناء بناء الواجهة." }
    $stateRoot = ""
    try { $stateRoot = Get-ToolkitStateRoot } catch { }
    $box.Text = "تعذّر بناء الواجهة الكاملة، لكن الأداة فتحت في الوضع الآمن." + [Environment]::NewLine + [Environment]::NewLine + "السبب: " + $reason + [Environment]::NewLine + [Environment]::NewLine + "تفصيل تقني (للإبلاغ): " + $technical + [Environment]::NewLine + [Environment]::NewLine + "السجل الكامل: " + $stateRoot + "\logs"
    $form.Controls.Add($box)
    return $form
}

function Build-ToolkitWindow {
    <# أي فشل في بناء الواجهة يُلتقط هنا: النافذة تفتح دائمًا #>
    try {
        return (Build-ToolkitWindowCore)
    } catch {
        try { Write-ToolkitLog ("فشل بناء الواجهة الكاملة — الوضع الآمن: " + $_.Exception.Message) "ERROR" } catch { }
        return (New-FallbackWindow $_)
    }
}

function Update-PrereqText {
    try {
        Set-PrereqGridRows -Grid $script:PrereqGrid -Report (Get-PrerequisiteReport)
        Write-Ui "حُدّثت حالة المتطلبات."
    } catch {
        Write-Ui ("تعذّر فحص المتطلبات: " + $_.Exception.Message) "WARN"
    }
}

function Update-InstallTabText {
    <# نص تبويب «المتطلبات والتثبيت»: حالة كل متطلب + إرشاد PostgreSQL #>
    $lines = @()
    try {
        foreach ($item in (Get-PrerequisiteReport)) {
            $mark = switch ($item.Status) { "OK" { "[✔]" } "WARN" { "[!]" } default { "[×]" } }
            $lines += ($mark + " " + $item.Name + ": " + $item.Detail)
            if ($item.Hint) { $lines += ("     → " + $item.Hint) }
            if ($item.Link) { $lines += ("     رابط: " + $item.Link) }
        }
    } catch {
        $lines += ("تعذّر فحص المتطلبات: " + $_.Exception.Message)
    }
    if ($script:InstallGrid) { try { Set-PrereqGridRows -Grid $script:InstallGrid -Report (Get-PrerequisiteReport) } catch { } }
    try {
        $postgres = Get-PostgresLocalStatus
        if ($script:PgStatusText) { $script:PgStatusText.Text = (Get-PostgresGuidanceText -Status $postgres) }
    } catch {
        if ($script:PgStatusText) { $script:PgStatusText.Text = ("تعذّر فحص PostgreSQL: " + $_.Exception.Message) }
    }
}

# ----------------------------------------------------------------------------
# أوضاع بلا واجهة (تستدعيها ملفات التشغيل السريع)
# ----------------------------------------------------------------------------

function Invoke-Headless {
    param([string]$Mode)
    $script:HeadlessFailed = $false
    if ($Mode -eq "Start") {
        try {
            $status = Get-ErpStatus
            if (-not $status.EnvFile) { throw "لم يُنفّذ الإعداد الأول بعد. افتح Start-Owner-Toolkit.cmd واذهب إلى تبويب «الإعداد الأول»." }
            if (-not $status.DatabaseOk) { throw ("قاعدة البيانات غير متصلة: " + $status.DatabaseError) }
            if (-not $status.FrontendBuilt) { throw "الواجهة غير مبنية. افتح Start-Owner-Toolkit.cmd واضغط «بناء الواجهة»." }
            Start-ErpBackend
            Start-ErpFrontend
            $url = Open-ErpBrowser
            Write-Host ("ERP-v3 يعمل: " + $url)
        } catch {
            $script:HeadlessFailed = $true
            [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, "تعذّر تشغيل ERP-v3", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
        }
        return
    }
    if ($Mode -eq "Stop") {
        try { Stop-ErpServer } catch { $script:HeadlessFailed = $true; Write-Host $_.Exception.Message }
        return
    }
    if ($Mode -eq "SelfTest") {
        $report = Get-ErpDoctorReport
        foreach ($row in $report) { Write-Host ("[{0}] {1}: {2} {3}" -f (Get-StatusWord $row.Status), $row.Check, $row.Detail, $row.Hint) }
        return
    }
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

# قفل نسخة واحدة: نسختان متوازيتان على نفس التثبيت = قاعدة بيانات متضاربة
$instanceLock = Enter-ToolkitSingleInstance -Name "owner-toolkit"
if (-not $instanceLock) {
    Write-Host "أداة المالك تعمل بالفعل على هذا التثبيت. أقفل النسخة التانية الأول." -ForegroundColor Yellow
    exit 2
}
try {
    if ($StartServer) { Invoke-Headless -Mode "Start"; exit (Get-HeadlessExitCode -Failed $script:HeadlessFailed) }
    if ($StopServer) { Invoke-Headless -Mode "Stop"; exit (Get-HeadlessExitCode -Failed $script:HeadlessFailed) }
    if ($SelfTest) { Invoke-Headless -Mode "SelfTest"; exit (Get-HeadlessExitCode -Failed $script:HeadlessFailed) }
} finally {
    Exit-ToolkitSingleInstance -Lock $instanceLock
}

# قفل كلمة السر: قبل أي نافذة أو تبويب. كلمة سر الأداة تخص المالك وحده،
# ولا تمس برنامج العميل ولا الواجهة ولا أداة العميل.
if (-not (Invoke-OwnerGate -Ui Gui)) {
    Write-ToolkitLog "لم تُدخل كلمة سر أداة المالك — أُغلقت الأداة." "WARN"
    exit 3
}

try {
    $window = Build-ToolkitWindow
    [void]$window.ShowDialog()
} catch {
    Write-ToolkitLog ("توقفت الواجهة: " + $_.Exception.Message) "FATAL"
    [void][System.Windows.Forms.MessageBox]::Show(($_.Exception.Message + "`n`n" + $_.ScriptStackTrace), "توقفت أداة المالك", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error)
    exit 1
}
