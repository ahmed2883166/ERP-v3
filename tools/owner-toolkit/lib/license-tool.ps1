<#
  ERP-v3 license toolkit — standalone.
  Works on stock Windows 10/11 with Windows PowerShell 5.1.
  No Python, no Docker, no internet, no repo needed.

  Called by the three .bat files next to it:
    make-license-key.bat        -Action Keygen
    read-machine-fingerprint.bat -Action Fingerprint
    issue-customer-license.bat  -Action Issue
#>
param(
    [ValidateSet("Keygen", "Fingerprint", "Issue")]
    [string]$Action = "Keygen",
    # Test hook only: JSON {"threshold":2,"parts":{...}} instead of reading WMI.
    [string]$PartsJson = ""
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$Root = $PSScriptRoot
$KeyDir = Join-Path $env:USERPROFILE ".erp-license"
$LogFile = Join-Path $KeyDir "license-tool.log"
$PrivateKeyFile = Join-Path $KeyDir "private-key.json"
$PublicKeyTxt = Join-Path $Root "public-key.txt"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$Title = "ERP-v3 license"
$AppName = "Admrail ERP v3"
$LicenseRelPath = "backend\license\license.lic"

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

# ---------------------------------------------------------------- encoding
function ConvertTo-B64Url([byte[]]$Bytes) {
    return ([Convert]::ToBase64String($Bytes)).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function ConvertFrom-B64Url([string]$Text) {
    $raw = $Text.Replace("-", "+").Replace("_", "/")
    switch ($raw.Length % 4) {
        2 { $raw += "==" }
        3 { $raw += "=" }
    }
    return [Convert]::FromBase64String($raw)
}

function ConvertTo-Sha256Hex([string]$Text) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($Text))
    } finally { $sha.Dispose() }
    return -join ($bytes | ForEach-Object { $_.ToString("x2") })
}

# JSON string escaping identical to Python json.dumps(ensure_ascii=False)
function ConvertTo-JsonText([string]$Text) {
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    foreach ($character in $Text.ToCharArray()) {
        $code = [int]$character
        if ($character -eq '"') { [void]$builder.Append('\"') }
        elseif ($character -eq '\') { [void]$builder.Append('\\') }
        elseif ($code -eq 8) { [void]$builder.Append('\b') }
        elseif ($code -eq 9) { [void]$builder.Append('\t') }
        elseif ($code -eq 10) { [void]$builder.Append('\n') }
        elseif ($code -eq 12) { [void]$builder.Append('\f') }
        elseif ($code -eq 13) { [void]$builder.Append('\r') }
        elseif ($code -lt 32) { [void]$builder.Append(('\u{0:x4}' -f $code)) }
        else { [void]$builder.Append($character) }
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

# ---------------------------------------------------------------- fingerprint
$Placeholders = @(
    "", "none", "unknown", "default string", "to be filled by o.e.m.",
    "to be filled by o.e.m", "system serial number", "not specified",
    "not applicable", "n/a", "invalid", "0", "00000000",
    "ffffffff-ffff-ffff-ffff-ffffffffffff"
)

function ConvertTo-NormalizedValue($Value) {
    $text = ([string]$Value).Trim()
    if ($Placeholders -contains $text.ToLower()) { return "" }
    $text = ($text -replace '\s+', '').ToUpperInvariant()
    if ($text.Length -lt 4) { return "" }
    $unique = ($text.ToCharArray() | Select-Object -Unique)
    if (($unique | Where-Object { $_ -ne '0' -and $_ -ne '-' }).Count -eq 0) { return "" }
    return $text
}

function Get-MachineParts {
    if ($PartsJson) {
        $parsed = $PartsJson | ConvertFrom-Json
        $override = @{}
        foreach ($property in $parsed.parts.PSObject.Properties) { $override[$property.Name] = [string]$property.Value }
        return $override
    }
    $raw = @{}
    try { $raw["uuid"] = (Get-CimInstance -ClassName Win32_ComputerSystemProduct -ErrorAction Stop).UUID } catch { }
    try { $raw["board"] = (Get-CimInstance -ClassName Win32_BaseBoard -ErrorAction Stop).SerialNumber } catch { }
    try { $raw["cpu"] = (Get-CimInstance -ClassName Win32_Processor -ErrorAction Stop | Select-Object -First 1).ProcessorId } catch { }
    try { $raw["disk"] = (Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction Stop).VolumeSerialNumber } catch { }
    try { $raw["guid"] = (Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Cryptography" -Name MachineGuid -ErrorAction Stop).MachineGuid } catch { }

    $parts = @{}
    foreach ($name in @("uuid", "board", "cpu", "disk", "guid")) {
        if (-not $raw.ContainsKey($name)) { continue }
        $normalized = ConvertTo-NormalizedValue $raw[$name]
        if ($normalized) { $parts[$name] = (ConvertTo-Sha256Hex $normalized).Substring(0, 12) }
    }
    return $parts
}

function Get-FingerprintDocument {
    $parts = Get-MachineParts
    if ($parts.Count -eq 0) {
        throw "لم أقرأ أي بصمة من هذا الجهاز. شغّل الملف على ويندوز عادي (مش جوه جهاز افتراضي مقفول)."
    }
    return [ordered]@{ threshold = [Math]::Min(2, $parts.Count); parts = $parts }
}

# ---------------------------------------------------------------- crypto
function New-RsaKeyPair {
    $rsa = [System.Security.Cryptography.RSA]::Create(2048)
    return $rsa
}

function Save-PrivateKey($Rsa, [string]$Path) {
    if (-not (Test-Path -LiteralPath $KeyDir)) { New-Item -ItemType Directory -Force -Path $KeyDir | Out-Null }
    $parameters = $Rsa.ExportParameters($true)
    $document = [ordered]@{
        modulus  = [Convert]::ToBase64String($parameters.Modulus)
        exponent = [Convert]::ToBase64String($parameters.Exponent)
        d        = [Convert]::ToBase64String($parameters.D)
        p        = [Convert]::ToBase64String($parameters.P)
        q        = [Convert]::ToBase64String($parameters.Q)
        dp       = [Convert]::ToBase64String($parameters.DP)
        dq       = [Convert]::ToBase64String($parameters.DQ)
        inverseQ = [Convert]::ToBase64String($parameters.InverseQ)
    }
    [System.IO.File]::WriteAllText($Path, ($document | ConvertTo-Json -Compress), $Utf8NoBom)
    try { icacls $Path /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null } catch { }
}

function Import-PrivateKey([string]$Path) {
    $document = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    $parameters = New-Object System.Security.Cryptography.RSAParameters
    $parameters.Modulus = [Convert]::FromBase64String($document.modulus)
    $parameters.Exponent = [Convert]::FromBase64String($document.exponent)
    $parameters.D = [Convert]::FromBase64String($document.d)
    $parameters.P = [Convert]::FromBase64String($document.p)
    $parameters.Q = [Convert]::FromBase64String($document.q)
    $parameters.DP = [Convert]::FromBase64String($document.dp)
    $parameters.DQ = [Convert]::FromBase64String($document.dq)
    $parameters.InverseQ = [Convert]::FromBase64String($document.inverseQ)
    $rsa = [System.Security.Cryptography.RSA]::Create()
    $rsa.ImportParameters($parameters)
    return $rsa
}

function Get-PublicKeyLine($Rsa) {
    $parameters = $Rsa.ExportParameters($false)
    return ("rsa2048:" + (ConvertTo-B64Url $parameters.Modulus) + ":" + (ConvertTo-B64Url $parameters.Exponent))
}

function Get-Signature($Rsa, [string]$CanonicalText) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($CanonicalText)
    $signature = $Rsa.SignData($bytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
    return (ConvertTo-B64Url $signature)
}

# ---------------------------------------------------------------- license
function New-CanonicalPayload([string]$LicId, [string]$Customer, [string]$Issued, [string]$Expires, [int]$Grace, $Fingerprint, [int]$MaxUsers, [int]$MaxBranches) {
    $partPairs = New-Object System.Collections.Generic.List[string]
    foreach ($name in @($Fingerprint.parts.Keys | Sort-Object)) {
        $partPairs.Add((ConvertTo-JsonText $name) + ":" + (ConvertTo-JsonText ([string]$Fingerprint.parts[$name])))
    }
    $fingerprintText = '{"parts":{' + ($partPairs -join ",") + '},"threshold":' + [int]$Fingerprint.threshold + '}'

    $fields = New-Object System.Collections.Generic.List[string]
    $fields.Add((ConvertTo-JsonText "customer") + ":" + (ConvertTo-JsonText $Customer))
    $fields.Add((ConvertTo-JsonText "edition") + ":" + (ConvertTo-JsonText "standard"))
    $fields.Add((ConvertTo-JsonText "expires_on") + ":" + (ConvertTo-JsonText $Expires))
    $fields.Add((ConvertTo-JsonText "features") + ':' + '["core"]')
    $fields.Add((ConvertTo-JsonText "fingerprint") + ":" + $fingerprintText)
    $fields.Add((ConvertTo-JsonText "grace_days") + ":" + [string]$Grace)
    $fields.Add((ConvertTo-JsonText "issued_on") + ":" + (ConvertTo-JsonText $Issued))
    $fields.Add((ConvertTo-JsonText "lic_id") + ":" + (ConvertTo-JsonText $LicId))
    $fields.Add((ConvertTo-JsonText "max_branches") + ":" + [string]$MaxBranches)
    $fields.Add((ConvertTo-JsonText "max_users") + ":" + [string]$MaxUsers)
    $fields.Add((ConvertTo-JsonText "notes") + ':' + (ConvertTo-JsonText ""))
    return "{" + ($fields -join ",") + "}"
}

function New-LicenseFile([string]$Path, $Rsa, [string]$Customer, [string]$Expires, $Fingerprint, [int]$Grace = 14, [int]$MaxUsers = 0, [int]$MaxBranches = 0) {
    $issued = (Get-Date).ToString("yyyy-MM-dd")
    $licId = "LIC-" + $issued + "-" + ([guid]::NewGuid().ToString("N").Substring(0, 6))
    $canonical = New-CanonicalPayload -LicId $licId -Customer $Customer -Issued $issued -Expires $Expires -Grace $Grace -Fingerprint $Fingerprint -MaxUsers $MaxUsers -MaxBranches $MaxBranches
    $signature = Get-Signature $Rsa $canonical
    $document = [ordered]@{
        format    = "erp-v3-license/1"
        alg       = "RS256"
        key_id    = "erp-v3-rsa"
        payload   = $canonical
        signature = $signature
    }
    $json = "{`r`n  `"format`": `"erp-v3-license/1`",`r`n  `"alg`": `"RS256`",`r`n  `"key_id`": `"erp-v3-rsa`",`r`n  `"payload`": " + $canonical + ",`r`n  `"signature`": `"" + $signature + "`"`r`n}`r`n"
    [System.IO.File]::WriteAllText($Path, $json, $Utf8NoBom)
    return $licId
}

function Get-PayloadFromLicense([string]$Path) {
    $raw = Get-Content -LiteralPath $Path -Raw
    $start = $raw.IndexOf('"payload"')
    if ($start -lt 0) { throw "الملف ليس ملف ترخيص صالحًا." }
    $open = $raw.IndexOf('{', $start)
    $depth = 0
    $end = -1
    for ($i = $open; $i -lt $raw.Length; $i++) {
        if ($raw[$i] -eq '{') { $depth++ }
        elseif ($raw[$i] -eq '}') { $depth--; if ($depth -eq 0) { $end = $i; break } }
    }
    if ($end -lt 0) { throw "الملف ليس ملف ترخيص صالحًا." }
    return ($raw.Substring($open, $end - $open + 1) | ConvertFrom-Json)
}

function Install-LicenseIntoApp([string]$LicensePath) {
    $folder = Pick-Folder "اختار مجلد البرنامج (اللي فيه مجلد backend)"
    if (-not $folder) { return $null }
    $targetDir = Join-Path $folder "backend\license"
    if (-not (Test-Path -LiteralPath (Join-Path $folder "backend"))) {
        Show-Error "المجلد اللي اخترته مفيهوش مجلد backend. اختار مجلد البرنامج نفسه."
        return $null
    }
    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    $target = Join-Path $targetDir "license.lic"
    Copy-Item -LiteralPath $LicensePath -Destination $target -Force
    return $target
}

# ---------------------------------------------------------------- actions
function Invoke-Keygen {
    $existing = Test-Path -LiteralPath $PrivateKeyFile
    if ($existing) {
        if (-not (Ask-YesNo "فيه مفتاح مرخّص على الجهاز ده بالفعل.`n`nلو عملت مفتاح جديد، كل التراخيص القديمة هتبقى لاغية ومحتاجة إعادة إصدار.`n`nتكمل بمفتاح جديد؟")) { return }
    }

    $rsa = New-RsaKeyPair
    Save-PrivateKey $rsa $PrivateKeyFile
    $publicLine = Get-PublicKeyLine $rsa
    [System.IO.File]::WriteAllText($PublicKeyTxt, ('PUBLIC_KEY_B64 = "' + $publicLine + '"' + "`r`n"), $Utf8NoBom)
    if (-not (Test-Path -LiteralPath $KeyDir)) { New-Item -ItemType Directory -Force -Path $KeyDir | Out-Null }
    [System.IO.File]::WriteAllText((Join-Path $KeyDir "public-key.txt"), ('PUBLIC_KEY_B64 = "' + $publicLine + '"' + "`r`n"), $Utf8NoBom)
    Write-Log ("public key written: " + $PublicKeyTxt)

    $fingerprint = $null
    try {
        $fingerprint = Get-FingerprintDocument
    } catch {
        Show-Info ("تم إنشاء المفتاح وحفظه.`n`nملف المفتاح: " + $PublicKeyTxt + "`nابعته للمهندس على Instinct.`n`nبس مقدرتش أقرا بصمة الجهاز: " + $_.Exception.Message + "`n`nشغّل read-machine-fingerprint.bat بعد كده.")
        return
    }

    $customer = Ask-Text "اسم يظهر في الترخيص (اسمك أو اسم شركتك):" "نسختي"
    if (-not $customer) { $customer = "نسختي" }
    $expires = (Get-Date).AddYears(1).ToString("yyyy-MM-dd")
    $licensePath = Join-Path $Root "license.lic"
    $licId = New-LicenseFile -Path $licensePath -Rsa $rsa -Customer $customer -Expires $expires -Fingerprint $fingerprint

    $installed = $null
    if (Ask-YesNo ("تم إنشاء ترخيص لهذا الجهاز صالح حتى " + $expires + ".`n`nأثبّته في البرنامج دلوقتي؟ (هتختار مجلد البرنامج)")) {
        $installed = Install-LicenseIntoApp $licensePath
    }

    $message = "خلص.`n`n١) ملف المفتاح: " + $PublicKeyTxt + "`n    ابعته للمهندس على Instinct — مش محتاج commit ولا push.`n`n٢) المفتاح الخاص (سرّي): " + $PrivateKeyFile + "`n    احفظ نسخة على فلاشة أو مكان تاني — بيه بس تصدر تراخيص العملاء.`n`n٣) ترخيص جهازك: " + $licensePath + " (" + $licId + ")"
    if ($installed) { $message += "`n    اتحط في: " + $installed }
    else { $message += "`n    حطه بنفسك في مجلد backend\license جوه مجلد البرنامج باسم license.lic" }
    $message += "`n`nبعدها أعد تشغيل البرنامج."
    Show-Info $message
}

function Invoke-Fingerprint {
    $fingerprint = Get-FingerprintDocument
    $target = Pick-Save "احفظ ملف بصمة الجهاز" "machine-fingerprint.json" "JSON file (*.json)|*.json" $Root
    if (-not $target) { return }
    $json = "{`"threshold`":" + $fingerprint.threshold + ",`"parts`":{" + ((@($fingerprint.parts.Keys | Sort-Object) | ForEach-Object { '"' + $_ + '":"' + $fingerprint.parts[$_] + '"' }) -join ",") + "}}"
    [System.IO.File]::WriteAllText($target, $json, $Utf8NoBom)
    Show-Info ("تم. ابعث الملف ده للمرخِّص:`n" + $target)
}

function Invoke-Issue {
    if (-not (Test-Path -LiteralPath $PrivateKeyFile)) {
        throw "مفيش مفتاح على الجهاز ده. شغّل الأول make-license-key.bat"
    }
    $fingerprintFile = Pick-File "اختار ملف بصمة جهاز العميل" "JSON file (*.json)|*.json" $Root
    if (-not $fingerprintFile) { return }
    $payload = Get-PayloadFromLicense $fingerprintFile 2>$null
    $parts = @{}
    $threshold = 2
    try {
        $raw = Get-Content -LiteralPath $fingerprintFile -Raw | ConvertFrom-Json
        foreach ($property in $raw.parts.PSObject.Properties) { $parts[$property.Name] = [string]$property.Value }
        if ($raw.threshold) { $threshold = [int]$raw.threshold }
    } catch {
        throw "ملف البصمة غير مقروء أو ليس ملف JSON صالحًا."
    }
    if ($parts.Count -eq 0) { throw "ملف البصمة لا يحمل أي جزء." }
    $fingerprint = [ordered]@{ threshold = [Math]::Min($threshold, $parts.Count); parts = $parts }

    $customer = Ask-Text "اسم العميل كما يظهر في الترخيص:" ""
    if (-not $customer) { return }
    $expires = Ask-Text "تاريخ الانتهاء بالشكل 2027-12-31:" ((Get-Date).AddYears(1).ToString("yyyy-MM-dd"))
    if (-not $expires) { return }
    if ($expires -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "التاريخ لازم يكون بالشكل 2027-12-31." }

    $target = Pick-Save "احفظ الترخيص" "license.lic" "License file (*.lic)|*.lic" $Root
    if (-not $target) { return }

    $rsa = Import-PrivateKey $PrivateKeyFile
    $licId = New-LicenseFile -Path $target -Rsa $rsa -Customer $customer -Expires $expires -Fingerprint $fingerprint
    Show-Info ("تم إصدار الترخيص:`n" + $target + "`n(" + $licId + ")`n`nالتثبيت عند العميل: حطه في مجلد backend\license جوه مجلد البرنامج باسم license.lic، وبعدها أعد تشغيل البرنامج.")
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
