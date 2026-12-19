<#
  فاحص الدوال: كل دالة تُستدعى لازم تكون معرّفة في الأداة أو تكون أمرًا معروفًا على ويندوز.
  يمسك دالة ناقصة (مثل Initialize-BackupDirectory التي كانت تُستدعى ولا وجود لها)،
  وهي أخطاء لا تظهر إلا عند الضغط على الزر الذي يستدعيها.

  الاستخدام:  powershell -NoProfile -File tests\Test-UndefinedFunctions.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"

$windowsCommands = @(
    "get-ciminstance", "get-service", "start-service", "stop-service", "restart-service",
    "get-netipaddress", "get-netroute", "get-authenticodesignature", "get-process",
    "start-process", "stop-process", "get-item", "get-childitem", "test-path", "new-item",
    "remove-item", "copy-item", "move-item", "set-content", "get-content", "join-path",
    "split-path", "resolve-path", "get-command", "where-object", "foreach-object",
    "select-object", "sort-object", "measure-object", "out-null", "out-string", "write-host",
    "write-output", "start-sleep", "invoke-webrequest", "invoke-restmethod", "expand-archive",
    "compress-archive", "convertfrom-json", "convertto-json", "add-type", "new-object",
    "set-location", "push-location", "pop-location", "get-date", "new-guid", "select-string",
    "read-host", "set-clipboard", "add-content", "get-filehash", "get-itemproperty", "test-connection",
    "add-member", "invoke-command",
    # أوامر أمن/مهام ويندوز أصلية: موجودة على Windows ومش موجودة على Linux،
    # والفاحص كان بيرفضها كأنها دوال ناقصة.
    "set-acl", "get-acl", "get-scheduledtask", "get-scheduledtaskinfo", "unregister-scheduledtask"
)

$files = Get-ChildItem -Path $Root -Recurse -Filter "*.ps1" -File
$defined = @{}
foreach ($file in $files) {
    $body = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8
    foreach ($m in [regex]::Matches($body, '(?m)^\s*function\s+([A-Za-z][\w-]+)')) {
        $defined[$m.Groups[1].Value.ToLower()] = $file.Name
    }
}

$missing = @()
$scanned = 0
foreach ($file in $files) {
    if ($file.Name -like "Test-*") { continue }
    $scanned++
    $raw = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8
    $raw = [regex]::Replace($raw, '(?s)<#.*?#>', '')
    $lines = $raw -split "`r?`n"
    $lineNo = 0
    foreach ($line in $lines) {
        $lineNo++
        if ($line.TrimStart().StartsWith("#")) { continue }
        foreach ($m in [regex]::Matches($line, '(?<![\w$.-])([A-Z][a-zA-Z0-9]*(?:-[A-Z][A-Za-z0-9]+)+)(?![\w.-])')) {
            $name = $m.Groups[1].Value
            $lower = $name.ToLower()
            if ($m.Index -gt 0 -and $line[$m.Index - 1] -eq '-') { continue }
            $before = $line.Substring(0, $m.Index)
            if (([regex]::Matches($before, '"')).Count % 2 -eq 1) { continue }
            if ($defined.ContainsKey($lower)) { continue }
            if ($windowsCommands -contains $lower) { continue }
            $missing += [pscustomobject]@{ File = $file.Name; Line = $lineNo; Name = $name }
        }
    }
}

Write-Host ("ملفات مفحوصة: " + $scanned + " — دوال معرّفة: " + $defined.Count)
if ($missing.Count -eq 0) {
    Write-Host "النتيجة: كل دالة مستدعاة معرّفة داخل الأداة أو أمر معروف." -ForegroundColor Green
    exit 0
}
foreach ($m in $missing) {
    Write-Host ("  " + $m.File + ":" + $m.Line + " — " + $m.Name) -ForegroundColor Red
}
Write-Host ("النتيجة: " + $missing.Count + " دالة مستدعاة وغير معرّفة.") -ForegroundColor Red
exit 1
