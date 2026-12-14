<#
  فاحص اللغة: أي نص إنجليزي ظاهر للمستخدم يبقى خطأ.
  الاستثناء الوحيد: أسماء البرامج والمسارات التقنية (Node.js · PostgreSQL · Python · C:\ ...).

  الاستخدام:  powershell -NoProfile -File tests\Test-ArabicUi.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"

# كلمات إنجليزية شائعة في الواجهات — ظهورها في نص للمستخدم يعني نصًا لم يُعرَّب
$englishWords = @(
    "Cancel", "OK", "Error", "Warning", "Success", "Ready", "Failed", "Failure",
    "Install", "Build", "Save", "Open", "Close", "Settings", "File", "Folder",
    "Path", "Name", "Password", "User", "Username", "Database", "Table", "Status",
    "Details", "Help", "About", "Exit", "Start", "Stop", "Retry", "Yes", "No",
    "Copy", "Paste", "Select", "Browse", "Refresh", "Update", "Delete", "Add",
    "New", "Edit", "Search", "Loading", "Please", "wait", "Running", "Done",
    "Not", "Found", "Missing", "Required", "Invalid", "Available", "Unavailable",
    "Working", "Completed", "Canceled", "Continue", "Back", "Next", "Finish"
)

# سياقات النصوص التي يراها المستخدم
$contexts = @(
    '-Text\s+"(?<text>[^"]*)"',
    '\.Text\s*=\s*"(?<text>[^"]*)"',
    '-Title\s+"(?<text>[^"]*)"',
    '-Prompt\s+"(?<text>[^"]*)"',
    '-Columns\s+@\((?<text>[^)]*)\)',
    'ToolTipText\s*=\s*"(?<text>[^"]*)"',
    'Show-UiInfo\s+"(?<text>[^"]*)"',
    'Show-UiError\s+"(?<text>[^"]*)"'
)

$files = Get-ChildItem -Path $Root -Filter "Admrail-Owner-Toolkit.ps1" -File
$uiFile = Join-Path $Root "Admrail-Owner-Toolkit.ps1"
if (-not (Test-Path -LiteralPath $uiFile)) { throw ("ملف الواجهة غير موجود: " + $uiFile) }

$lines = Get-Content -LiteralPath $uiFile -Encoding UTF8
$problems = @()
$lineNo = 0
foreach ($line in $lines) {
    $lineNo++
    $trimmed = $line.TrimStart()
    if ($trimmed.StartsWith("#")) { continue }
    foreach ($pattern in $contexts) {
        foreach ($m in [regex]::Matches($line, $pattern)) {
            $text = $m.Groups['text'].Value
            if ([string]::IsNullOrWhiteSpace($text)) { continue }
            foreach ($word in $englishWords) {
                if ($text -match ('(?<![A-Za-z])' + [regex]::Escape($word) + '(?![A-Za-z])')) {
                    $problems += [pscustomobject]@{ Line = $lineNo; Word = $word; Text = $text.Trim() }
                    break
                }
            }
        }
    }
}

# كلمات الحالة يجب أن تُعرض عربية دائمًا
$text = Get-Content -LiteralPath $uiFile -Raw -Encoding UTF8
$statusOk = ($text.Contains('"OK" { return "جاهز"')) -and ($text.Contains('"WARN" { return "تحذير"')) -and ($text.Contains('"FAIL" { return "مشكلة"'))
if (-not $statusOk) {
    $problems += [pscustomobject]@{ Line = 0; Word = "حالة"; Text = "دالة Get-StatusWord لا تعرض جاهز/تحذير/مشكلة" }
}

Write-Host ("سطور مفحوصة: " + $lineNo)
if ($problems.Count -eq 0) {
    Write-Host "النتيجة: لا نص إنجليزي ظاهر للمستخدم، وكلمات الحالة عربية." -ForegroundColor Green
    exit 0
}
foreach ($p in $problems) {
    Write-Host ("  سطر " + $p.Line + " — كلمة إنجليزية: " + $p.Word) -ForegroundColor Red
    Write-Host ("      " + $p.Text) -ForegroundColor DarkGray
}
Write-Host ("النتيجة: " + $problems.Count + " نصًا يحتاج تعريبًا.") -ForegroundColor Red
exit 1
