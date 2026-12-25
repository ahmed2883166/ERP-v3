#requires -Version 5.1
# ============================================================================
# اختبارات بوابة الواجهة: Node القديم يتوقف برسالة دقيقة، وdist الجاهز يتخطى
# البناء كله بلا Node ولا npm. تعمل على PS 5.1 (ويندوز) وPS 7 (لينكس).
#   powershell -ExecutionPolicy Bypass -File tests\Test-FrontendGate.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Setup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")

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
        Write-Host ("  [فشل]  " + $Name + " — " + $_.Exception.Message) -ForegroundColor Red
    }
}

Write-Host "`n== حد أدنى إصدار Node =="
Check "الحد الأدنى 20.19.0 (vite 8)" { $script:MinimumNodeVersion -eq "20.19.0" }

Write-Host "`n== رسالة Node القديم =="
$oldNode = [pscustomobject]@{ Found = $true; Version = "17.9.0"; NpmPath = "" }
$oldProblem = Get-NodeVersionProblem -Status $oldNode
Check "Node 17.9.0 يُرفض" { -not [string]::IsNullOrEmpty($oldProblem) }
Check "الرسالة تذكر الإصدار بالظبط" { $oldProblem -like "*Node قديم (17.9.0)*" }
Check "الرسالة تذكر المطلوب" { ($oldProblem -match "20\.19") -and ($oldProblem -like "*أو أحدث*") }

Write-Host "`n== Node حديث =="
Check "Node 18.0.0 مرفوض (أقدم من اللي vite 8 يطلبه)" { -not [string]::IsNullOrEmpty((Get-NodeVersionProblem -Status ([pscustomobject]@{ Found = $true; Version = "18.0.0"; NpmPath = "" }))) }
Check "Node 20.11.1 مرفوض (أقدم من 20.19)" { -not [string]::IsNullOrEmpty((Get-NodeVersionProblem -Status ([pscustomobject]@{ Found = $true; Version = "20.11.1"; NpmPath = "" }))) }
Check "Node 20.19.0 مقبول" { $null -eq (Get-NodeVersionProblem -Status ([pscustomobject]@{ Found = $true; Version = "20.19.0"; NpmPath = "" })) }
Check "Node 22.12.0 مقبول" { $null -eq (Get-NodeVersionProblem -Status ([pscustomobject]@{ Found = $true; Version = "v22.12.0"; NpmPath = "" })) }

Write-Host "`n== Node غير مثبت =="
$missing = Get-NodeVersionProblem -Status ([pscustomobject]@{ Found = $false; Version = ""; NpmPath = "" })
Check "الرسالة صريحة: غير مثبت" { $missing -like "*Node.js غير مثبت*" }

Write-Host "`n== dist الجاهز يتخطى البناء (فحص نصي للترتيب) =="
$server = Get-Content -LiteralPath (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1") -Raw -Encoding UTF8
$buildStart = $server.IndexOf("function Build-ErpFrontend")
$buildBody = $server.Substring($buildStart, [Math]::Min(2000, $server.Length - $buildStart))
$skipIndex = $buildBody.IndexOf("تخطي البناء")
$npmIndex = $buildBody.IndexOf("Get-ErpNpmPath")
Check "Build-ErpFrontend يفحص dist أولًا" { $skipIndex -ge 0 }
Check "التخطي يسبق أي استخدام لـnpm" { $skipIndex -ge 0 -and $npmIndex -gt $skipIndex }
Check "بوابة Node قبل npm داخل البناء" { $buildBody.IndexOf("Get-NodeVersionProblem") -lt $npmIndex }

$installers = Get-Content -LiteralPath (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1") -Raw -Encoding UTF8
Check "الإعداد بضغطة واحدة يقول: الواجهة موجودة — تخطي البناء" { $installers -like "*الواجهة موجودة — تخطي البناء*" }
Check "الإعداد بضغطة واحدة يتوقف قبل بناء Node قديم" { $installers -like "*Get-NodeVersionProblem*" -and $installers -like "*البناء لم يُحاول*" -eq $false -or $installers -like "*حدّثه من زر*" }

$setup = Get-Content -LiteralPath (Join-Path $ToolkitRoot "lib\Admrail-Setup.ps1") -Raw -Encoding UTF8
Check "تقرير الفحص يقول: Node قديم (الإصدار)" { $setup -like "*Node قديم (*" }
Check "تقرير الفحص يذكر أن الواجهة موجودة — تخطي البناء" { $setup -like "*الواجهة موجودة — تخطي البناء*" }

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("النتيجة: كل الفحوص نجحت — " + $script:Checks + " فحصًا.") -ForegroundColor Green
    exit 0
}
Write-Host ("النتيجة: " + $script:Failures + " فشل من " + $script:Checks + ".") -ForegroundColor Red
exit 1
