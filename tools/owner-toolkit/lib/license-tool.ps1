<#
  ERP-v3 license toolkit — واجهة فقط، والتوقيع في مكان واحد.

  يعمل على Windows 10/11 مع Windows PowerShell 5.1. يُنادى من ملفات .bat
  الثلاثة بجواره:
    make-license-key.bat         -Action Keygen
    read-machine-fingerprint.bat -Action Fingerprint
    issue-customer-license.bat   -Action Issue

  **لا يوجد أي تشفير في هذا الملف، ولا يجب أن يوجد.**
  التوقيع كله في build/package/owner_license_tool.py (ECDSA P-256 / SHA-256)،
  وهي نفس الصيغة التي يتحقق بها الباك إند في backend/core/licensing.py.

  السبب: كان هنا تنفيذ مستقل بمفتاح RSA-2048، والباك إند يتحقق بـECDSA —
  فأي ترخيص يخرج من هذه الأداة كان مستحيلًا أن يعدّي البوابة، وكل إصدار من
  ملف بصمة سليم كان يفشل قبل أن يبدأ. مصدر توقيع واحد فقط: تنفيذان للكريبتو
  يعنيان نفس العيب بعد ستة أشهر.
#>
param(
    [ValidateSet("Keygen", "Fingerprint", "Issue")]
    [string]$Action = "Keygen",
    # اختبار فقط: معرّف جهاز بدل قراءة السجل (لا يُستخدم في التشغيل العادي).
    [string]$MachineGuid = ""
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$Root = $PSScriptRoot
$KeyDir = Join-Path $env:USERPROFILE ".erp-license"
$LogFile = Join-Path $KeyDir "license-tool.log"
$VaultFile = Join-Path $KeyDir "owner-license-key.enc"
$PublicKeyTxt = Join-Path $Root "public-key.txt"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$Title = "ERP-v3 license"
$LicenseRelPath = "backend\license\license.json"

# ---------------------------------------------------------------- UI helpers
function Write-Log([string]$Text) {
    try {
        if (-not (Test-Path -LiteralPath $KeyDir)) { New-Item -ItemType Directory -Force -Path $KeyDir | Out-Null }
        $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -LiteralPath $LogFile -Value ("[" + $stamp + "] " + $Text) -Encoding UTF8
    } catch { }
}

function Show-Info([string]$Text) {
    [void][System.Windows.Forms.MessageBox]::Show($Text, $Title,
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Information,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button1,
        [System.Windows.Forms.MessageBoxOptions]::RightAlign)
}

function Show-Error([string]$Text) {
    [void][System.Windows.Forms.MessageBox]::Show($Text, $Title,
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button1,
        [System.Windows.Forms.MessageBoxOptions]::RightAlign)
}

function Ask-YesNo([string]$Text) {
    $answer = [System.Windows.Forms.MessageBox]::Show($Text, $Title,
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Question,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button2,
        [System.Windows.Forms.MessageBoxOptions]::RightAlign)
    return ($answer -eq [System.Windows.Forms.DialogResult]::Yes)
}

function Ask-Text([string]$Prompt, [string]$DefaultValue = "") {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = $Title
    $form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $form.ClientSize = New-Object System.Drawing.Size(540, 180)
    $form.StartPosition = "CenterScreen"
    $form.FormBorderStyle = "FixedDialog"
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true

    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Prompt
    $label.SetBounds(15, 15, 510, 65)

    $box = New-Object System.Windows.Forms.TextBox
    $box.SetBounds(15, 85, 510, 26)
    $box.Text = $DefaultValue

    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = "موافق"
    $ok.SetBounds(315, 130, 100, 28)
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK

    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = "إلغاء"
    $cancel.SetBounds(425, 130, 100, 28)
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel

    $form.Controls.AddRange(@($label, $box, $ok, $cancel))
    $form.AcceptButton = $ok
    $form.CancelButton = $cancel
    if ($form.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $box.Text.Trim() }
    return $null
}

function Ask-Secret([string]$Prompt) {
    <# كلمة سر المفتاح الخاص: لا تُعرض على الشاشة ولا تُكتب في سجل. #>
    $form = New-Object System.Windows.Forms.Form
    $form.Text = $Title
    $form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
    $form.ClientSize = New-Object System.Drawing.Size(540, 180)
    $form.StartPosition = "CenterScreen"
    $form.FormBorderStyle = "FixedDialog"
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true

    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Prompt
    $label.SetBounds(15, 15, 510, 65)

    $box = New-Object System.Windows.Forms.TextBox
    $box.SetBounds(15, 85, 510, 26)
    $box.UseSystemPasswordChar = $true

    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = "موافق"
    $ok.SetBounds(315, 130, 100, 28)
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK

    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = "إلغاء"
    $cancel.SetBounds(425, 130, 100, 28)
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel

    $form.Controls.AddRange(@($label, $box, $ok, $cancel))
    $form.AcceptButton = $ok
    $form.CancelButton = $cancel
    if ($form.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $box.Text }
    return $null
}

function Pick-File([string]$Prompt, [string]$Filter, [string]$InitialDir) {
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = $Prompt
    $dialog.Filter = $Filter
    if ($InitialDir -and (Test-Path -LiteralPath $InitialDir)) { $dialog.InitialDirectory = $InitialDir }
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.FileName }
    return $null
}

function Pick-Save([string]$Prompt, [string]$FileName, [string]$Filter, [string]$InitialDir) {
    $dialog = New-Object System.Windows.Forms.SaveFileDialog
    $dialog.Title = $Prompt
    $dialog.FileName = $FileName
    $dialog.Filter = $Filter
    $dialog.OverwritePrompt = $true
    if ($InitialDir -and (Test-Path -LiteralPath $InitialDir)) { $dialog.InitialDirectory = $InitialDir }
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.FileName }
    return $null
}

function Pick-Folder([string]$Prompt) {
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = $Prompt
    $dialog.ShowNewFolderButton = $false
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.SelectedPath }
    return $null
}

# ------------------------------------------------------- أداة التوقيع (بايثون)
function Get-OwnerToolPath {
    <# أداة الإصدار الوحيدة: build/package/owner_license_tool.py في المستودع #>
    $candidates = @()
    if ($env:ADMRAIL_OWNER_TOOL) { $candidates += $env:ADMRAIL_OWNER_TOOL }
    $candidates += @(
        (Join-Path $Root "owner_license_tool.py"),
        (Join-Path (Join-Path (Join-Path $Root "..") "..") "build\package\owner_license_tool.py"),
        (Join-Path (Join-Path (Join-Path (Join-Path $Root "..") "..") "..") "build\package\owner_license_tool.py")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    return $null
}

function Get-PythonPath {
    <# بايثون الذي يشغّل أداة الإصدار — مع التأكد أن cryptography موجودة #>
    foreach ($name in @("python.exe", "python", "py")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $command -or -not $command.Source) { continue }
        $arguments = @("-c", "import cryptography,sys;sys.exit(0)")
        if ($name -eq "py") { $arguments = @("-3") + $arguments }
        try {
            & $command.Source @arguments 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { return $command.Source }
        } catch { }
    }
    return $null
}

function Invoke-OwnerTool {
    <# يشغّل أداة الإصدار ويرجع مخرجاتها. لا يطبع كلمة السر ولا يكتبها في سجل. #>
    param([string[]]$Arguments, [string]$Passphrase = "")
    $tool = Get-OwnerToolPath
    if (-not $tool) {
        throw ("أداة الإصدار غير موجودة (build\package\owner_license_tool.py). " +
            "شغّل الملف من داخل المستودع، أو اضبط ADMRAIL_OWNER_TOOL بمساره.")
    }
    $python = Get-PythonPath
    if (-not $python) {
        throw "مفيش بايثون 3 مع مكتبة cryptography على الجهاز. ثبّتها: py -m pip install cryptography"
    }
    Write-Log ("تشغيل أداة الإصدار: " + $tool)
    $hadPassphrase = Test-Path Env:\ADMRAIL_KEY_PASSPHRASE
    $previous = $env:ADMRAIL_KEY_PASSPHRASE
    if ($Passphrase) { $env:ADMRAIL_KEY_PASSPHRASE = $Passphrase }
    try {
        $output = & $python $tool @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally {
        if ($Passphrase) {
            if ($hadPassphrase) { $env:ADMRAIL_KEY_PASSPHRASE = $previous }
            else { Remove-Item Env:\ADMRAIL_KEY_PASSPHRASE -ErrorAction SilentlyContinue }
        }
    }
    return [pscustomobject]@{ ExitCode = $code; Output = (@($output) -join "`r`n") }
}

function Protect-SecretFile {
    <#
      تقييد صلاحيات ملف سرّي على حساب المستخدم وحده.
      كل مسار وكلمة سر بين علامتَي تنصيص: اسم مستخدم فيه مسافة كان يقسّم
      الأمر إلى وسيطتين ويكسر icacls بصمت.
    #>
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return }
    try {
        $account = (whoami).Trim()
        if (-not $account) { return }
        # ${account} بأقواس: "$account:" بتتقري كمتغيّر بـscope فتفشل قبل التنفيذ.
        & icacls $Path /inheritance:r /grant:r "${account}:(R,W)" | Out-Null
    } catch {
        Write-Log ("تعذّر تقييد صلاحيات " + $Path + ": " + $_.Exception.Message)
    }
}

# ---------------------------------------------------------------- fingerprint
function Get-MachineFingerprint {
    <#
      معرّف الجهاز الذي يقارنه الترخيص فعلًا: MachineGuid — وهو نفسه الذي
      يُرسَل للبرنامج في ERP_MACHINE_ID. (كان هنا بصمة أجزاء/عتبة لا يقرأها
      الباك إند، فترخيص مربوط بجهاز كان يمرّ بلا ربط.)
    #>
    if ($MachineGuid) { return $MachineGuid.Trim() }
    $guid = $null
    try {
        $guid = (Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Cryptography" -Name MachineGuid -ErrorAction Stop).MachineGuid
    } catch { }
    if (-not $guid) {
        throw "مقدرتش أقرا معرّف الجهاز من السجل (MachineGuid). شغّل الملف على ويندوز عادي بصلاحية قراءة."
    }
    return ([string]$guid).Trim()
}

function Write-FingerprintFile([string]$Path, [string]$Guid) {
    $document = [ordered]@{
        machine        = $Guid
        machine_source = "MachineGuid"
        note           = "ضع هذا الملف مع طلب الترخيص: يُصدر الترخيص بـ--machine بنفس القيمة."
    }
    [System.IO.File]::WriteAllText($Path, ($document | ConvertTo-Json), $Utf8NoBom)
}

function Read-FingerprintFile([string]$Path) {
    <# معرّف الجهاز من ملف بصمة. يرجع "" لترخيص غير مرتبط بجهاز. #>
    $document = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    $machine = ""
    if ($document.PSObject.Properties.Name -contains "machine") { $machine = [string]$document.machine }
    if (-not $machine -and $document.PSObject.Properties.Name -contains "parts") {
        throw ("ملف البصمة قديم (بصمة أجزاء) ولا يحمل معرّف جهاز يقرأه البرنامج. " +
            "اطلب من العميل ملف بصمة جديدًا من read-machine-fingerprint.bat.")
    }
    return $machine.Trim()
}

# ---------------------------------------------------------------- actions
function Invoke-Keygen {
    $tool = Get-OwnerToolPath
    if (-not $tool) {
        throw ("أداة الإصدار غير موجودة (build\package\owner_license_tool.py). " +
            "توليد المفاتيح يتم بها وحدها — لا يوجد توليد مفاتيح داخل هذه الأداة.")
    }
    if (Test-Path -LiteralPath $VaultFile) {
        if (-not (Ask-YesNo "فيه مفتاح توقيع مشفّر على الجهاز ده بالفعل.`n`nلو عملت مفتاح جديد، كل التراخيص القديمة هتبقى لاغية ومحتاجة إعادة إصدار.`n`nتكمل بمفتاح جديد؟")) { return }
    }
    $passphrase = Ask-Secret "كلمة سر المفتاح الخاص (تُحفظ مشفّرة، ولا تظهر في أي ملف أو سجل):"
    if (-not $passphrase) { return }
    $confirm = Ask-Secret "أكّد كلمة السر:"
    if ($confirm -ne $passphrase) { throw "كلمتا السر غير متطابقتين." }

    if (-not (Test-Path -LiteralPath $KeyDir)) { New-Item -ItemType Directory -Force -Path $KeyDir | Out-Null }
    $arguments = @("init-keys", "--vault", $VaultFile, "--public-out", $PublicKeyTxt, "--force")
    $result = Invoke-OwnerTool -Arguments $arguments -Passphrase $passphrase
    Protect-SecretFile -Path $VaultFile
    if ($result.ExitCode -ne 0) {
        throw ("فشل توليد المفتاح:`n" + $result.Output)
    }
    Write-Log ("public key written: " + $PublicKeyTxt)
    $publicLine = ""
    try { $publicLine = (Get-Content -LiteralPath $PublicKeyTxt -Raw).Trim() } catch { }

    $message = "خلص.`n`n١) المفتاح العام: " + $PublicKeyTxt +
        "`n    انسخه إلى backend\core\license_key.py في المستودع ثم أعد بناء الخلفية — بدونه البرنامج لا يتحقق من أي ترخيص.`n" +
        "`n٢) المفتاح الخاص (مشفّر بكلمتك): " + $VaultFile +
        "`n    احفظ نسخة على فلاشة — بيه بس تُصدر تراخيص العملاء. من غيره تُعاد إصدار كل التراخيص.`n" +
        "`n٣) بعد كتابة المفتاح العام في المستودع: أصدر ترخيص العميل من issue-customer-license.bat."
    if ($publicLine) { $message += "`n`nالمفتاح العام:`n" + $publicLine }
    Show-Info $message
}

function Invoke-Fingerprint {
    $guid = Get-MachineFingerprint
    $target = Pick-Save "احفظ ملف بصمة الجهاز" "machine-fingerprint.json" "JSON file (*.json)|*.json" $Root
    if (-not $target) { return }
    Write-FingerprintFile -Path $target -Guid $guid
    Show-Info ("تم. ابعث الملف ده للمرخِّص:`n" + $target + "`n`nمعرّف الجهاز: " + $guid)
}

function Invoke-Issue {
    if (-not (Test-Path -LiteralPath $VaultFile)) {
        throw "مفيش مفتاح توقيع على الجهاز ده. شغّل الأول make-license-key.bat."
    }
    $fingerprintFile = Pick-File "اختار ملف بصمة جهاز العميل (أو Cancel لترخيص يعمل على أي جهاز)" "JSON file (*.json)|*.json" $Root
    $machine = ""
    if ($fingerprintFile) { $machine = Read-FingerprintFile $fingerprintFile }

    $customer = Ask-Text "اسم العميل كما يظهر في الترخيص:" ""
    if (-not $customer) { return }
    $expires = Ask-Text "تاريخ الانتهاء بالشكل 2027-12-31 (اتركه فاضي = بلا انتهاء):" ((Get-Date).AddYears(1).ToString("yyyy-MM-dd"))
    if ($null -eq $expires) { return }
    if ($expires -and $expires -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "التاريخ لازم يكون بالشكل 2027-12-31." }
    $branches = Ask-Text "أقصى عدد فروع (0 = بلا حد):" "0"
    if ($null -eq $branches) { return }
    $users = Ask-Text "أقصى عدد مستخدمين (0 = بلا حد):" "0"
    if ($null -eq $users) { return }
    $activities = Ask-Text "الأنشطة المسموحة مفصولة بفاصلة (اتركه فاضي = كل الأنشطة):" ""

    $target = Pick-Save "احفظ الترخيص" "license.json" "License file (*.json)|*.json" $Root
    if (-not $target) { return }

    $passphrase = Ask-Secret "كلمة سر المفتاح الخاص:"
    if (-not $passphrase) { return }

    $arguments = @(
        "issue", "--vault", $VaultFile, "--customer", $customer,
        "--branches", ([string]$branches).Trim(), "--users", ([string]$users).Trim(),
        "--out", $target
    )
    if ($expires) { $arguments += @("--expires", $expires) } else { $arguments += "--no-expiry" }
    if ($machine) { $arguments += @("--machine", $machine) }
    if ($activities) { $arguments += @("--activities", $activities) }

    $result = Invoke-OwnerTool -Arguments $arguments -Passphrase $passphrase
    if ($result.ExitCode -ne 0) {
        throw ("فشل إصدار الترخيص:`n" + $result.Output)
    }
    $message = "تم إصدار الترخيص:`n" + $target + "`n`n" + $result.Output +
        "`n`nالتثبيت عند العميل: ضع الملف في مجلد license جوه مجلد البرنامج باسم license.json، وبعدها أعد تشغيل البرنامج." +
        "`n`nملاحظة: الترخيص المنتهي لا يحبس بيانات العميل — البرنامج يفتح بوضع قراءة فقط، والنسخ الاحتياطي والاسترجاع يعملان."
    Show-Info $message
}

try {
    Write-Log ("start " + $Action)
    switch ($Action) {
        "Keygen" { Invoke-Keygen }
        "Fingerprint" { Invoke-Fingerprint }
        "Issue" { Invoke-Issue }
    }
    Write-Log ("done " + $Action)
} catch {
    Write-Log ("error " + $_.Exception.Message)
    Show-Error ("حصلت مشكلة:`n`n" + $_.Exception.Message + "`n`nالتفاصيل محفوظة في:`n" + $LogFile)
}
