#requires -Version 5.1
<#
  فحص بوابة الواجهة في مسار التحديث: هل نحتاج بناء (وبالتالي Node) أم الحزمة
  جاية بواجهة مبنية؟ وحد Node يُقرأ من engines في frontend\package.json.
  الموضوع ده كان بيوقف تحديث المالك في آخر خطوة بعد ما ياخد نسخة ويعمل migrate.

  الاستخدام:  powershell -NoProfile -File tests\Test-UpdateFrontendGate.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"
. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-Backup.ps1")
. (Join-Path $Root "lib\Admrail-Server.ps1")
. (Join-Path $Root "lib\Admrail-Installers.ps1")
. (Join-Path $Root "lib\Admrail-Upgrade.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        if ((& $Condition) -eq $true) {
            Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green
        } else {
            $script:Failures++
            Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red
        }
    } catch {
        $script:Failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("frontend-gate-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null

function New-FakeSourcePackage {
    <# حزمة بشكل المصدر: backend\manage.py + frontend\package.json، واختياريًا dist #>
    param([string]$Path, [string]$NodeRange = "", [switch]$WithDist)
    New-Item -ItemType Directory -Force -Path (Join-Path $Path "backend") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $Path "frontend") | Out-Null
    Set-Content -LiteralPath (Join-Path $Path "backend\manage.py") -Value "# manage" -Encoding UTF8
    $engines = if ($NodeRange) { '"engines": { "node": "' + $NodeRange + '" },' } else { "" }
    Set-Content -LiteralPath (Join-Path $Path "frontend\package.json") -Value ('{ ' + $engines + ' "name": "frontend", "scripts": { "build": "vite build" } }') -Encoding UTF8
    if ($WithDist) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Path "frontend\dist") | Out-Null
        Set-Content -LiteralPath (Join-Path $Path "frontend\dist\index.html") -Value "<html></html>" -Encoding UTF8
    }
    return $Path
}

try {
    Write-Host ""
    Write-Host "1) حد Node من engines في frontend\package.json"
    Check "مدى vite 8 (^20.19.0 || >=22.12.0) => 20.19.0" {
        (Get-FrontendNodeMinimum -Range "^20.19.0 || >=22.12.0") -eq "20.19.0"
    }
    Check ">=18 => 18.0.0" { (Get-FrontendNodeMinimum -Range ">=18") -eq "18.0.0" }
    Check ">=22.12.0 => 22.12.0" { (Get-FrontendNodeMinimum -Range ">=22.12.0") -eq "22.12.0" }
    Check "نص غير مفهوم => الحد الافتراضي" { (Get-FrontendNodeMinimum -Range "latest") -eq $script:MinimumNodeVersion }
    Check "مفيش مدى => الحد الافتراضي" { (Get-FrontendNodeMinimum) -eq $script:MinimumNodeVersion }
    $withEngines = New-FakeSourcePackage -Path (Join-Path $tempRoot "pkg-engines") -NodeRange "^20.19.0 || >=22.12.0"
    Check "يُقرأ من الملف نفسه" { (Get-FrontendNodeMinimum -PackageRoot $withEngines) -eq "20.19.0" }

    Write-Host ""
    Write-Host "2) رسالة Node تقول المطلوب والموجود"
    $fakeOld = [pscustomobject]@{ Found = $true; Version = "v18.20.4"; NpmPath = ""; NodePath = ""; Root = "" }
    $fakeNone = [pscustomobject]@{ Found = $false; Version = ""; NpmPath = ""; NodePath = ""; Root = "" }
    $fakeOk = [pscustomobject]@{ Found = $true; Version = "v22.12.0"; NpmPath = ""; NodePath = ""; Root = "" }
    Check "Node 18 والواجهة عايزة 20.19: الرسالة فيها الرقمين" {
        $message = Get-NodeVersionProblem -Status $fakeOld -Minimum "20.19.0"
        ($message -match "18.20.4") -and ($message -match "20\.19")
    }
    Check "Node ناقص: الرسالة تقول المطلوب" {
        $message = Get-NodeVersionProblem -Status $fakeNone -Minimum "20.19.0"
        ($message -match "غير مثبت") -and ($message -match "20\.19")
    }
    Check "Node 22.12 يعدّي بلا رسالة" { $null -eq (Get-NodeVersionProblem -Status $fakeOk -Minimum "20.19.0") }

    Write-Host ""
    Write-Host "3) هل الحزمة فيها واجهة مبنية؟ (مجلد وZIP)"
    $withDist = New-FakeSourcePackage -Path (Join-Path $tempRoot "pkg-dist") -NodeRange "^20.19.0 || >=22.12.0" -WithDist
    $withoutDist = New-FakeSourcePackage -Path (Join-Path $tempRoot "pkg-nodist") -NodeRange "^20.19.0 || >=22.12.0"
    Check "مجلد فيه dist: HasBuiltDist" { (Get-ErpPackageFrontendInfo -Path $withDist).HasBuiltDist -eq $true }
    Check "مجلد فيه dist: مفيش حاجة لبناء" {
        $info = Get-ErpPackageFrontendInfo -Path $withDist
        ($info.HasPackageJson -eq $true) -and ($info.HasBuiltDist -eq $true) -and ($info.Unknown -eq $false)
    }
    Check "مجلد بلا dist: محتاج بناء" {
        $info = Get-ErpPackageFrontendInfo -Path $withoutDist
        ($info.HasPackageJson -eq $true) -and ($info.HasBuiltDist -eq $false)
    }
    Check "مجلد غلاف (ERP-v3-main) يتخطى" {
        $wrapper = Join-Path $tempRoot "wrapper"
        New-Item -ItemType Directory -Force -Path $wrapper | Out-Null
        $inner = New-FakeSourcePackage -Path (Join-Path $wrapper "ERP-v3-main") -WithDist
        $info = Get-ErpPackageFrontendInfo -Path $wrapper
        ($info.HasBuiltDist -eq $true) -and ($info.HasPackageJson -eq $true)
    }
    $zipWithDist = Join-Path $tempRoot "with-dist.zip"
    Compress-Archive -Path (Join-Path $withDist "*") -DestinationPath $zipWithDist -Force
    $zipWithoutDist = Join-Path $tempRoot "without-dist.zip"
    Compress-Archive -Path (Join-Path $withoutDist "*") -DestinationPath $zipWithoutDist -Force
    Check "ZIP فيه dist: HasBuiltDist (بلا فك)" { (Get-ErpPackageFrontendInfo -Path $zipWithDist).HasBuiltDist -eq $true }
    Check "ZIP فيه dist: مدى Node اتقرأ من داخل الأرشيف" {
        (Get-ErpPackageFrontendInfo -Path $zipWithDist).NodeRange -eq "^20.19.0 || >=22.12.0"
    }
    Check "ZIP بلا dist: محتاج بناء" {
        $info = Get-ErpPackageFrontendInfo -Path $zipWithoutDist
        ($info.HasBuiltDist -eq $false) -and ($info.HasPackageJson -eq $true)
    }
    Check "مسار غير موجود: لا انفجار ولا حكم" {
        $info = Get-ErpPackageFrontendInfo -Path (Join-Path $tempRoot "missing-package")
        ($info.HasBuiltDist -eq $false) -and ($info.HasPackageJson -eq $false)
    }

    Write-Host ""
    Write-Host "4) الواجهة القديمة ترجع مكانها لو البناء فشل"
    $install = Join-Path $tempRoot "install"
    $distPath = Join-Path (Join-Path $install "frontend") "dist"
    New-Item -ItemType Directory -Force -Path $distPath | Out-Null
    Set-Content -LiteralPath (Join-Path $distPath "index.html") -Value "<html>old</html>" -Encoding UTF8
    $hold = Join-Path $tempRoot "hold"
    Move-Item -LiteralPath $distPath -Destination $hold -Force
    Check "الحفظ الجانبي: الواجهة اتحركت فعلًا" { -not (Test-Path -LiteralPath $distPath) }
    Check "الإرجاع ينجح ويرجّع index.html" { (Restore-HeldFrontend -Hold $hold -DistPath $distPath) -eq $true }
    Check "الواجهة القديمة رجعت كما هي" {
        (Get-Content -LiteralPath (Join-Path $distPath "index.html") -Raw).Trim() -eq "<html>old</html>"
    }
    Check "إرجاع حفظ غير موجود = false بلا انفجار" {
        (Restore-HeldFrontend -Hold (Join-Path $tempRoot "no-hold") -DistPath $distPath) -eq $false
    }
    Check "إرجاع يستبدل dist ناقص/جزئي من بناء فاشل" {
        $hold2 = Join-Path $tempRoot "hold2"
        New-Item -ItemType Directory -Force -Path $hold2 | Out-Null
        Set-Content -LiteralPath (Join-Path $hold2 "index.html") -Value "<html>good</html>" -Encoding UTF8
        Set-Content -LiteralPath (Join-Path $distPath "index.html") -Value "<html>partial</html>" -Encoding UTF8
        (Restore-HeldFrontend -Hold $hold2 -DistPath $distPath) -eq $true -and
        ((Get-Content -LiteralPath (Join-Path $distPath "index.html") -Raw).Trim() -eq "<html>good</html>")
    }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host ("فشل " + $script:Failures + " من " + $script:Checks + " فحصًا.") -ForegroundColor Red
    exit 1
}
Write-Host ("نجح كل الفحوص: " + $script:Checks + ".") -ForegroundColor Green
exit 0
