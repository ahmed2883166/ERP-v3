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
$ToolkitRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Setup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Doctor.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Package.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Client.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-License.ps1")

$script:Busy = $false
$script:PgAdminPassword = $null
$script:PgAppRole = ""
$script:LogBox = $null
$script:Form = $null
$script:StatusText = $null
$script:UrlText = $null
$script:DbGrid = $null
$script:RoleGrid = $null
$script:BackupGrid = $null
$script:DoctorGrid = $null
$script:PrereqText = $null
$script:InstallStatusText = $null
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
}

function Show-UiError {
    param([string]$Message, [string]$Title = "تعذّر إتمام العملية")
    Write-Ui ($Title + ": " + $Message) "ERROR"
    [void][System.Windows.Forms.MessageBox]::Show($Message, $Title, [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
}

function Show-UiInfo {
    param([string]$Message, [string]$Title = "تم")
    Write-Ui $Message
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

function New-UiLabel {
    param([string]$Text, [int]$X, [int]$Y, [int]$W = 200, [int]$H = 24, [int]$Size = 10, [switch]$Bold, [string]$Color = "")
    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Text
    $label.Location = New-Object System.Drawing.Point($X, $Y)
    $label.Size = New-Object System.Drawing.Size($W, $H)
    $label.Font = New-Object System.Drawing.Font("Segoe UI", $Size, $(if ($Bold) { [System.Drawing.FontStyle]::Bold } else { [System.Drawing.FontStyle]::Regular }))
    if ($Color) { $label.ForeColor = [System.Drawing.ColorTranslator]::FromHtml($Color) }
    return $label
}

function New-UiButton {
    param([string]$Text, [int]$X, [int]$Y, [int]$W = 190, [int]$H = 38, [scriptblock]$OnClick, [string]$BackColor = "")
    $button = New-Object System.Windows.Forms.Button
    $button.Text = $Text
    $button.Location = New-Object System.Drawing.Point($X, $Y)
    $button.Size = New-Object System.Drawing.Size($W, $H)
    $button.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $button.UseVisualStyleBackColor = $true
    if ($BackColor) { $button.BackColor = [System.Drawing.ColorTranslator]::FromHtml($BackColor) }
    if ($OnClick) { $button.Add_Click($OnClick) }
    return $button
}

function New-UiTextBox {
    param([int]$X, [int]$Y, [int]$W = 260, [int]$H = 26, [string]$Text = "", [switch]$Password)
    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point($X, $Y)
    $box.Size = New-Object System.Drawing.Size($W, $H)
    $box.Font = New-Object System.Drawing.Font("Segoe UI", 10)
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
    $grid.AutoSizeColumnsMode = [System.Windows.Forms.DataGridViewAutoSizeColumnsMode]::Fill
    $grid.RowHeadersVisible = $false
    $grid.BackgroundColor = [System.Drawing.Color]::White
    $grid.Font = New-Object System.Drawing.Font("Segoe UI", 9)
    $grid.ColumnHeadersDefaultCellStyle.Font = New-Object System.Drawing.Font("Segoe UI", 9, [System.Drawing.FontStyle]::Bold)
    foreach ($column in $Columns) {
        $item = New-Object System.Windows.Forms.DataGridViewTextBoxColumn
        $item.Name = $column
        $item.HeaderText = $column
        $item.ReadOnly = $true
        [void]$grid.Columns.Add($item)
    }
    return $grid
}

function Show-InputDialog {
    <# نافذة إدخال بسيطة (اسم قاعدة، اسم جديد، كلمة سر ...) #>
    param([string]$Title, [string]$Prompt, [string]$Default = "", [switch]$Password, [string]$Note = "")
    $dialog = New-Object System.Windows.Forms.Form
    $dialog.Text = $Title
    $dialog.Size = New-Object System.Drawing.Size(520, $(if ($Note) { 230 } else { 190 }))
    $dialog.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $dialog.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $dialog.MaximizeBox = $false
    $dialog.MinimizeBox = $false
    $dialog.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $dialog.RightToLeftLayout = $true
    $dialog.Font = New-Object System.Drawing.Font("Segoe UI", 10)

    $dialog.Controls.Add((New-UiLabel -Text $Prompt -X 20 -Y 18 -W 460 -H 26))
    $inputBox = New-UiTextBox -X 20 -Y 50 -W 460 -H 28 -Text $Default -Password:$Password
    $dialog.Controls.Add($inputBox)
    if ($Note) {
        $noteLabel = New-UiLabel -Text $Note -X 20 -Y 84 -W 460 -H 40 -Size 9 -Color "#555555"
        $dialog.Controls.Add($noteLabel)
    }
    $ok = New-UiButton -Text "موافق" -X 300 -Y $(if ($Note) { 140 } else { 100 }) -W 180 -H 34
    $cancel = New-UiButton -Text "إلغاء" -X 110 -Y $(if ($Note) { 140 } else { 100 }) -W 180 -H 34
    $script:__inputResult = $null
    $ok.Add_Click({ $script:__inputResult = $inputBox.Text; $dialog.Close() })
    $cancel.Add_Click({ $script:__inputResult = $null; $dialog.Close() })
    $dialog.Controls.Add($ok)
    $dialog.Controls.Add($cancel)
    $dialog.AcceptButton = $ok
    $dialog.CancelButton = $cancel
    [void]$dialog.ShowDialog($script:Form)
    $dialog.Dispose()
    return $script:__inputResult
}

function Get-PgAdminFromUi {
    <# يطلب كلمة سر مدير PostgreSQL إن لم تكن في الذاكرة ويتحقق منها #>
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
        Show-UiError "كلمة سر مدير PostgreSQL غير صحيحة." "دخول غير ناجح"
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
        if ($status.DatabaseOk) { $parts += ("قاعدة " + $status.DatabaseName + " متصلة") }
        elseif ($status.EnvFile) { $parts += "قاعدة البيانات غير متصلة" }
        else { $parts += "لم يُنفّذ الإعداد الأول" }
        if (-not $status.FrontendBuilt) { $parts += "الواجهة غير مبنية" }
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

function Invoke-Doctor {
    Invoke-Ui {
        Write-Ui "بدء الفحص الشامل ..."
        $report = Get-ErpDoctorReport -OnLine { param($line) Write-Ui $line }
        $script:DoctorGrid.Rows.Clear()
        foreach ($row in $report) {
            $index = $script:DoctorGrid.Rows.Add($row.Check, $row.Status, $row.Detail, $row.Hint)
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

function Update-DbGrid {
    Invoke-Ui {
        if (-not (Get-PgAdminFromUi)) { return }
        $active = Get-ActiveDatabaseName
        $list = Get-PgDatabaseList -ActiveDatabase $active
        $script:DbGrid.Rows.Clear()
        foreach ($db in $list) {
            $flags = @()
            if ($db.Active) { $flags += "قاعدة البرنامج الحالية" }
            if ($db.IsErp) { $flags += "تحتوي جداول البرنامج" }
            $null = $script:DbGrid.Rows.Add($db.Name, $db.Owner, $db.Size, ($flags -join " — "))
        }
        Write-Ui ("عدد قواعد البيانات: " + $list.Count)
    }
}

function Update-RoleGrid {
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
        Show-UiInfo ("تم تحويل البرنامج إلى قاعدة: " + $Database + "`nأعد التشغيل من تبويب «الحالة والتشغيل».")
    }
}

# ----------------------------------------------------------------------------
# بناء النافذة
# ----------------------------------------------------------------------------

function Invoke-SeedDemoUi {
    Invoke-Ui {
        $name = Show-InputDialog -Title "بيانات تجريبية" -Prompt "اسم الشركة:" -Default "شركة النور للتجارة والتوزيع" -Note "تشتغل على قاعدة فاضية فقط. لو فيه شركة أو قيود، ترفض ولا تلمس شيء."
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

function Invoke-BuildPackageUi {
    Invoke-Ui {
        $buildDir = Find-ClientBuildDir -RepoRoot (Get-AppRoot)
        if (-not $buildDir) {
            $buildDir = Show-InputDialog -Title "بناء حزمة عميل" -Prompt "مسار مخرج بناء Nuitka (المجلد الذي فيه erp-backend.exe):"
            if ([string]::IsNullOrWhiteSpace($buildDir)) { return }
        }
        $customer = Show-InputDialog -Title "بناء حزمة عميل" -Prompt "اسم العميل (يظهر في VERSION.txt فقط):" -Default "بدون"
        $defaultOut = Join-Path ([Environment]::GetFolderPath("MyDocuments")) ("ERP-Client-" + (Get-Date -Format "yyyyMMdd-HHmm"))
        $outDir = Show-InputDialog -Title "مكان حفظ الحزمة" -Prompt "مجلد حفظ الحزمة:" -Default $defaultOut -Note "سيُنشأ داخل هذا المجلد مجلد باسم العميل. لا يوضع داخل مجلد البرنامج."
        if ([string]::IsNullOrWhiteSpace($outDir)) { return }
        $dbPassword = New-StrongPassword -Length 24
        Write-Ui ("كلمة سر مستخدم قاعدة البيانات لهذا العميل: " + $dbPassword)
        $result = New-ErpClientPackage -BuildDir $buildDir -OutDir $outDir.Trim() -Customer $customer -DbPassword $dbPassword -Zip -OnLine { param($line) Write-Ui $line }
        $lines = @(
            ("الحزمة: " + $result.Path),
            ("عدد الملفات: " + $result.Files + " - الحجم: " + $result.SizeMb + " ميجابايت"),
            ("كلمة سر قاعدة البيانات لهذا العميل: " + $dbPassword),
            "احفظ كلمة السر دي الآن، مش هتظهر تاني."
        )
        if ($result.Zip) { $lines += ("الملف المضغوط: " + $result.Zip) }
        if ($result.Problems -and $result.Problems.Count -gt 0) { $lines += ("مشاكل: " + ($result.Problems -join " | ")) }
        Show-UiInfo ($lines -join [Environment]::NewLine) "حزمة العميل"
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
    if ($status.PrivateKey) { $lines += "مفتاح المرخّص: موجود على هذا الجهاز" } else { $lines += "مفتاح المرخّص: غير موجود (اصنعه مرة واحدة بالزر الأول)" }
    if ($status.License) { $lines += ("ترخيص البرنامج: " + $status.License) } else { $lines += "ترخيص البرنامج: غير مسطّب على هذا الجهاز" }
    $lines += ""
    $lines += "المفتاح الخاص ميتطبعش ولا يتشارك. خليه على جهازك بس."
    $script:LicenseStatusText.Text = ($lines -join [Environment]::NewLine)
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

function Build-ToolkitWindow {
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $form = New-Object System.Windows.Forms.Form
    $form.Text = "Admrail ERP v3 — أداة المالك"
    $form.Size = New-Object System.Drawing.Size(1180, 820)
    $form.MinimumSize = New-Object System.Drawing.Size(1000, 700)
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $form.RightToLeftLayout = $true
    $form.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $form.BackColor = [System.Drawing.Color]::FromArgb(248, 249, 251)
    $script:Form = $form

    $title = New-UiLabel -Text "أداة المالك — Admrail ERP v3" -X 20 -Y 12 -W 700 -H 34 -Size 15 -Bold
    $form.Controls.Add($title)
    $appLabel = New-UiLabel -Text "" -X 20 -Y 46 -W 1120 -H 22 -Size 9 -Color "#555555"
    try { $appLabel.Text = "مجلد البرنامج: " + (Get-AppRoot) } catch { $appLabel.Text = "مجلد البرنامج: غير محدد" }
    $form.Controls.Add($appLabel)

    $tabs = New-Object System.Windows.Forms.TabControl
    $tabs.Location = New-Object System.Drawing.Point(20, 74)
    $tabs.Size = New-Object System.Drawing.Size(1120, 520)
    $tabs.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $form.Controls.Add($tabs)

    # ---------------- تبويب 1: الحالة والتشغيل ----------------
    $tabRun = New-Object System.Windows.Forms.TabPage
    $tabRun.Text = "الحالة والتشغيل"
    $tabs.Controls.Add($tabRun)

    $script:StatusText = New-UiLabel -Text "الحالة: جارٍ الفحص ..." -X 20 -Y 20 -W 1060 -H 30 -Size 12 -Bold
    $tabRun.Controls.Add($script:StatusText)
    $script:UrlText = New-UiLabel -Text "" -X 20 -Y 54 -W 1060 -H 26 -Size 10 -Color "#0b5ed7"
    $tabRun.Controls.Add($script:UrlText)

    $tabRun.Controls.Add((New-UiButton -Text "تشغيل البرنامج وفتح المتصفح" -X 880 -Y 100 -W 260 -H 46 -BackColor "#d8f0d8" -OnClick { Invoke-StartErp }))
    $tabRun.Controls.Add((New-UiButton -Text "إيقاف البرنامج" -X 660 -Y 100 -W 200 -H 46 -BackColor "#f6dcdc" -OnClick { Invoke-StopErp }))
    $tabRun.Controls.Add((New-UiButton -Text "فتح البرنامج في المتصفح" -X 880 -Y 156 -W 260 -H 40 -OnClick { Invoke-Ui { [void](Open-ErpBrowser) } }))
    $tabRun.Controls.Add((New-UiButton -Text "تحديث الحالة" -X 660 -Y 156 -W 200 -H 40 -OnClick { Invoke-Ui { Update-UiStatus; Write-Ui "حُدّثت الحالة." } }))
    $tabRun.Controls.Add((New-UiButton -Text "تشغيل خدمة PostgreSQL" -X 880 -Y 206 -W 260 -H 40 -OnClick {
        Invoke-Ui {
            $name = Start-PgServiceIfStopped
            Write-Ui ("خدمة PostgreSQL تعمل: " + $name)
        }
    }))
    $tabRun.Controls.Add((New-UiButton -Text "فتح مجلد السجلات" -X 660 -Y 206 -W 200 -H 40 -OnClick {
        Invoke-Ui { Start-Process (Join-Path (Get-ToolkitStateRoot) "logs") | Out-Null }
    }))
    $note = New-UiLabel -Text ("البرنامج يعمل محليًا على هذا الجهاز، ويمكن لأي جهاز على نفس الشبكة فتحه من عنوان الجهاز.`nلا حاجة لإنترنت. إيقاف البرنامج لا يمسح أي بيانات.") -X 20 -Y 270 -W 620 -H 60 -Size 9 -Color "#555555"
    $tabRun.Controls.Add($note)

    $tabRun.Controls.Add((New-UiLabel -Text "منفذ الواجهة:" -X 500 -Y 340 -W 110 -H 24))
    $runFrontPort = New-UiTextBox -X 380 -Y 338 -W 110 -Text ([string](Get-ToolkitConfig).FrontendPort)
    $tabRun.Controls.Add($runFrontPort)
    $tabRun.Controls.Add((New-UiLabel -Text "منفذ الخلفية:" -X 500 -Y 376 -W 110 -H 24))
    $runBackPort = New-UiTextBox -X 380 -Y 374 -W 110 -Text ([string](Get-ToolkitConfig).BackendPort)
    $tabRun.Controls.Add($runBackPort)
    $tabRun.Controls.Add((New-UiButton -Text "حفظ المنافذ" -X 200 -Y 336 -W 160 -H 64 -OnClick {
        Invoke-Ui {
            $front = 0; $back = 0
            if (-not [int]::TryParse($runFrontPort.Text.Trim(), [ref]$front) -or $front -lt 1 -or $front -gt 65535) { throw "منفذ الواجهة غير صالح." }
            if (-not [int]::TryParse($runBackPort.Text.Trim(), [ref]$back) -or $back -lt 1 -or $back -gt 65535) { throw "منفذ الخلفية غير صالح." }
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
    $tabs.Controls.Add($tabSetup)

    $tabSetup.Controls.Add((New-UiLabel -Text "الإعداد الأول ينشئ مستخدم قاعدة البيانات وقاعدتها، ويولّد المفاتيح، ويكتب ملف الإعداد، ويجهّز الجداول — بلا أي أوامر." -X 20 -Y 14 -W 1060 -H 26 -Size 9 -Color "#555555"))
    $tabSetup.Controls.Add((New-UiLabel -Text "اسم قاعدة البيانات:" -X 880 -Y 50 -W 200 -H 24))
    $setupDb = New-UiTextBox -X 640 -Y 48 -W 220 -Text "erp_v3"
    $tabSetup.Controls.Add($setupDb)
    $tabSetup.Controls.Add((New-UiLabel -Text "مستخدم قاعدة البيانات:" -X 880 -Y 84 -W 200 -H 24))
    $setupRole = New-UiTextBox -X 640 -Y 82 -W 220 -Text "erp"
    $tabSetup.Controls.Add($setupRole)
    $tabSetup.Controls.Add((New-UiLabel -Text "كلمة سر مدير PostgreSQL (postgres):" -X 880 -Y 118 -W 260 -H 24))
    $setupAdmin = New-UiTextBox -X 640 -Y 116 -W 220 -Password
    $tabSetup.Controls.Add($setupAdmin)

    $chkSuper = New-Object System.Windows.Forms.CheckBox
    $chkSuper.Text = "إنشاء حساب مدير للنظام (للدخول إلى /admin/ ولإدارة المستخدمين)"
    $chkSuper.Location = New-Object System.Drawing.Point(640, 152)
    $chkSuper.Size = New-Object System.Drawing.Size(440, 26)
    $chkSuper.Checked = $true
    $tabSetup.Controls.Add($chkSuper)
    $tabSetup.Controls.Add((New-UiLabel -Text "اسم حساب المدير:" -X 880 -Y 186 -W 200 -H 24))
    $setupUserName = New-UiTextBox -X 640 -Y 184 -W 220 -Text "owner"
    $tabSetup.Controls.Add($setupUserName)
    $tabSetup.Controls.Add((New-UiLabel -Text "كلمة سر حساب المدير:" -X 880 -Y 220 -W 200 -H 24))
    $setupUserPass = New-UiTextBox -X 640 -Y 218 -W 220 -Password
    $tabSetup.Controls.Add($setupUserPass)
    $tabSetup.Controls.Add((New-UiLabel -Text "بريد حساب المدير:" -X 880 -Y 254 -W 200 -H 24))
    $setupUserMail = New-UiTextBox -X 640 -Y 252 -W 220 -Text "owner@localhost"
    $tabSetup.Controls.Add($setupUserMail)

    $chkBuild = New-Object System.Windows.Forms.CheckBox
    $chkBuild.Text = "بناء الواجهة بعد الإعداد (يحتاج Node.js)"
    $chkBuild.Location = New-Object System.Drawing.Point(640, 286)
    $chkBuild.Size = New-Object System.Drawing.Size(440, 26)
    $chkBuild.Checked = $true
    $tabSetup.Controls.Add($chkBuild)

    $tabSetup.Controls.Add((New-UiButton -Text "ابدأ الإعداد الأول" -X 640 -Y 322 -W 440 -H 48 -BackColor "#d8f0d8" -OnClick {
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
            $company = Show-InputDialog -Title "اسم الشركة" -Prompt "اسم الشركة (لملف مفتاح النسخ):" -Default $setupDb.Text.Trim()
            if (-not [string]::IsNullOrWhiteSpace($company)) { $config.CompanyName = $company.Trim() }
        }
        Save-ToolkitConfig -Config $config
        $summary = "سيُنشأ مستخدم قاعدة بيانات وقاعدة جديدة ومفاتيح، ثم تُجهَّز الجداول. متابعة؟`n`nمجلد النسخ: " + $backupDir + "`nمجلد المفاتيح: " + $keyDir + "`nاسم الشركة: " + $config.CompanyName
        if (-not (Confirm-Ui $summary "الإعداد الأول")) { return }
        Invoke-Ui {
            $result = Initialize-ErpInstallation -AdminPassword $setupAdmin.Text -DatabaseName $setupDb.Text.Trim() -RoleName $setupRole.Text.Trim() -CreateSuperuser:$chkSuper.Checked -SuperuserName $setupUserName.Text.Trim() -SuperuserEmail $setupUserMail.Text.Trim() -SuperuserPassword $setupUserPass.Text -BuildFrontend:$chkBuild.Checked -OnLine { param($line) Write-Ui $line }
            $script:PgAdminPassword = $setupAdmin.Text
            $setupAdmin.Text = ""
            $setupUserPass.Text = ""
            Update-UiStatus
            Show-UiInfo ("الإعداد الأول اكتمل.`nقاعدة البيانات: " + $result.Database + "`nملف الإعداد: " + $result.EnvPath + "`n`nمهم: احفظ مفتاح النسخ الاحتياطي في مكان آمن خارج الجهاز.`n" + $result.BackupKey) "الإعداد الأول"
        }
    }))

    $prereqLabel = New-UiLabel -Text "المتطلبات على هذا الجهاز:" -X 20 -Y 48 -W 560 -H 24 -Bold
    $tabSetup.Controls.Add($prereqLabel)
    $script:PrereqText = New-Object System.Windows.Forms.TextBox
    $script:PrereqText.Location = New-Object System.Drawing.Point(20, 76)
    $script:PrereqText.Size = New-Object System.Drawing.Size(580, 300)
    $script:PrereqText.Multiline = $true
    $script:PrereqText.ReadOnly = $true
    $script:PrereqText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:PrereqText.WordWrap = $true
    $script:PrereqText.Font = New-Object System.Drawing.Font("Segoe UI", 11)
    $tabSetup.Controls.Add($script:PrereqText)
    $tabSetup.Controls.Add((New-UiButton -Text "فحص المتطلبات" -X 20 -Y 386 -W 180 -H 36 -OnClick { Invoke-Ui { Update-PrereqText } }))
    $tabSetup.Controls.Add((New-UiButton -Text "تثبيت متطلبات بايثون" -X 210 -Y 386 -W 200 -H 36 -OnClick { Invoke-Ui { Install-ErpPythonRequirements -OnLine { param($line) Write-Ui $line } } }))
    $tabSetup.Controls.Add((New-UiButton -Text "بناء الواجهة" -X 420 -Y 386 -W 180 -H 36 -OnClick { Invoke-Ui { Build-ErpFrontend -OnLine { param($line) Write-Ui $line }; Update-UiStatus } }))

    $linkPython = New-Object System.Windows.Forms.LinkLabel
    $linkPython.Text = "تنزيل Python"
    $linkPython.Location = New-Object System.Drawing.Point(920, 392)
    $linkPython.Size = New-Object System.Drawing.Size(160, 24)
    $linkPython.Add_LinkClicked({ Start-Process $script:DownloadLinks.Python | Out-Null })
    $tabSetup.Controls.Add($linkPython)
    $linkPg = New-Object System.Windows.Forms.LinkLabel
    $linkPg.Text = "تنزيل PostgreSQL 19"
    $linkPg.Location = New-Object System.Drawing.Point(760, 392)
    $linkPg.Size = New-Object System.Drawing.Size(160, 24)
    $linkPg.Add_LinkClicked({ Start-Process $script:DownloadLinks.PostgreSQL | Out-Null })
    $tabSetup.Controls.Add($linkPg)
    $linkNode = New-Object System.Windows.Forms.LinkLabel
    $linkNode.Text = "تنزيل Node.js"
    $linkNode.Location = New-Object System.Drawing.Point(620, 392)
    $linkNode.Size = New-Object System.Drawing.Size(130, 24)
    $linkNode.Add_LinkClicked({ Start-Process $script:DownloadLinks.Node | Out-Null })
    $tabSetup.Controls.Add($linkNode)

    # ---------------- تبويب 3: المتطلبات والتثبيت التلقائي ----------------
    $tabInstall = New-Object System.Windows.Forms.TabPage
    $tabInstall.Text = "المتطلبات والتثبيت"
    $tabs.Controls.Add($tabInstall)

    $tabInstall.Controls.Add((New-UiLabel -Text "بايثون وNode.js يُنزَّلان ويُثبَّتان من هنا بلا أي خطوة يدوية. PostgreSQL لا يُثبَّت تلقائيًا: يُستخدم الموجود، أو يُضبط خادم آخر في الشبكة." -X 20 -Y 12 -W 1060 -H 30 -Size 9 -Color "#555555"))

    $tabInstall.Controls.Add((New-UiButton -Text "تثبيت Python تلقائيًا" -X 880 -Y 50 -W 220 -H 40 -BackColor "#d8f0d8" -OnClick {
        Invoke-Ui {
            $result = Install-PythonRuntime -OnLine { param($line) Write-Ui $line }
            Show-UiInfo (Format-InstallResultLine "Python" $result) "تثبيت Python"
            Update-InstallTabText
        }
    }))
    $tabInstall.Controls.Add((New-UiButton -Text "تثبيت Node.js تلقائيًا" -X 640 -Y 50 -W 220 -H 40 -BackColor "#d8f0d8" -OnClick {
        Invoke-Ui {
            $result = Install-NodeRuntime -OnLine { param($line) Write-Ui $line }
            Show-UiInfo (Format-InstallResultLine "Node.js" $result) "تثبيت Node.js"
            Update-InstallTabText
        }
    }))
    $tabInstall.Controls.Add((New-UiButton -Text "تثبيت كل المتطلبات" -X 400 -Y 50 -W 220 -H 40 -BackColor "#cfe4ff" -OnClick {
        Invoke-Ui {
            $summary = Install-ErpPrerequisites -OnLine { param($line) Write-Ui $line }
            $lines = @()
            foreach ($item in $summary.Items) { $lines += (Format-InstallResultLine $item.Name $item.Result) }
            $lines += ""
            $lines += (Get-PostgresGuidanceText -Status $summary.Postgres)
            Show-UiInfo ($lines -join [Environment]::NewLine) "تثبيت المتطلبات"
            Update-InstallTabText
        }
    }))
    $tabInstall.Controls.Add((New-UiButton -Text "بناء حزمة عميل (بدون سورس)" -X 160 -Y 98 -W 220 -H 34 -BackColor "#cfe4ff" -OnClick { Invoke-BuildPackageUi }))
    $tabInstall.Controls.Add((New-UiButton -Text "فحص المتطلبات" -X 880 -Y 98 -W 220 -H 34 -OnClick { Invoke-Ui { Update-InstallTabText; Write-Ui "حُدّث فحص المتطلبات." } }))
    $tabInstall.Controls.Add((New-UiButton -Text "فحص/إصلاح Python" -X 640 -Y 98 -W 220 -H 34 -OnClick {
        Invoke-Ui {
            $result = Install-PythonRuntime -OnLine { param($line) Write-Ui $line }
            Show-UiInfo (Format-InstallResultLine "Python" $result) "فحص Python"
            Update-InstallTabText
        }
    }))

    $tabInstall.Controls.Add((New-UiLabel -Text "PostgreSQL (اكتشاف فقط — بلا تثبيت)" -X 20 -Y 142 -W 560 -H 24 -Bold))
    $script:PgStatusText = New-Object System.Windows.Forms.TextBox
    $script:PgStatusText.Location = New-Object System.Drawing.Point(20, 168)
    $script:PgStatusText.Size = New-Object System.Drawing.Size(1060, 54)
    $script:PgStatusText.Multiline = $true
    $script:PgStatusText.ReadOnly = $true
    $script:PgStatusText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:PgStatusText.WordWrap = $true
    $script:PgStatusText.Font = New-Object System.Drawing.Font("Segoe UI", 11)
    $tabInstall.Controls.Add($script:PgStatusText)

    $tabInstall.Controls.Add((New-UiLabel -Text "قاعدة البيانات على خادم آخر في الشبكة:" -X 20 -Y 230 -W 560 -H 24 -Bold))
    $tabInstall.Controls.Add((New-UiLabel -Text "الخادم (اسم أو IP):" -X 880 -Y 258 -W 200 -H 22 -Size 9))
    $pgHostBox = New-UiTextBox -X 660 -Y 256 -W 210 -Text ""
    $tabInstall.Controls.Add($pgHostBox)
    $tabInstall.Controls.Add((New-UiLabel -Text "المنفذ:" -X 600 -Y 258 -W 60 -H 22 -Size 9))
    $pgPortBox = New-UiTextBox -X 490 -Y 256 -W 100 -Text "5432"
    $tabInstall.Controls.Add($pgPortBox)
    $tabInstall.Controls.Add((New-UiLabel -Text "المستخدم:" -X 380 -Y 258 -W 100 -H 22 -Size 9))
    $pgUserBox = New-UiTextBox -X 250 -Y 256 -W 120 -Text "erp"
    $tabInstall.Controls.Add($pgUserBox)
    $tabInstall.Controls.Add((New-UiLabel -Text "القاعدة:" -X 200 -Y 294 -W 60 -H 22 -Size 9))
    $pgDbBox = New-UiTextBox -X 60 -Y 292 -W 130 -Text "erp_v3"
    $tabInstall.Controls.Add($pgDbBox)
    $tabInstall.Controls.Add((New-UiLabel -Text "كلمة السر:" -X 500 -Y 294 -W 90 -H 22 -Size 9))
    $pgPassBox = New-UiTextBox -X 300 -Y 292 -W 190 -Password
    $tabInstall.Controls.Add($pgPassBox)

    $tabInstall.Controls.Add((New-UiButton -Text "اختبار الاتصال" -X 880 -Y 330 -W 220 -H 38 -OnClick {
        Invoke-Ui {
            $port = 0
            if (-not [int]::TryParse($pgPortBox.Text.Trim(), [ref]$port)) { throw "منفذ غير صالح." }
            $check = Test-ErpDatabaseConnection -HostName $pgHostBox.Text.Trim() -Port $port -User $pgUserBox.Text.Trim() -Password $pgPassBox.Text -Database $pgDbBox.Text.Trim()
            if ($check.Ok) {
                Show-UiInfo ("الاتصال ناجح.`nالخادم: " + $pgHostBox.Text.Trim() + ":" + $port + "`nقاعدة: " + $check.Database + "`nالمستخدم: " + $check.Role + "`nPostgreSQL " + $check.ServerVersion) "اختبار الاتصال"
            } else {
                Show-UiError ("تعذّر الاتصال.`n" + $check.Detail) "اختبار الاتصال"
            }
        }
    }))
    $tabInstall.Controls.Add((New-UiButton -Text "حفظ واستخدام هذا الخادم" -X 620 -Y 330 -W 250 -H 38 -BackColor "#cfe4ff" -OnClick {
        Invoke-Ui {
            $port = 0
            if (-not [int]::TryParse($pgPortBox.Text.Trim(), [ref]$port)) { throw "منفذ غير صالح." }
            $check = Test-ErpDatabaseConnection -HostName $pgHostBox.Text.Trim() -Port $port -User $pgUserBox.Text.Trim() -Password $pgPassBox.Text -Database $pgDbBox.Text.Trim()
            if (-not $check.Ok) {
                Show-UiError ("لم يُحفظ شيء: الاتصال فشل أولًا.`n" + $check.Detail) "حفظ خادم قاعدة البيانات"
                return
            }
            $saved = Set-ErpDatabaseTarget -HostName $pgHostBox.Text.Trim() -Port $port -User $pgUserBox.Text.Trim() -Password $pgPassBox.Text -Database $pgDbBox.Text.Trim()
            $pgPassBox.Text = ""
            Show-UiInfo $saved.Message "خادم قاعدة البيانات"
            Update-UiStatus
            Update-InstallTabText
        }
    }))
    $tabInstall.Controls.Add((New-UiButton -Text "استخدام PostgreSQL المحلي" -X 380 -Y 330 -W 230 -H 38 -OnClick {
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

    $script:InstallStatusText = New-Object System.Windows.Forms.TextBox
    $script:InstallStatusText.Location = New-Object System.Drawing.Point(20, 376)
    $script:InstallStatusText.Size = New-Object System.Drawing.Size(1060, 100)
    $script:InstallStatusText.Multiline = $true
    $script:InstallStatusText.ReadOnly = $true
    $script:InstallStatusText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:InstallStatusText.WordWrap = $true
    $script:InstallStatusText.Font = New-Object System.Drawing.Font("Segoe UI", 11)
    $tabInstall.Controls.Add($script:InstallStatusText)

    # ---------------- تبويب 4: قاعدة البيانات ----------------
    $tabDb = New-Object System.Windows.Forms.TabPage
    $tabDb.Text = "قاعدة البيانات"
    $tabs.Controls.Add($tabDb)

    $tabDb.Controls.Add((New-UiLabel -Text "قواعد البيانات على هذا الجهاز (يتطلب كلمة سر postgres):" -X 20 -Y 12 -W 700 -H 24))
    $script:DbGrid = New-UiGrid -X 20 -Y 40 -W 1060 -H 240 -Columns @("القاعدة", "المالك", "الحجم", "ملاحظات")
    $tabDb.Controls.Add($script:DbGrid)

    $tabDb.Controls.Add((New-UiButton -Text "تحديث القائمة" -X 880 -Y 292 -W 200 -H 36 -OnClick { Update-DbGrid }))
    $tabDb.Controls.Add((New-UiButton -Text "إنشاء قاعدة جديدة" -X 660 -Y 292 -W 200 -H 36 -OnClick {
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
    $tabDb.Controls.Add((New-UiButton -Text "إعادة تسمية" -X 880 -Y 336 -W 200 -H 36 -OnClick {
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
    $tabDb.Controls.Add((New-UiButton -Text "حذف قاعدة (بنسخة أولًا)" -X 660 -Y 336 -W 200 -H 36 -BackColor "#f6dcdc" -OnClick {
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
    $tabDb.Controls.Add((New-UiButton -Text "استخدام هذه القاعدة للبرنامج" -X 880 -Y 380 -W 200 -H 36 -OnClick {
        $selected = Get-SelectedRowValue -Grid $script:DbGrid -Column "القاعدة"
        if (-not $selected) { Show-UiError "اختر قاعدة من القائمة أولًا."; return }
        Set-ActiveDatabase -Database $selected
    }))
    $tabDb.Controls.Add((New-UiButton -Text "ترقية المخطط (migrate)" -X 660 -Y 380 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $active = Get-ActiveDatabaseName
            if (-not $active) { throw "لا توجد قاعدة مضبوطة." }
            if (-not (Get-PgAdminFromUi)) { return }
            $backup = New-ErpBackup -Database $active -OnLine { param($line) Write-Ui $line }
            Write-Ui ("نسخة أمان قبل الترقية: " + $backup)
            $result = Invoke-ErpManage -Arguments @("migrate", "--noinput") -OnLine { param($line) Write-Ui $line }
            if ($result.ExitCode -ne 0) { throw "فشلت الترقية — البيانات كما هي، والنسخة محفوظة." }
            Write-Ui "تمت ترقية المخطط."
        }
    }))
    $tabDb.Controls.Add((New-UiButton -Text "استعادة نسخة إلى قاعدة جديدة" -X 660 -Y 424 -W 420 -H 36 -OnClick { Invoke-RestoreBackup }))
    $tabDb.Controls.Add((New-UiButton -Text "تغيير كلمة سر مستخدم قاعدة البيانات" -X 880 -Y 424 -W 200 -H 36 -OnClick {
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

    $tabDb.Controls.Add((New-UiButton -Text "املا البرنامج ببيانات تجريبية" -X 20 -Y 292 -W 320 -H 36 -OnClick { Invoke-SeedDemoUi }))
    $tabDb.Controls.Add((New-UiLabel -Text "بيانات العرض تشتغل على قاعدة فاضية فقط. لو فيه شركة أو قيود، ترفض ولا تلمس شيء." -X 20 -Y 336 -W 420 -H 44 -Size 9 -Color "#555555"))

    # ---------------- تبويب 4: الأدوار ----------------
    $tabRoles = New-Object System.Windows.Forms.TabPage
    $tabRoles.Text = "الأدوار والصلاحيات"
    $tabs.Controls.Add($tabRoles)
    $tabRoles.Controls.Add((New-UiLabel -Text "أدوار PostgreSQL (مستخدمون على مستوى قاعدة البيانات، غير مستخدمي البرنامج):" -X 20 -Y 12 -W 800 -H 24))
    $script:RoleGrid = New-UiGrid -X 20 -Y 40 -W 1060 -H 240 -Columns @("الدور", "دخول", "خصائص", "اتصالات")
    $tabRoles.Controls.Add($script:RoleGrid)
    $tabRoles.Controls.Add((New-UiButton -Text "تحديث القائمة" -X 880 -Y 292 -W 200 -H 36 -OnClick { Update-RoleGrid }))
    $tabRoles.Controls.Add((New-UiButton -Text "إنشاء دور جديد" -X 660 -Y 292 -W 200 -H 36 -OnClick {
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
    $tabRoles.Controls.Add((New-UiButton -Text "تعطيل / تشغيل الدخول" -X 660 -Y 336 -W 200 -H 36 -OnClick {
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
    $tabRoles.Controls.Add((New-UiButton -Text "تغيير كلمة سر الدور" -X 880 -Y 336 -W 200 -H 36 -OnClick {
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
    $tabRoles.Controls.Add((New-UiButton -Text "حذف دور" -X 660 -Y 380 -W 200 -H 36 -BackColor "#f6dcdc" -OnClick {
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
    $tabs.Controls.Add($tabBackup)
    $tabBackup.Controls.Add((New-UiLabel -Text "مجلد النسخ:" -X 920 -Y 14 -W 90 -H 24))
    $backupDirBox = New-UiTextBox -X 560 -Y 12 -W 350 -Text (Get-BackupDirectory)
    $tabBackup.Controls.Add($backupDirBox)
    $tabBackup.Controls.Add((New-UiButton -Text "استعراض" -X 440 -Y 10 -W 110 -H 30 -OnClick {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = "اختر مجلد حفظ النسخ الاحتياطية (درايف مختلف عن درايف البرنامج)"
        if ($dialog.ShowDialog($script:Form) -eq [System.Windows.Forms.DialogResult]::OK) { $backupDirBox.Text = $dialog.SelectedPath }
    }))
    $tabBackup.Controls.Add((New-UiButton -Text "حفظ مجلد النسخ" -X 310 -Y 10 -W 120 -H 30 -OnClick { Save-BackupDirFromUi -Box $backupDirBox }))

    $tabBackup.Controls.Add((New-UiLabel -Text "مجلد المفاتيح:" -X 920 -Y 52 -W 100 -H 24))
    $keyDirBox = New-UiTextBox -X 560 -Y 50 -W 350 -Text (Get-KeyDirectory)
    $tabBackup.Controls.Add($keyDirBox)
    $tabBackup.Controls.Add((New-UiButton -Text "استعراض" -X 440 -Y 48 -W 110 -H 30 -OnClick {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = "اختر مجلد مفاتيح النسخ (منفصل عن مجلد النسخ)"
        if ($dialog.ShowDialog($script:Form) -eq [System.Windows.Forms.DialogResult]::OK) { $keyDirBox.Text = $dialog.SelectedPath }
    }))
    $tabBackup.Controls.Add((New-UiButton -Text "حفظ مجلد المفاتيح" -X 310 -Y 48 -W 120 -H 30 -OnClick { Save-KeyDirFromUi -Box $keyDirBox }))

    $script:BackupGrid = New-UiGrid -X 20 -Y 90 -W 1060 -H 190 -Columns @("الملف", "التاريخ", "الحجم", "المسار")
    $tabBackup.Controls.Add($script:BackupGrid)
    $tabBackup.Controls.Add((New-UiButton -Text "نسخة الآن" -X 880 -Y 292 -W 200 -H 40 -BackColor "#d8f0d8" -OnClick { Invoke-BackupNow }))
    $tabBackup.Controls.Add((New-UiButton -Text "استعادة نسخة" -X 660 -Y 292 -W 200 -H 40 -OnClick { Invoke-RestoreBackup }))
    $tabBackup.Controls.Add((New-UiButton -Text "فحص مفتاح التشفير" -X 880 -Y 340 -W 200 -H 36 -OnClick {
        Invoke-Ui {
            $result = Test-BackupEncryptionKey
            if ($result.Ok) { Show-UiInfo $result.Detail "مفتاح التشفير" } else { throw $result.Detail }
        }
    }))
    $tabBackup.Controls.Add((New-UiButton -Text "فتح مجلد النسخ" -X 660 -Y 340 -W 200 -H 36 -OnClick {
        Invoke-Ui { Start-Process (Get-BackupDirectory) | Out-Null }
    }))
    $tabBackup.Controls.Add((New-UiButton -Text "فتح مجلد المفاتيح" -X 440 -Y 340 -W 200 -H 36 -OnClick {
        Invoke-Ui { Start-Process (Get-KeyDirectory) | Out-Null }
    }))
    $tabBackup.Controls.Add((New-UiButton -Text "تحديث القائمة" -X 220 -Y 340 -W 200 -H 36 -OnClick { Invoke-Ui { Update-BackupGrid; Write-Ui "حُدّثت قائمة النسخ." } }))

    # ---------------- تبويب 6: التشخيص ----------------
    $tabDoctor = New-Object System.Windows.Forms.TabPage
    $tabDoctor.Text = "التشخيص"
    $tabs.Controls.Add($tabDoctor)
    $script:DoctorGrid = New-UiGrid -X 20 -Y 56 -W 1060 -H 400 -Columns @("الفحص", "الحالة", "التفصيل", "ما يجب فعله")
    $tabDoctor.Controls.Add($script:DoctorGrid)
    $tabDoctor.Controls.Add((New-UiButton -Text "فحص شامل" -X 880 -Y 12 -W 200 -H 36 -OnClick { Invoke-Doctor }))
    $tabDoctor.Controls.Add((New-UiButton -Text "فتح مجلد السجلات" -X 660 -Y 12 -W 200 -H 36 -OnClick { Invoke-Ui { Start-Process (Join-Path (Get-ToolkitStateRoot) "logs") | Out-Null } }))

    # ---------------- تبويب 7: الترخيص ----------------
    $tabLicense = New-Object System.Windows.Forms.TabPage
    $tabLicense.Text = "الترخيص"
    $tabs.Controls.Add($tabLicense)
    $tabLicense.Controls.Add((New-UiLabel -Text "نفس محرك الترخيص المستخدم في نسخة الأرقام (RSA-2048). الترخيص ملف، والمفتاح الخاص يفضل على جهازك." -X 20 -Y 12 -W 1060 -H 26 -Size 9 -Color "#555555"))
    $script:LicenseStatusText = New-Object System.Windows.Forms.TextBox
    $script:LicenseStatusText.Location = New-Object System.Drawing.Point(20, 48)
    $script:LicenseStatusText.Size = New-Object System.Drawing.Size(1060, 90)
    $script:LicenseStatusText.Multiline = $true
    $script:LicenseStatusText.ReadOnly = $true
    $script:LicenseStatusText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:LicenseStatusText.WordWrap = $true
    $script:LicenseStatusText.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $tabLicense.Controls.Add($script:LicenseStatusText)
    $tabLicense.Controls.Add((New-UiButton -Text "اصنع مفتاح المرخّص" -X 860 -Y 160 -W 220 -H 44 -BackColor "#d8f0d8" -OnClick { Invoke-LicenseActionUi -Action Keygen -Title "مفتاح المرخّص" }))
    $tabLicense.Controls.Add((New-UiButton -Text "أصدر ترخيص لعميل" -X 860 -Y 216 -W 220 -H 44 -OnClick { Invoke-LicenseActionUi -Action Issue -Title "إصدار ترخيص" }))
    $tabLicense.Controls.Add((New-UiButton -Text "اقرا بصمة هذا الجهاز" -X 860 -Y 272 -W 220 -H 44 -OnClick { Invoke-LicenseActionUi -Action Fingerprint -Title "بصمة الجهاز" }))
    $tabLicense.Controls.Add((New-UiButton -Text "تحديث الحالة" -X 860 -Y 328 -W 220 -H 34 -OnClick { Invoke-Ui { Update-LicenseStatusText; Write-Ui "حُدّثت حالة الترخيص." } }))
    $tabLicense.Controls.Add((New-UiLabel -Text "المفتاح الخاص ميتطبعش ولا يتشارك. لو ضاع، مفيش ترخيص جديد يتعمل منه." -X 20 -Y 160 -W 800 -H 50 -Size 10 -Bold -Color "#a33"))

    # ---------------- السجل السفلي ----------------
    $logGroup = New-Object System.Windows.Forms.GroupBox
    $logGroup.Text = "سجل الأداة (كل ما يحدث يظهر هنا)"
    $logGroup.Location = New-Object System.Drawing.Point(20, 604)
    $logGroup.Size = New-Object System.Drawing.Size(1120, 160)
    $form.Controls.Add($logGroup)
    $script:LogBox = New-Object System.Windows.Forms.TextBox
    $script:LogBox.Multiline = $true
    $script:LogBox.ReadOnly = $true
    $script:LogBox.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:LogBox.Dock = [System.Windows.Forms.DockStyle]::Fill
    # سجل الأداة من اليسار لليمين: السطور بتبدأ بوقت ومسارات لاتينية
    $script:LogBox.RightToLeft = [System.Windows.Forms.RightToLeft]::No
    $script:LogBox.Font = New-Object System.Drawing.Font("Segoe UI", 11)
    $script:LogBox.BackColor = [System.Drawing.Color]::White
    $logGroup.Controls.Add($script:LogBox)

    $form.Add_Shown({
        Write-Ui "أداة المالك جاهزة."
        Update-UiStatus
        try { Update-PrereqText } catch { }
        try { Update-InstallTabText } catch { }
        try { Update-BackupGrid } catch { }
        try { Update-LicenseStatusText } catch { }
    })
    return $form
}

function Update-PrereqText {
    $report = Get-PrerequisiteReport
    $lines = @()
    foreach ($item in $report) {
        $mark = switch ($item.Status) { "OK" { "[✔]" } "WARN" { "[!]" } default { "[×]" } }
        $lines += ($mark + " " + $item.Name + ": " + $item.Detail)
        if ($item.Hint) { $lines += ("     → " + $item.Hint) }
        if ($item.Link) { $lines += ("     رابط التنزيل: " + $item.Link) }
    }
    $script:PrereqText.Text = ($lines -join [Environment]::NewLine)
    Write-Ui "حُدّثت حالة المتطلبات."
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
    if ($script:InstallStatusText) { $script:InstallStatusText.Text = ($lines -join [Environment]::NewLine) }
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
            [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, "تعذّر تشغيل ERP-v3", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
        }
        return
    }
    if ($Mode -eq "Stop") {
        try { Stop-ErpServer } catch { Write-Host $_.Exception.Message }
        return
    }
    if ($Mode -eq "SelfTest") {
        $report = Get-ErpDoctorReport
        foreach ($row in $report) { Write-Host ("[{0}] {1}: {2} {3}" -f $row.Status, $row.Check, $row.Detail, $row.Hint) }
        return
    }
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

if ($StartServer) { Invoke-Headless -Mode "Start"; exit 0 }
if ($StopServer) { Invoke-Headless -Mode "Stop"; exit 0 }
if ($SelfTest) { Invoke-Headless -Mode "SelfTest"; exit 0 }

try {
    $window = Build-ToolkitWindow
    [void]$window.ShowDialog()
} catch {
    Write-ToolkitLog ("توقفت الواجهة: " + $_.Exception.Message) "FATAL"
    [void][System.Windows.Forms.MessageBox]::Show(($_.Exception.Message + "`n`n" + $_.ScriptStackTrace), "توقفت أداة المالك", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error)
    exit 1
}
