#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : الترخيص (غلاف رقيق)
#
# لا يوجد أي منطق توقيع هنا. هذا غلاف يستدعي محرك الترخيص المعتمد
# (license-tool.ps1) الموجود بجواره في نفس المجلد، بنفس الأوضاع الثلاثة التي
# بُني عليها: Keygen / Fingerprint / Issue.
# والتوقيع نفسه في build/package/owner_license_tool.py وحده (ECDSA P-256) —
# نفس الصيغة التي يتحقق بها الباك إند في core/licensing.py.
#
# سبب وجوده: الأداة تفتح المحرك كنافذة تفاعلية مستقلة (له واجهته ورسائله)،
# والقائمة لا تحتاج أن تعرف شيئًا عن المفاتيح أو تنسيق JSON القانوني.
# ============================================================================

function Get-LicenseToolPath {
    $candidates = @(
        (Join-Path $PSScriptRoot "license-tool.ps1"),
        (Join-Path (Join-Path $PSScriptRoot "license") "license-tool.ps1")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

function Test-LicenseToolAvailable {
    return [bool](Get-LicenseToolPath)
}

function Invoke-LicenseTool {
    <# يفتح محرك الترخيص بالوضع المطلوب وينتظر انتهاءه. يرجع كود الخروج. #>
    param([Parameter(Mandatory = $true)][ValidateSet("Keygen", "Fingerprint", "Issue")][string]$Action)
    $tool = Get-LicenseToolPath
    if (-not $tool) {
        throw "محرك الترخيص غير موجود (license-tool.ps1) بجوار الأداة. أعد تركيب حزمة الأدوات."
    }
    $powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    Write-ToolkitLog ("تشغيل محرك الترخيص: " + $Action)
    # -STA مطلوب: المحرك يستخدم نوافذ Windows Forms لرسائله وأسئلته.
    $process = Start-Process -FilePath $powershell -PassThru -Wait -ArgumentList @(
        "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File", $tool, "-Action", $Action
    )
    Write-ToolkitLog ("محرك الترخيص انتهى (" + $Action + ") بكود " + $process.ExitCode)
    return $process.ExitCode
}

function Get-LicenseStatusSummary {
    <# ملخص سريع للمفاتيح والترخيص على هذا الجهاز، للعرض في القائمة #>
    $keyDir = Join-Path $env:USERPROFILE ".erp-license"
    $privateKey = Join-Path $keyDir "private-key.json"
    $publicTxt = Join-Path $PSScriptRoot "public-key.txt"
    $licensePath = $null
    try {
        $appRoot = Get-AppRoot
        $candidate = Join-Path $appRoot "backend\license\license.json"
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $licensePath = $candidate }
    } catch { }
    return [pscustomobject]@{
        PrivateKey = (Test-Path -LiteralPath $privateKey -PathType Leaf)
        PublicKey  = (Test-Path -LiteralPath $publicTxt -PathType Leaf)
        License    = $licensePath
    }
}
