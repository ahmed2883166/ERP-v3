<#
.SYNOPSIS
    يجمّع حزمة العميل النهائية: الخلفية المترجمة + الواجهة المبنية، بلا أي سورس وبلا أي سر.

.DESCRIPTION
    ينتج مجلدًا جاهزًا للنقل إلى جهاز العميل:

        ERP-v3\
          تشغيل البرنامج.cmd      ← دوسة واحدة
          إيقاف البرنامج.cmd
          launcher.ps1            منطق التشغيل (رسائل عربي)
          launcher.json           إعدادات التشغيل (اسم الملف التنفيذي، المنفذ، الأوامر)
          اقرأني.txt
          VERSION.txt
          manifest.txt            بصمة كل ملف في الحزمة (للمراجعة)
          app\                    الخلفية المترجمة (executable + مكتباته)
          web\                    الواجهة المبنية (frontend\dist)
          static\                 ملفات Django الثابتة (بعد collectstatic)
          config\.env.example     الأسرار تُضاف عند العميل فقط
          license\                ملف الترخيص (يُحط عند التسليم)
          backups\ data\ logs\    مجلدات عمل فارغة

    لا يعلن النجاح قبل أن يشغّل verify-package.ps1 على الناتج.

.PARAMETER BuildDir
    مجلد مخرج بناء Nuitka (اللي فيه الملف التنفيذي ومكتباته).

.PARAMETER FrontendDir
    مجلد الواجهة المبنية. الافتراضي frontend\dist.

.PARAMETER StaticDir
    مخرج collectstatic. الافتراضي backend\staticfiles.

.PARAMETER OutDir
    مجلد الحزمة الناتج. الافتراضي dist-package\ERP-v3.

.PARAMETER ExeName
    اسم الملف التنفيذي لو مجلد البناء فيه أكتر من واحد.

.PARAMETER Force
    يمسح مجلد الحزمة القديم ويعيد البناء.

.PARAMETER Zip
    ينتج ملف مضغوط جاهز للنقل بجوار المجلد.

.EXAMPLE
    .\build-package.ps1 -BuildDir ..\..\build\erp-v3.dist -Zip
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BuildDir,
    [string]$FrontendDir = "frontend\dist",
    [string]$StaticDir = "backend\staticfiles",
    [string]$OutDir = "dist-package\ERP-v3",
    [string]$ExeName = "",
    [switch]$Force,
    [switch]$Zip
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path

function Resolve-InputPath {
    param([string]$Path)
    if ([System.IO.Path]::IsPathRooted($Path)) { return $Path }
    return (Join-Path $RepoRoot $Path)
}

function Write-Step { param([string]$Text) Write-Host ""; Write-Host ("== " + $Text) -ForegroundColor Cyan }
function Write-Ok { param([string]$Text) Write-Host ("   [تم] " + $Text) -ForegroundColor Green }
function Write-Warn { param([string]$Text) Write-Host ("   [تنبيه] " + $Text) -ForegroundColor Yellow }
function Stop-Build { param([string]$Text) Write-Host ""; Write-Host ("[خطأ] " + $Text) -ForegroundColor Red; exit 1 }

# امتدادات ومجلدات ممنوعة في الحزمة - أي واحد منها في الناتج يعني سورس أو أداة
# بناء اتدلّعت للعميل، والحزمة كلها مرفوضة.
$ForbiddenExt = @(
    ".py", ".pyi", ".pyw", ".pyx", ".pxd", ".pyc",
    ".ts", ".tsx", ".jsx", ".map",
    ".c", ".h", ".cpp", ".hpp",
    ".ipynb", ".patch", ".diff", ".spec", ".pdb",
    ".md", ".rst", ".toml", ".cfg", ".lock", ".ini",
    ".sh", ".gitignore", ".gitattributes"
)
$ForbiddenDirs = @(".git", "__pycache__", "node_modules", ".venv", "venv", ".github", "src", "tests", "test", "docs")

# ============================ 0) فحص المدخلات ============================
Write-Step "0/6 فحص المدخلات"

$BuildDir = (Resolve-InputPath $BuildDir)
if (-not (Test-Path -LiteralPath $BuildDir -PathType Container)) { Stop-Build ("مجلد البناء مش موجود: " + $BuildDir) }
$exes = @(Get-ChildItem -LiteralPath $BuildDir -Filter *.exe -File -ErrorAction SilentlyContinue)
if ($exes.Count -eq 0) {
    Stop-Build "مفيش أي ملف .exe في مجلد البناء - ابنِ الخلفية بـNuitka الأول (انظر README-AR.md)."
}
if (-not $ExeName) {
    $preferred = @($exes | Where-Object { $_.Name -eq "erp-backend.exe" })
    if ($preferred.Count -eq 1) {
        $ExeName = $preferred[0].Name
    } elseif ($exes.Count -gt 1) {
        Stop-Build ("فيه أكتر من ملف تنفيذي: " + (($exes | ForEach-Object Name) -join ", ") + " - حدّد واحد بـ-ExeName.")
    } else {
        $ExeName = $exes[0].Name
    }
}
if (-not (Test-Path -LiteralPath (Join-Path $BuildDir $ExeName))) { Stop-Build ("الملف التنفيذي " + $ExeName + " مش موجود في مجلد البناء.") }
Write-Ok ("الملف التنفيذي: " + $ExeName)

$FrontendDir = (Resolve-InputPath $FrontendDir)
if (-not (Test-Path -LiteralPath (Join-Path $FrontendDir "index.html"))) {
    Stop-Build ("الواجهة المبنية مش موجودة (" + $FrontendDir + "\index.html). شغّل npm run build في frontend الأول.")
}
Write-Ok "الواجهة المبنية موجودة"

$StaticDir = (Resolve-InputPath $StaticDir)
$hasStatic = Test-Path -LiteralPath $StaticDir -PathType Container
if (-not $hasStatic) {
    Write-Warn "مفيش static - شغّل python manage.py collectstatic قبل التغليف، وإلا صفحات الإدارة هتطلع بلا تنسيق."
}

$OutDir = (Resolve-InputPath $OutDir)
if (Test-Path -LiteralPath $OutDir) {
    if (-not $Force) { Stop-Build ("المجلد " + $OutDir + " موجود بالفعل. استخدم -Force لمسحه وإعادة البناء.") }
    Remove-Item -LiteralPath $OutDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Copy-Tree {
    param([string]$Source, [string]$Destination, [string]$Label)
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    & robocopy $Source $Destination /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 /XD $ForbiddenDirs | Out-Null
    $code = $LASTEXITCODE
    if ($code -ge 8) { Stop-Build ("فشل نسخ " + $Label + " (robocopy " + $code + ").") }
    Write-Ok ($Label + " → " + $Destination)
}

# ============================ 1) الخلفية المترجمة ============================
Write-Step "1/6 نسخ الخلفية المترجمة"
Copy-Tree -Source $BuildDir -Destination (Join-Path $OutDir "app") -Label "الخلفية"

# ============================ 2) الواجهة ============================
Write-Step "2/6 نسخ الواجهة المبنية"
Copy-Tree -Source $FrontendDir -Destination (Join-Path $OutDir "web") -Label "الواجهة"

# ============================ 3) الملفات الثابتة ============================
if ($hasStatic) {
    Write-Step "3/6 نسخ ملفات Django الثابتة"
    Copy-Tree -Source $StaticDir -Destination (Join-Path $OutDir "static") -Label "الثابت"
} else {
    Write-Step "3/6 الملفات الثابتة - متخطاة"
}

# ============================ 4) ملفات التشغيل ============================
Write-Step "4/6 ملفات التشغيل والمجلدات"
$templates = Join-Path $ScriptDir "templates"
foreach ($name in @("launcher.ps1", "تشغيل البرنامج.cmd", "إيقاف البرنامج.cmd", "اقرأني.txt")) {
    $source = Join-Path $templates $name
    if (-not (Test-Path -LiteralPath $source)) { Stop-Build ("قالب ناقص في tools\dist\templates: " + $name) }
    Copy-Item -LiteralPath $source -Destination (Join-Path $OutDir $name) -Force
}
$configDir = Join-Path $OutDir "config"
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
Copy-Item -LiteralPath (Join-Path $templates "env.example") -Destination (Join-Path $configDir ".env.example") -Force
foreach ($folder in @("license", "backups", "data\media", "logs")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $OutDir $folder) | Out-Null
}
Write-Ok "ملفات التشغيل + المجلدات الفارغة"

# ============================ 5) إعدادات التشغيل ============================
Write-Step "5/6 إعدادات التشغيل + نسخة البرنامج"
$launcher = [ordered]@{
    exe            = $ExeName
    port           = 8000
    serve_args     = @("serve", "--host", "0.0.0.0", "--port", "{port}")
    migrate_args   = @("migrate", "--noinput")
    run_migrations = $true
    license_check  = $true
    open_browser   = $true
    title          = "ERP-v3"
}
$launcher | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $OutDir "launcher.json") -Encoding UTF8

$commit = "unknown"
try { $commit = (& git -C $RepoRoot rev-parse --short HEAD 2>$null) } catch { }
if (-not $commit) { $commit = "unknown" }
$versionLines = @(
    "ERP-v3 - حزمة العميل",
    ("تاريخ التجميع: " + (Get-Date -Format "yyyy-MM-dd HH:mm")),
    ("كوميت الكود: " + $commit),
    ("الملف التنفيذي: " + $ExeName),
    ("ملفات الواجهة: " + (@(Get-ChildItem -LiteralPath (Join-Path $OutDir "web") -Recurse -File).Count)),
    "لا تحتوي هذه الحزمة على أي ملف سورس - ولا تُضاف إليه."
)
$versionLines | Set-Content -LiteralPath (Join-Path $OutDir "VERSION.txt") -Encoding UTF8
Write-Ok ("launcher.json + VERSION.txt (كوميت " + $commit + ")")

# ============================ 6) تنظيف + فحص + بصمة ============================
Write-Step "6/6 تنظيف نهائي + فحص الحزمة"
$removed = 0
Get-ChildItem -LiteralPath $OutDir -Recurse -File -Force | Where-Object {
    $ForbiddenExt -contains $_.Extension.ToLower()
} | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; $removed++ }

Get-ChildItem -LiteralPath $OutDir -Recurse -Directory -Force | Sort-Object { $_.FullName.Length } -Descending | Where-Object {
    $ForbiddenDirs -contains $_.Name.ToLower()
} | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force; $removed++ }

Get-ChildItem -LiteralPath $OutDir -Recurse -File -Force -Filter ".env" | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; $removed++ }
Write-Ok ("اتشال " + $removed + " عنصر ممنوع من الناتج")

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ScriptDir "verify-package.ps1") -Path $OutDir
$verifyCode = $LASTEXITCODE
if ($verifyCode -ne 0) { Stop-Build "فحص الحزمة فشل - امسح المخالفات اللي فوق وأعد التجميع." }

$files = @(Get-ChildItem -LiteralPath $OutDir -Recurse -File -Force | Sort-Object FullName)
$manifest = foreach ($file in $files) {
    $relative = $file.FullName.Substring($OutDir.Length).TrimStart("\")
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
    ("{0}  {1,12}  {2}" -f $hash, $file.Length, $relative)
}
$manifest | Set-Content -LiteralPath (Join-Path $OutDir "manifest.txt") -Encoding UTF8

$totalMb = [math]::Round((($files | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "الحزمة جاهزة: $OutDir" -ForegroundColor Green
Write-Host ("  عدد الملفات: " + $files.Count + " - الحجم: " + $totalMb + " ميجا")
Write-Host ("  الملف التنفيذي: " + $ExeName)
Write-Host ""

if ($Zip) {
    $zipPath = $OutDir.TrimEnd("\") + ".zip"
    if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
    Compress-Archive -Path (Join-Path $OutDir "*") -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host ("الملف المضغوط: " + $zipPath) -ForegroundColor Green
}

Write-Host "قبل التسليم: امشِ على CHECKLIST-AR.md، وحط ملف الترخيص في مجلد license." -ForegroundColor Yellow
exit 0
