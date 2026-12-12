<#
.SYNOPSIS
    يفحص حزمة العميل: مفيش سورس، مفيش أسرار، ومفيش بيانات من جهازك.

.DESCRIPTION
    يُشغَّل تلقائيًا في آخر build-package.ps1، وينفع يتشغّل لوحده على أي مجلد
    قبل التسليم:

        .\verify-package.ps1 -Path D:\delivery\ERP-v3

    يرجّع 0 لو الحزمة سليمة، و1 لو فيه أي مخالفة.

.PARAMETER Path
    جذر حزمة العميل.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Path
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$problems = New-Object System.Collections.Generic.List[string]

function Add-Problem { param([string]$Text) $problems.Add($Text); Write-Host ("   [مخالفة] " + $Text) -ForegroundColor Red }
function Write-Ok { param([string]$Text) Write-Host ("   [سليم] " + $Text) -ForegroundColor Green }
function Write-Note { param([string]$Text) Write-Host ("   [تنبيه] " + $Text) -ForegroundColor Yellow }

if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
    Write-Host ("[خطأ] المجلد مش موجود: " + $Path) -ForegroundColor Red
    exit 1
}
$root = (Resolve-Path -LiteralPath $Path).Path
Write-Host ""
Write-Host ("== فحص الحزمة: " + $root) -ForegroundColor Cyan

function Get-Relative { param([string]$FullName) return $FullName.Substring($root.Length).TrimStart("\") }

# ---------- 1) لا ملفات سورس ----------
$sourceExt = @(".py", ".pyi", ".pyw", ".pyx", ".pxd", ".ts", ".tsx", ".jsx", ".map", ".c", ".h", ".cpp", ".hpp", ".ipynb", ".patch", ".diff", ".spec", ".pdb")
$hits = @(Get-ChildItem -LiteralPath $root -Recurse -File -Force | Where-Object { $sourceExt -contains $_.Extension.ToLower() })
if ($hits.Count -gt 0) { foreach ($hit in $hits) { Add-Problem ("ملف سورس: " + (Get-Relative $hit.FullName)) } }
else { Write-Ok "مفيش أي ملف سورس (.py/.ts/.tsx/.map/...)" }

# ---------- 2) لا مجلدات بناء أو مستودع ----------
$badDirs = @(".git", "__pycache__", "node_modules", ".venv", "venv", ".github", ".mypy_cache", ".ruff_cache", ".pytest_cache")
$dirHits = @(Get-ChildItem -LiteralPath $root -Recurse -Directory -Force | Where-Object { $badDirs -contains $_.Name.ToLower() })
if ($dirHits.Count -gt 0) { foreach ($hit in $dirHits) { Add-Problem ("مجلد ممنوع: " + (Get-Relative $hit.FullName)) } }
else { Write-Ok "مفيش مجلدات بناء أو مستودع" }

# ---------- 3) لا .env ولا أسرار ----------
$envFile = Join-Path $root "config\.env"
if (Test-Path -LiteralPath $envFile) {
    Add-Problem "config\.env موجود في الحزمة - فيه أسرار جهازك. امسحه قبل التسليم (بيتولد عند العميل أول تشغيل)."
}
$exampleFile = Join-Path $root "config\.env.example"
if (-not (Test-Path -LiteralPath $exampleFile)) { Add-Problem "config\.env.example مش موجود - العميل مش هيعرف يظبط الإعدادات." }
else { Write-Ok "config\.env.example موجود" }

$secretPatterns = @(
    @{ Name = "رمز GitHub"; Regex = "gh[pousr]_[A-Za-z0-9]{20,}" },
    @{ Name = "مفتاح AWS"; Regex = "AKIA[0-9A-Z]{16}" },
    @{ Name = "مفتاح خاص"; Regex = "BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY" },
    @{ Name = "SECRET_KEY حقيقي"; Regex = "SECRET_KEY[ \t]*=[ \t]*(?!change-me|dev-only|)[A-Za-z0-9_\-]{24,}" },
    @{ Name = "كلمة سر قاعدة بيانات"; Regex = "postgres(?:ql)?://[^:\s/]+:(?!PASSWORD|password|erp-secret|change-me)[^@\s]{6,}@" },
    @{ Name = "كلمة سر SMTP"; Regex = "EMAIL_HOST_PASSWORD[ \t]*=[ \t]*[^\s#]{6,}" }
)
$textExt = @(".txt", ".json", ".ps1", ".cmd", ".bat", ".ini", ".cfg", ".yml", ".yaml", ".xml", ".html", ".js", ".css")
$textFiles = @(Get-ChildItem -LiteralPath $root -Recurse -File -Force | Where-Object {
    $_.Length -lt 2097152 -and ($textExt -contains $_.Extension.ToLower() -or $_.Name -like ".env*")
})
$secretHits = 0
foreach ($file in $textFiles) {
    $content = Get-Content -LiteralPath $file.FullName -Raw -ErrorAction SilentlyContinue
    if (-not $content) { continue }
    foreach ($pattern in $secretPatterns) {
        if ($content -match $pattern.Regex) {
            Add-Problem ("ممكن يكون فيه سر (" + $pattern.Name + "): " + (Get-Relative $file.FullName))
            $secretHits++
        }
    }
}
if ($secretHits -eq 0) { Write-Ok "مفيش أنماط أسرار في الملفات النصية" }

# ---------- 4) ملفات التشغيل ----------
foreach ($required in @("launcher.ps1", "تشغيل البرنامج.cmd", "إيقاف البرنامج.cmd", "launcher.json", "اقرأني.txt")) {
    if (-not (Test-Path -LiteralPath (Join-Path $root $required))) { Add-Problem ("ملف ناقص: " + $required) }
}

# ---------- 5) الملف التنفيذي مطابق للإعدادات ----------
$configPath = Join-Path $root "launcher.json"
if (Test-Path -LiteralPath $configPath) {
    try {
        $config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $config.exe) {
            Add-Problem "launcher.json مفيهوش اسم الملف التنفيذي (exe)."
        } elseif (-not (Test-Path -LiteralPath (Join-Path $root ("app\" + $config.exe)))) {
            Add-Problem ("الملف التنفيذي " + $config.exe + " مش موجود في app\.")
        } else {
            Write-Ok ("الملف التنفيذي موجود: " + $config.exe)
        }
    } catch {
        Add-Problem "launcher.json مش JSON صالح."
    }
}

# ---------- 6) الواجهة المبنية ----------
if (-not (Test-Path -LiteralPath (Join-Path $root "web\index.html"))) { Add-Problem "web\index.html مش موجود - الواجهة مش مبنية." }
elseif (-not (Test-Path -LiteralPath (Join-Path $root "web\assets"))) { Add-Problem "web\assets مش موجود - حزمة الأصول ناقصة." }
else { Write-Ok "الواجهة المبنية وأصولها موجودة" }

# ---------- 7) الحزمة تتسلم فاضية من بياناتك ----------
foreach ($folder in @("backups", "logs", "data\media")) {
    $target = Join-Path $root $folder
    if (-not (Test-Path -LiteralPath $target)) { Add-Problem ("مجلد ناقص: " + $folder) ; continue }
    $leftovers = @(Get-ChildItem -LiteralPath $target -Recurse -File -Force -ErrorAction SilentlyContinue)
    if ($leftovers.Count -gt 0) {
        Add-Problem ("مجلد " + $folder + " فيه ملفات من تشغيلك - لازم يتسلم فاضي: " + (($leftovers | Select-Object -First 5 | ForEach-Object Name) -join ", "))
    }
}
if (Test-Path -LiteralPath (Join-Path $root "data\server.pid")) { Add-Problem "data\server.pid موجود - البرنامج كان شغّال وقت التجميع." }

$licenseFiles = @(Get-ChildItem -LiteralPath (Join-Path $root "license") -Recurse -File -Force -ErrorAction SilentlyContinue)
if ($licenseFiles.Count -eq 0) { Write-Note "مجلد license فاضي - لازم تحط ملف ترخيص العميل قبل التسليم (أو تخلي license_check=false في launcher.json للاختبار)." }

# ---------- الملخص ----------
Write-Host ""
if ($problems.Count -eq 0) {
    Write-Host "الحزمة سليمة: مفيش سورس، مفيش أسرار، مفيش بيانات." -ForegroundColor Green
    exit 0
}
Write-Host ("فيه " + $problems.Count + " مخالفة - لازم تتمسح قبل التسليم.") -ForegroundColor Red
exit 1
