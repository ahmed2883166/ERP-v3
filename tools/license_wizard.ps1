<#
    معالج ترخيص ERP-v3 — نوافذ عربية بسيطة، بلا أوامر يكتبها المستخدم.
    يُشغَّل من الملفات الثلاثة في جذر المشروع:
      اصنع-مفتاح-المرخّص.bat      → Action Keygen
      اقرا-بصمة-الجهاز.bat        → Action Fingerprint
      اصدر-ترخيص-لعميل.bat        → Action Issue
#>
param(
    [ValidateSet("Keygen", "Fingerprint", "Issue")]
    [string]$Action = "Keygen"
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$Root = Split-Path -Parent $PSScriptRoot
$KeyDir = Join-Path $env:USERPROFILE ".erp-license"
$LogFile = Join-Path $KeyDir "last-run.log"
$PublicKeyFile = Join-Path $Root "backend\licensing\public_key.py"
$PrivateKeyFile = Join-Path $KeyDir "private_key.pem"
$LicenseDir = Join-Path $Root "license"
$Title = "ترخيص البرنامج"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-Log([string]$Text) {
    try {
        if (-not (Test-Path $KeyDir)) { New-Item -ItemType Directory -Path $KeyDir -Force | Out-Null }
        $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $LogFile -Value ("[" + $stamp + "] " + $Text) -Encoding UTF8
    } catch { }
}

function Show-Info([string]$Text, [string]$BoxTitle = $Title) {
    [void][System.Windows.Forms.MessageBox]::Show(
        $Text, $BoxTitle,
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Information,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button1,
        [System.Windows.Forms.MessageBoxOptions]::RightAlign)
}

function Show-Error([string]$Text) {
    [void][System.Windows.Forms.MessageBox]::Show(
        $Text, "حصلت مشكلة",
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button1,
        [System.Windows.Forms.MessageBoxOptions]::RightAlign)
}

function Ask-YesNo([string]$Text, [string]$BoxTitle) {
    $answer = [System.Windows.Forms.MessageBox]::Show(
        $Text, $BoxTitle,
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Question,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button2,
        [System.Windows.Forms.MessageBoxOptions]::RightAlign)
    return ($answer -eq [System.Windows.Forms.DialogResult]::Yes)
}

function Ask-Text([string]$BoxTitle, [string]$Prompt, [string]$DefaultValue = "") {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = $BoxTitle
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
    $ok.Text = "تمام"
    $ok.SetBounds(315, 130, 100, 32)
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK

    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = "إلغاء"
    $cancel.SetBounds(425, 130, 100, 32)
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel

    $form.Controls.AddRange(@($label, $box, $ok, $cancel))
    $form.AcceptButton = $ok
    $form.CancelButton = $cancel
    if ($form.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $box.Text.Trim() }
    return $null
}

function Pick-File([string]$Prompt, [string]$InitialDir) {
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = $Prompt
    $dialog.Filter = "ملف JSON (*.json)|*.json|كل الملفات (*.*)|*.*"
    if ($InitialDir -and (Test-Path $InitialDir)) { $dialog.InitialDirectory = $InitialDir }
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.FileName }
    return $null
}

function Pick-Save([string]$Prompt, [string]$FileName, [string]$Filter) {
    $dialog = New-Object System.Windows.Forms.SaveFileDialog
    $dialog.Title = $Prompt
    $dialog.FileName = $FileName
    $dialog.Filter = $Filter
    $dialog.OverwritePrompt = $true
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.FileName }
    return $null
}

function Get-LocalPython {
    foreach ($name in @("python", "py")) {
        if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { continue }
        try {
            if ($name -eq "py") {
                & py -3 -c "import cryptography" 2>$null | Out-Null
            } else {
                & python -c "import cryptography" 2>$null | Out-Null
            }
            if ($LASTEXITCODE -eq 0) { return $name }
        } catch { }
    }
    return $null
}

# يشغّل أداة الترخيص: بايثون محلي لو متاح، وإلا داخل حاوية البرنامج (Docker).
function Invoke-Tool {
    param(
        [string[]]$LocalArgs,
        [string[]]$DockerArgs,
        [string[]]$MountHosts = @(),
        [string[]]$MountTargets = @()
    )

    $python = Get-LocalPython
    if ($python) {
        Push-Location $Root
        try {
            if ($python -eq "py") {
                $output = & py -3 (Join-Path $Root "tools\license_tool.py") @LocalArgs 2>&1
            } else {
                $output = & python (Join-Path $Root "tools\license_tool.py") @LocalArgs 2>&1
            }
        } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw (($output | Out-String).Trim()) }
        return ($output | Out-String)
    }

    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "مش لاقي Python ولا Docker على الجهاز، وواحد منهم لازم لتوليد المفتاح. ثبّت Docker Desktop أو Python."
    }
    $composeArgs = @("compose", "run", "--rm", "--no-deps", "-T", "-v", ($Root + "\tools:/tool:ro"))
    for ($i = 0; $i -lt $MountHosts.Count; $i++) {
        $composeArgs += @("-v", ($MountHosts[$i] + ":" + $MountTargets[$i]))
    }
    $composeArgs += @("backend", "python", "/tool/license_tool.py")
    $composeArgs += $DockerArgs
    Push-Location $Root
    try { $output = & docker @composeArgs 2>&1 } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw (($output | Out-String).Trim()) }
    return ($output | Out-String)
}

function Get-FingerprintJson {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "محتاج Docker شغّال على الجهاز عشان أقرا بصمة الجهاز من البرنامج."
    }
    Push-Location $Root
    try {
        $output = & docker compose run --rm --no-deps -T backend python manage.py license_fingerprint --json 2>&1
    } finally { Pop-Location }
    $lines = @($output | ForEach-Object { $_.ToString().Trim() } | Where-Object { $_.StartsWith("{") })
    if ($LASTEXITCODE -eq 0 -and $lines.Count -gt 0) { return $lines[-1] }
    throw ("مش عرفت أقرا بصمة الجهاز من البرنامج.`n`n" + (($output | Out-String).Trim()))
}

function Get-CodePublicKey {
    if (-not (Test-Path $PublicKeyFile)) { return "" }
    $text = [System.IO.File]::ReadAllText($PublicKeyFile, [System.Text.Encoding]::UTF8)
    $match = [regex]::Match($text, '(?m)^PUBLIC_KEY_B64\s*=\s*"([^"]*)"')
    if ($match.Success) { return $match.Groups[1].Value }
    return ""
}

# يكتب سطر المفتاح في ملف نصي يبعته أحمد للمهندس بدل ما يعمل commit أو push.
function Write-PublicKeyText([string]$Key) {
    if (-not (Test-Path $KeyDir)) { New-Item -ItemType Directory -Path $KeyDir -Force | Out-Null }
    $line = $Key + "`r`n"
    [System.IO.File]::WriteAllText((Join-Path $KeyDir "public-key.txt"), $line, $Utf8NoBom)
    $rootTxt = Join-Path $Root "public-key.txt"
    try { [System.IO.File]::WriteAllText($rootTxt, $line, $Utf8NoBom) } catch { }
    return $rootTxt
}

function Invoke-Keygen {
    $codeKey = Get-CodePublicKey
    $hasPrivate = Test-Path $PrivateKeyFile
    $publicKey = ""

    if ($hasPrivate) {
        $output = Invoke-Tool -LocalArgs @("pub", "--key", $PrivateKeyFile) -DockerArgs @("pub", "--key", "/keys/private_key.pem") -MountHosts @($KeyDir) -MountTargets @("/keys")
        $match = [regex]::Match(($output | Out-String), '[A-Za-z0-9_\-]{40,}')
        if (-not $match.Success) { throw "فيه مفتاح خاص على الجهاز بس مش عرفت أشتق المفتاح العام منه." }
        $publicKey = $match.Value
        if ($codeKey -and $codeKey -ne $publicKey) {
            $go = Ask-YesNo ("المفتاح اللي جوه البرنامج مش هو المفتاح اللي على جهازك.`n`nلو عملت مفتاح جديد، كل التراخيص القديمة هتبقى لاغية ومحتاجة إعادة إصدار.`n`nتكمل بمفتاح جديد؟") "المفتاح مختلف"
            if (-not $go) { return }
            $hasPrivate = $false
        }
    } elseif ($codeKey) {
        $go = Ask-YesNo ("البرنامج فيه مفتاح مرخّص، بس مفيش مفتاح خاص على الجهاز ده.`n`nمن غير المفتاح الخاص مش هتقدر تصدر تراخيص.`n`nأعمل مفتاح جديد؟ (هيلغي التراخيص القديمة)") "مفيش مفتاح خاص"
        if (-not $go) { return }
    }

    if (-not $hasPrivate) {
        if (-not (Test-Path $KeyDir)) { New-Item -ItemType Directory -Path $KeyDir -Force | Out-Null }
        $localArgs = @("keygen", "--out", $KeyDir)
        $dockerArgs = @("keygen", "--out", "/keys")
        if ($codeKey) { $localArgs += "--force"; $dockerArgs += "--force" }
        $output = Invoke-Tool -LocalArgs $localArgs -DockerArgs $dockerArgs -MountHosts @($KeyDir) -MountTargets @("/keys")
        $match = [regex]::Match(($output | Out-String), 'PUBLIC_KEY_B64\s*=\s*"([^"]+)"')
        if (-not $match.Success) { throw "المفتاح اتعمل بس مش عرفت أقراه من الناتج. ابعته للمهندس." }
        $publicKey = $match.Groups[1].Value
    }

    $codeHasKey = $false
    if (Test-Path $PublicKeyFile) {
        $text = [System.IO.File]::ReadAllText($PublicKeyFile, [System.Text.Encoding]::UTF8)
        $updated = [regex]::Replace($text, '(?m)^PUBLIC_KEY_B64\s*=\s*"[^"]*"', 'PUBLIC_KEY_B64 = "' + $publicKey + '"')
        if ($updated -ne $text) { [System.IO.File]::WriteAllText($PublicKeyFile, $updated, $Utf8NoBom) }
        $codeHasKey = $true
    }
    $txtPath = Write-PublicKeyText $publicKey
    Write-Log ("public key ready: " + $txtPath)

    if (-not $codeHasKey) {
        Show-Info ("المفتاح جاهز واتحفظ.`n`nملف المفتاح: " + $txtPath + "`nابعته للمهندس على Instinct — مش محتاج commit ولا push.`n`nترخيص جهازك هيكمل بعد ما تحدّث البرنامج وتشغّل الملف ده تاني.")
        return
    }

    try {
        $fingerprintJson = Get-FingerprintJson
        $fingerprintFile = Join-Path $KeyDir "my-fingerprint.json"
        [System.IO.File]::WriteAllText($fingerprintFile, $fingerprintJson, $Utf8NoBom)

        $customer = Ask-Text "ترخيص جهازك" "اسم يظهر في الترخيص (اسمك أو اسم شركتك):" "نسختي"
        if (-not $customer) { $customer = "نسختي" }
        $expires = (Get-Date).AddYears(1).ToString("yyyy-MM-dd")
        $licenseTemp = Join-Path $KeyDir "license.lic"
        $issueLocal = @("issue", "--key", $PrivateKeyFile, "--fingerprint", $fingerprintFile, "--customer", $customer, "--expires", $expires, "--grace", "14", "-o", $licenseTemp)
        $issueDocker = @("issue", "--key", "/keys/private_key.pem", "--fingerprint", "/fp/my-fingerprint.json", "--customer", $customer, "--expires", $expires, "--grace", "14", "-o", "/keys/license.lic")
        Invoke-Tool -LocalArgs $issueLocal -DockerArgs $issueDocker -MountHosts @($KeyDir, $KeyDir) -MountTargets @("/keys", "/fp") | Out-Null
        if (-not (Test-Path $licenseTemp)) { throw ("الترخيص ماتعملش. راجع السجل: " + $LogFile) }

        if (-not (Test-Path $LicenseDir)) { New-Item -ItemType Directory -Path $LicenseDir -Force | Out-Null }
        Copy-Item $licenseTemp (Join-Path $LicenseDir "license.lic") -Force
    } catch {
        Write-Log ("license step failed: " + $_.Exception.Message)
        Show-Info ("المفتاح جاهز واتحفظ في: " + $txtPath + "`n`nبس ترخيص جهازك ما اتعملش لسه:`n" + $_.Exception.Message + "`n`nشغّل الملف ده تاني بعد ما تحدّث البرنامج.")
        return
    }

    $rebuilt = $false
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        $go = Ask-YesNo ("المفتاح والترخيص جاهزين.`n`nأعيد بناء البرنامج وأشغّله دلوقتي؟ (ممكن ياخد دقايق)") "إعادة البناء"
        if ($go) {
            Push-Location $Root
            try {
                & docker compose build backend 2>&1 | Out-Null
                & docker compose up -d backend 2>&1 | Out-Null
                $rebuilt = $true
            } finally { Pop-Location }
        }
    }

    $message = "خلص.`n`nالمفتاح الخاص: " + $PrivateKeyFile + "`nاحفظ نسخة منه على فلاشة أو مكان تاني — بيه بس تقدر تجدد تراخيص.`n`nترخيص جهازك: " + (Join-Path $LicenseDir "license.lic") + "`nصالح لسنة."
    if (-not $rebuilt) { $message += "`n`nالبرنامج محتاج يعيد البناء عشان المفتاح يدخل جواه." }
    $message += "`n`nابعت الملف اللي جنب الملف ده: public-key.txt`nللمهندس على Instinct — مش محتاج تعمل commit ولا push."
    Show-Info $message
}

function Invoke-Fingerprint {
    $fingerprintJson = Get-FingerprintJson
    $target = Pick-Save "حفظ بصمة الجهاز" "بصمة-الجهاز.json" "ملف JSON (*.json)|*.json"
    if (-not $target) { return }
    [System.IO.File]::WriteAllText($target, $fingerprintJson, $Utf8NoBom)
    Show-Info ("تم. ابعث الملف ده للمرخِّص:`n" + $target)
}

function Invoke-Issue {
    if (-not (Test-Path $PrivateKeyFile)) {
        throw "مفيش مفتاح مرخّص على الجهاز ده. شغّل الأول: اصنع-مفتاح-المرخّص.bat"
    }
    $fingerprintFile = Pick-File "اختار ملف بصمة جهاز العميل" $KeyDir
    if (-not $fingerprintFile) { return }

    $customer = Ask-Text "اسم العميل" "اسم العميل كما يظهر في الترخيص:" ""
    if (-not $customer) { return }

    $defaultExpiry = (Get-Date).AddYears(1).ToString("yyyy-MM-dd")
    $expires = Ask-Text "تاريخ الانتهاء" "تاريخ الانتهاء بالشكل 2027-12-31:" $defaultExpiry
    if (-not $expires) { return }
    if ($expires -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "التاريخ لازم يكون بالشكل 2027-12-31." }

    $target = Pick-Save "حفظ الترخيص" "license.lic" "ملف ترخيص (*.lic)|*.lic"
    if (-not $target) { return }

    $targetDir = Split-Path -Parent $target
    $targetName = Split-Path -Leaf $target
    $fingerprintDir = Split-Path -Parent $fingerprintFile
    $fingerprintName = Split-Path -Leaf $fingerprintFile
    $issueLocal = @("issue", "--key", $PrivateKeyFile, "--fingerprint", $fingerprintFile, "--customer", $customer, "--expires", $expires, "--grace", "14", "-o", $target)
    $issueDocker = @("issue", "--key", "/keys/private_key.pem", "--fingerprint", ("/fp/" + $fingerprintName), "--customer", $customer, "--expires", $expires, "--grace", "14", "-o", ("/out/" + $targetName))
    Invoke-Tool -LocalArgs $issueLocal -DockerArgs $issueDocker -MountHosts @($KeyDir, $fingerprintDir, $targetDir) -MountTargets @("/keys", "/fp", "/out") | Out-Null

    Show-Info ("تم إصدار الترخيص:`n" + $target + "`n`nالتثبيت عند العميل: حط الملف في مجلد license اللي جوه مجلد البرنامج، وبعدها أعد تشغيل الخدمة.")
}

try {
    Write-Log ("start " + $Action)
    $projectMarkers = @((Join-Path $Root "docker-compose.yml"), (Join-Path $Root "backend\licensing\public_key.py"))
    if (-not ($projectMarkers | Where-Object { Test-Path $_ })) {
        throw "الملفات مش مكانها. شغّل الملف من جوه مجلد البرنامج (اللي فيه docker-compose.yml)."
    }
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
