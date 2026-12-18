<#
  فاحص المتغيرات المحجوزة في PowerShell.
  يمسك أي إسناد أو تعريف لمعامل باسم متغير محجوز — وده اللي كسر النافذة:
  «Cannot overwrite variable Host because it is read-only or constant.»

  الاستخدام:  powershell -NoProfile -File tests\Test-ReservedVariables.ps1
  يفحص كل ملفات .ps1 داخل مجلد الأداة.
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"

# أسماء محجوزة لا يجوز الإسناد إليها (قراءتها مسموحة)
$reserved = @(
    "_", "args", "input", "this", "PSItem", "foreach", "switch", "Matches",
    "Error", "Host", "PID", "PSVersionTable", "PSScriptRoot", "PSCommandPath",
    "MyInvocation", "ExecutionContext", "StackTrace", "ShellId",
    "HOME", "PWD", "Profile", "LASTEXITCODE",
    "IsWindows", "IsLinux", "IsMacOS", "NestedPromptLevel"
)

$patterns = @(
    @{ Kind = "إسناد";            Regex = '(?<![\w:$])\$(?<name>[A-Za-z_]\w*)\s*=(?!=)' },
    @{ Kind = "معامل دالة";       Regex = 'param\s*\([^)]*?\$(?<name>[A-Za-z_]\w*)' },
    @{ Kind = "معامل دالة";       Regex = '\[\s*[\w\.\[\]]+\s*\]\s*\$(?<name>[A-Za-z_]\w*)' },
    @{ Kind = "حلقة foreach";     Regex = 'foreach\s*\(\s*\$(?<name>[A-Za-z_]\w*)' },
    @{ Kind = "متغير catch";      Regex = 'catch\s*\[[^\]]*\]\s*\{' }
)

$files = Get-ChildItem -Path $Root -Recurse -Filter "*.ps1" -File | Sort-Object FullName
$problems = @()
$scanned = 0

foreach ($file in $files) {
    $scanned++
    $lines = Get-Content -LiteralPath $file.FullName -Encoding UTF8
    $lineNo = 0
    foreach ($line in $lines) {
        $lineNo++
        # تجاهل التعليقات الصرفة و«رمي المخرجات» المتعارف عليه ($null = ...)
        $code = $line
        $trimmed = $line.TrimStart()
        if ($trimmed.StartsWith("#")) { continue }
        if ($trimmed -match '^\$null\s*=') { continue }

        # كل الأسماء داخل أي بلوك param(...) — لا الأول فقط
        foreach ($pm in [regex]::Matches($code, 'param\s*\(')) {
            $depth = 0
            $sub = ""
            for ($i = $pm.Index + $pm.Length - 1; $i -lt $code.Length; $i++) {
                if ($code[$i] -eq '(') { $depth++ }
                elseif ($code[$i] -eq ')') { $depth--; if ($depth -eq 0) { $sub = $code.Substring($pm.Index, $i - $pm.Index + 1); break } }
            }
            $inner = $sub -replace '^param\s*\(', ''
            $inner = $inner.Substring(0, [Math]::Max(0, $inner.Length - 1))
            $depth = 0
            $part = ""
            $parts = @()
            foreach ($ch in $inner.ToCharArray()) {
                if ($ch -eq '(' -or $ch -eq '[') { $depth++ }
                elseif ($ch -eq ')' -or $ch -eq ']') { $depth-- }
                if ($ch -eq ',' -and $depth -eq 0) { $parts += $part; $part = "" }
                else { $part += $ch }
            }
            $parts += $part
            foreach ($one in $parts) {
                $first = [regex]::Match($one, '\$(?<name>[A-Za-z_]\w*)')
                if ($first.Success -and ($reserved -contains $first.Groups['name'].Value)) {
                    $problems += [pscustomobject]@{ File = $file.FullName; Line = $lineNo; Name = $first.Groups['name'].Value; Kind = "معامل param"; Text = $trimmed }
                }
            }
        }

        foreach ($name in $reserved) {
            # إسناد مباشر
            if ($code -match ('(?<![\w:$])\$' + [regex]::Escape($name) + '\s*=(?!=)')) {
                $problems += [pscustomobject]@{ File = $file.FullName; Line = $lineNo; Name = $name; Kind = "إسناد"; Text = $trimmed }
                continue
            }
            # معامل دالة بهذا الاسم: تعريف بنوع [type]$name أو param($name)
            if ($code -match ('param\s*\([^)]*\[\s*[\w\.\[\]]+\s*\]\s*\$' + [regex]::Escape($name) + '\b') -or
                $code -match ('param\s*\(\s*\$' + [regex]::Escape($name) + '\b')) {
                $problems += [pscustomobject]@{ File = $file.FullName; Line = $lineNo; Name = $name; Kind = "معامل"; Text = $trimmed }
                continue
            }
            # حلقة foreach بهذا الاسم
            if ($code -match ('foreach\s*\(\s*\$' + [regex]::Escape($name) + '\b')) {
                $problems += [pscustomobject]@{ File = $file.FullName; Line = $lineNo; Name = $name; Kind = "حلقة"; Text = $trimmed }
            }
        }
    }
}

Write-Host ("ملفات مفحوصة: " + $scanned)
if ($problems.Count -eq 0) {
    Write-Host "النتيجة: لا إسناد لأي متغير محجوز في أي ملف." -ForegroundColor Green
    exit 0
}

foreach ($p in $problems) {
    Write-Host ("  " + [System.IO.Path]::GetFileName($p.File) + ":" + $p.Line + " — $" + $p.Name + " (" + $p.Kind + ")") -ForegroundColor Red
    Write-Host ("      " + $p.Text) -ForegroundColor DarkGray
}
Write-Host ("النتيجة: " + $problems.Count + " إسناد لمتغير محجوز.") -ForegroundColor Red
exit 1
