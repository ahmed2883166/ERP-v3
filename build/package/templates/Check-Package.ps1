#requires -Version 5.1
<#
  فحص بصمة الحزمة — بلا Python وبلا إنترنت.

  الحزمة تُسلَّم بملف PACKAGE-FINGERPRINT.txt فيه بصمة SHA-256 لكل ملف. هذا
  السكربت يعيد حساب البصمة ويقارنها، فيكشف أي ملف تغيّر أو زاد أو نقص بعد
  خروج الحزمة من المورّد. لا يوجد توقيع رقمي (شهادة) بعد، فالبصمة هي ما يثبت
  أن الملفات هي نفسها التي أرسلها المورّد.

  شغّله بعد فك الضغط وقبل التثبيت. بعد التثبيت تتغيّر ملفات (‎.env، logs،
  static) فتظهر اختلافات طبيعية ليست تلاعبًا.

  الاستخدام:
    Check-Package.cmd
    powershell -NoProfile -ExecutionPolicy Bypass -File Check-Package.ps1
#>
param(
    [string]$Root = "",
    [string]$FingerprintFile = ""
)

$ErrorActionPreference = "Stop"

try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
} catch { }

if ([string]::IsNullOrWhiteSpace($Root)) {
    if ($PSScriptRoot) { $Root = $PSScriptRoot } else { $Root = (Get-Location).Path }
}
$Root = (Resolve-Path -LiteralPath $Root).Path
if ([string]::IsNullOrWhiteSpace($FingerprintFile)) { $FingerprintFile = Join-Path $Root "PACKAGE-FINGERPRINT.txt" }

Write-Host ""
Write-Host "فحص بصمة الحزمة" -ForegroundColor Cyan
Write-Host ("المجلد: " + $Root) -ForegroundColor DarkGray
Write-Host ""

if (-not (Test-Path -LiteralPath $FingerprintFile -PathType Leaf)) {
    Write-Host "لا يوجد ملف بصمة في هذا المجلد (PACKAGE-FINGERPRINT.txt)." -ForegroundColor Yellow
    Write-Host "الحزمة بلا بصمة: اطلبها من المورّد بدل تخمين سلامة الملفات." -ForegroundColor Yellow
    exit 2
}

$expected = @{}
foreach ($line in (Get-Content -LiteralPath $FingerprintFile -Encoding UTF8)) {
    $text = $line.Trim()
    if (-not $text -or $text.StartsWith("#")) { continue }
    $match = [regex]::Match($text, '^([0-9a-fA-F]{64})\s+(.+)$')
    if ($match.Success) {
        $expected[$match.Groups[2].Value.Trim()] = $match.Groups[1].Value.ToLower()
    }
}
if ($expected.Count -eq 0) {
    Write-Host "ملف البصمة غير مقروء أو فارغ." -ForegroundColor Red
    exit 2
}

$missing = @()
$changed = @()
$extra = @()
$seen = @{}

$files = Get-ChildItem -LiteralPath $Root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -ne (Resolve-Path -LiteralPath $FingerprintFile).Path }

foreach ($file in $files) {
    $relative = $file.FullName.Substring($Root.Length).TrimStart('\', '/') -replace '\\', '/'
    $seen[$relative] = $true
    if (-not $expected.ContainsKey($relative)) { $extra += $relative; continue }
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $expected[$relative]) { $changed += $relative }
}

foreach ($relative in $expected.Keys) {
    if (-not $seen.ContainsKey($relative)) { $missing += $relative }
}

if (-not $missing -and -not $changed -and -not $extra) {
    Write-Host ("مطابقة تامة: " + $expected.Count + " ملفًا كلها كما أرسلها المورّد.") -ForegroundColor Green
    Write-Host ""
    exit 0
}

Write-Host ("اختلافات: " + ($missing.Count + $changed.Count + $extra.Count) + " ملفًا") -ForegroundColor Red
foreach ($relative in ($changed | Sort-Object)) { Write-Host ("  تغيّر بعد البصمة: " + $relative) -ForegroundColor Red }
foreach ($relative in ($missing | Sort-Object)) { Write-Host ("  مفقود: " + $relative) -ForegroundColor Red }
foreach ($relative in ($extra | Sort-Object)) { Write-Host ("  ملف غير موجود في البصمة: " + $relative) -ForegroundColor Yellow }
Write-Host ""
Write-Host "لو هذا بعد التثبيت، فالاختلاف طبيعي: .env و logs و static تتغيّر بالتشغيل." -ForegroundColor DarkGray
Write-Host "ولو هذا قبل التثبيت، فلا تثبّت هذه الحزمة: اطلب نسخة جديدة من المورّد." -ForegroundColor Yellow
Write-Host ""
exit 1
