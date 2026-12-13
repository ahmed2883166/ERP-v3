#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - أداة العميل (٤ خيارات فقط)
# تُشغَّل من Client-Toolkit.cmd في جذر حزمة العميل. لا شيء هنا يخص المالك:
# لا نسخ احتياطي، لا قاعدة بيانات، لا ترخيص، لا بناء.
# ============================================================================

if (-not (Get-Command Get-AppRoot -ErrorAction SilentlyContinue)) {
    foreach ($name in @("Admrail-Common.ps1", "Admrail-Postgres.ps1", "Admrail-Server.ps1", "Admrail-Client.ps1")) {
        $path = Join-Path $PSScriptRoot $name
        if (Test-Path -LiteralPath $path -PathType Leaf) { . $path }
    }
}

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Write-Line {
    param([string]$Text = "", [string]$Color = "Gray")
    Write-Host $Text -ForegroundColor $Color
}

function Get-Root { return (Get-AppRoot) }

function Get-Port {
    $config = Get-ClientConfig -Root (Get-Root)
    return [int]$config.port
}

function Show-StatusPanel {
    $root = Get-Root
    $config = Get-ClientConfig -Root $root
    $state = Get-ErpProcessState -Name "backend"
    Write-Line ""
    Write-Line "حالة البرنامج" "White"
    if ($state) {
        Write-Line ("  يعمل الآن على المنفذ " + $config.port + " (رقم العملية " + $state.pid + ")") "Green"
    } else {
        Write-Line "  متوقف" "Yellow"
    }
    Write-Line ("  العنوان على هذا الجهاز: http://127.0.0.1:" + $config.port + "/")
    $license = "غير مسطّب"
    try {
        $licenseDir = Join-Path $root "license"
        $files = @(Get-ChildItem -LiteralPath $licenseDir -File -ErrorAction SilentlyContinue)
        if ($files.Count -gt 0) { $license = "موجود" }
    } catch { }
    Write-Line ("  الترخيص: " + $license)
    $version = Join-Path $root "VERSION.txt"
    if (Test-Path -LiteralPath $version -PathType Leaf) {
        foreach ($line in (Get-Content -LiteralPath $version -Encoding UTF8 | Select-Object -First 3)) { Write-Line ("  " + $line) }
    }
}

function Show-LanPanel {
    $config = Get-ClientConfig -Root (Get-Root)
    $port = [int]$config.port
    $addresses = @(Get-ClientLanAddresses)
    Write-Line ""
    Write-Line "عنوان الشبكة المحلية" "White"
    Write-Line ("  من هذا الجهاز:  http://127.0.0.1:" + $port + "/") "Green"
    if ($addresses.Count -eq 0) {
        Write-Line "  لا يوجد عنوان شبكة على هذا الجهاز (الكابل أو الواي فاي غير موصول)." "Yellow"
        return
    }
    foreach ($address in $addresses) {
        Write-Line ("  للموظفين:       http://" + $address + ":" + $port + "/") "Green"
    }
    $primary = "http://" + $addresses[0] + ":" + $port + "/"
    Write-Line ""
    Write-Line ("  العنوان الذي تبعته للموظفين: " + $primary) "White"
    $copy = Read-Host "  انسخ العنوان للحافظة؟ (ن/ي) [ي]"
    if ($copy -ne "ن") {
        try { Set-Clipboard -Value $primary; Write-Line "  تم النسخ. الصقه في واتساب أو أي رسالة." "Green" }
        catch { Write-Line ("  لم أستطع النسخ تلقائيًا. انسخه يدويًا: " + $primary) "Yellow" }
    }
    $null = Write-ClientAddressFiles -Root (Get-Root) -Port $port -Addresses $addresses

    if (Test-ClientFirewallRule -Port $port) {
        Write-Line "  الدخول من أجهزة الشبكة مفتوح (قاعدة جدار الحماية موجودة)." "Green"
        return
    }
    Write-Line ""
    Write-Line "  الدخول من أجهزة أخرى على الشبكة مقفول: ويندوز لا يسمح بالمنفذ بعد." "Yellow"
    Write-Line "  فتحه يعني السماح لأي جهاز على نفس الشبكة المحلية بالوصول للبرنامج." "Yellow"
    $answer = Read-Host "  أفتحه الآن؟ (ن/ي) [ن]"
    if ($answer -ne "ي") {
        Write-Line ("  لم يُفتح. لو احتجته لاحقًا، شغّل الأداة مرة أخرى واختر 4." ) "DarkGray"
        return
    }
    if (-not (Test-IsAdministrator)) {
        Write-Line "  فتح المنفذ يحتاج صلاحية مدير: ستظهر رسالة من ويندوز، اضغط «نعم»." "Yellow"
    }
    $result = Enable-ClientFirewall -Port $port -OnLine { param($line) Write-Line ("  " + $line) "DarkGray" }
    switch ($result) {
        "already" { Write-Line "  القاعدة موجودة بالفعل." "Green" }
        "added" { Write-Line "  تم فتح المنفذ. جرّب العنوان من جهاز آخر على الشبكة." "Green" }
        "denied" { Write-Line "  لم تُمنح الصلاحية، فالمنفذ ما زال مقفولًا. شغّل الأداة بصلاحية مدير ثم اختر 4." "Red" }
        default { Write-Line "  فشل فتح المنفذ. الأمر الذي يمكن تشغيله يدويًا بصلاحية مدير:" "Red"
            Write-Line ("  netsh advfirewall firewall add rule name=\"ERP-v3 (TCP " + $port + ")\" dir=in action=allow protocol=TCP localport=" + $port + " profile=private,domain") "DarkGray" }
    }
}

Write-Line ""
Write-Line "==============================================" "Cyan"
Write-Line "   أداة العميل - ERP-v3" "Cyan"
Write-Line "==============================================" "Cyan"

$running = $true
while ($running) {
    Write-Line ""
    Write-Line "1) تشغيل البرنامج وفتح المتصفح" "White"
    Write-Line "2) إيقاف البرنامج"
    Write-Line "3) حالة البرنامج"
    Write-Line "4) عنوان الشبكة المحلية (للموظفين)"
    Write-Line "0) خروج" "White"
    $choice = Read-Host "اختر رقمًا"
    try {
        switch ($choice) {
            "1" { Start-ErpClient; Write-Line ("البرنامج يعمل: http://127.0.0.1:" + (Get-Port) + "/") "Green" }
            "2" { Stop-ErpClient -OnLine { param($line) Write-Line $line }; Write-Line "تم الإيقاف. البيانات محفوظة." "Green" }
            "3" { Show-StatusPanel }
            "4" { Show-LanPanel }
            "0" { $running = $false }
            default { Write-Line "اختيار غير معروف." "Yellow" }
        }
    } catch {
        Write-Line ("تعذّر التنفيذ: " + $_.Exception.Message) "Red"
        Write-Line ("السجل: " + (Get-ToolkitLogPath)) "DarkGray"
    }
}
