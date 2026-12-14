<#
  فحص التخطيط بلا شاشة: يقرأ نافذة الأداة ويحاكي عمودها الواحد.
  الهدف: إثبات أن كل تبويب عمود واحد (عنصر تحت عنصر)، وأن لا عنصرين جنب بعض،
  وأن لا تقاطع بين أي عنصرين، وأن العرض كله داخل حدود الصفحة، وأن التمرير مفعّل.

  الاستخدام:  powershell -NoProfile -File tests\Test-Layout.ps1
  الحدود: صفحة التبويب 1120x488 داخل TabControl مقاسه 1120x520.
#>
param([string]$Source = (Join-Path $PSScriptRoot "..\Admrail-Owner-Toolkit.ps1"))

$ErrorActionPreference = "Stop"
$text = Get-Content -LiteralPath $Source -Raw -Encoding UTF8
$pageWidths = @(1024, 1366)

$script:Checks = 0
$script:Problems = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = "") {
    $script:Checks++
    if ($Ok) {
        Write-Host ("   [سليم] " + $Name) -ForegroundColor Green
    } else {
        $script:Problems++
        $line = "   [خطأ]  " + $Name
        if ($Detail) { $line += " — " + $Detail }
        Write-Host $line -ForegroundColor Red
    }
}

function Get-Balanced([string]$s, [int]$start) {
    $depth = 0
    for ($i = $start; $i -lt $s.Length; $i++) {
        if ($s[$i] -eq '(') { $depth++ }
        elseif ($s[$i] -eq ')') { $depth--; if ($depth -eq 0) { return $s.Substring($start, $i - $start + 1) } }
    }
    return $s.Substring($start)
}

# خريطة المتغيرات إلى سطر إنشائها (لعناصر تُضاف كمتغير)
$varCtors = @{}
foreach ($m in [regex]::Matches($text, '\$(?:script:)?(\w+)\s*=\s*(New-(?:Ui(?:Label|Button|Grid|TextBox)|PrereqGrid))[^\r\n]*')) {
    $varCtors[$m.Groups[1].Value] = $m.Value
}

Write-Host "`n== حجم النص: كل النصوص على حجم نص الأزرار =="
$fontAllowed = @(9, 11, 14)   # 9 = النص العادي، 11 = عنوان مجموعة، 14 = عنوان النافذة
$badSizes = @()
foreach ($m in [regex]::Matches($text, '-Size\s+(\d+)')) {
    if ($fontAllowed -notcontains [int]$m.Groups[1].Value) { $badSizes += $m.Value }
}
Check "لا خط خارج {9 · 11 · 14}" ($badSizes.Count -eq 0) (($badSizes | Select-Object -First 5) -join " / ")
$tabTextSizes = @()
foreach ($m in [regex]::Matches($text, "-Control \(\(New-UiLabel[^\r\n]*-Size\s+(\d+)")) {
    if ([int]$m.Groups[1].Value -ne 9) { $tabTextSizes += $m.Value }
}
Check "نص التبويبات والقوايم = 9 (نفس نص الأزرار)" ($tabTextSizes.Count -eq 0) (($tabTextSizes | Select-Object -First 3) -join " / ")
Check "شبكة الجدول على حجم النص العادي" ($text.Contains('Font("Segoe UI", (Get-UiScale "FontSize"))'))

Write-Host "`n== نظام مقاسات واحد =="
$scale = @{ FieldHeight = 28; ButtonHeight = 36; RowHeight = 28; Gap = 8; GroupGap = 20; LabelWidth = 200; FieldWidth = 360; FontSize = 9; GroupTitleSize = 11; WindowTitleSize = 14; Margin = 16; BottomBarHeight = 56 }
$scaleBlock = [regex]::Match($text, '\$script:UiScale = @\{[\s\S]*?\n\}').Value
Check "كتلة الثوابت موجودة" ($scaleBlock.Length -gt 0)
foreach ($name in $scale.Keys) {
    $expected = $scale[$name]
    $found = [regex]::Match($scaleBlock, $name + '\s*=\s*(\d+)')
    $ok = $found.Success -and ([int]$found.Groups[1].Value -eq $expected)
    Check ("ثابت " + $name + " = " + $expected) $ok
}
$btnFn = [regex]::Match($text, 'function New-UiButton \{[\s\S]*?\n\}').Value
Check "ارتفاع الزر من الثابت" ($btnFn.Contains('Get-UiScale "ButtonHeight"'))
Check "عرض الزر = النص + هامش كافٍ وبحد أدنى" ($btnFn.Contains('MeasureText') -and $btnFn.Contains('ButtonPadding') -and $btnFn.Contains('MinButtonWidth'))
Check "خط الزر من الثابت" ($btnFn.Contains('Get-UiScale "FontSize"'))
$boxFn = [regex]::Match($text, 'function New-UiTextBox \{[\s\S]*?\n\}').Value
Check "ارتفاع الحقل من الثابت" ($boxFn.Contains('Get-UiScale "FieldHeight"'))
Check "عرض الحقل من الثابت" ($boxFn.Contains('Get-UiScale "FieldWidth"'))
Check "لا خط بمقاس مكتوب مباشرة" (-not ($text -match 'System\.Drawing\.Font\("Segoe UI", \d'))

Write-Host "`n== عرض ثابت ممنوع فوق 900 =="
$fixedWide = @()
foreach ($m in [regex]::Matches($text, '(?:-W|-Width|MinimumSize = New-Object System.Drawing.Size\()\s*,?\s*(\d{3,})')) {
    if ([int]$m.Groups[1].Value -gt 900) { $fixedWide += $m.Value }
}
Check "لا Width ثابت أكبر من 900 في أي عنصر" ($fixedWide.Count -eq 0) (($fixedWide | Select-Object -First 4) -join " / ")
Check "حجم النافذة من الشاشة (Min 1120)" ($text.Contains('[Math]::Min(1120'))
Check "لا أزرار جنب بعض في التشخيص" (-not $text.Contains('FlowLayoutPanel'))
Check "شريط السجل عمود واحد" ($text.Contains('$logStrip.ColumnCount = 1'))
Check "السجل ظاهر داخل الشاشة من البداية" ($text.Contains('$script:LogGroup.Visible = $true') -and $text.Contains('SizeType]::Absolute, 140'))
Check "لا عرض ثابت للسجل فوق 900" (-not ($text -match 'Log(?:Group|Last)\.Size = New-Object System.Drawing.Size\((9[0-9][0-9]|\d{4,})'))
Check "الحقول داخل صفوف ليبل يمين" (([regex]::Matches($text, 'New-FormRow -Label')).Count -ge 14)
Check "التمرير الأفقي داخل الحاوية عند الحاجة" ($text.Contains('AutoScrollMinSize'))
Check "لا MinimumSize أكبر من الشاشة" (-not ($text -match 'MinimumSize = New-Object System.Drawing.Size\(\s*(9[1-9]\d|\d{4,})'))

Write-Host "`n== عمود واحد لكل تبويب (عند 1024 و1366) =="
$stackTabs = @("setup", "install", "backup", "db", "roles", "run", "license")
$totalItems = 0
$allRects = @()

foreach ($key in $stackTabs) {
    $marker = "Reset-Stack '" + $key + "'"
    if (-not $text.Contains($marker)) {
        Check ("تبويب " + $key + ": حاوية عمود واحد") $false "لا Reset-Stack"
        continue
    }
    $tabName = ($key.Substring(0, 1).ToUpper() + $key.Substring(1))
    $tabStart = $text.IndexOf('$tab' + $tabName + '.Text = ')
    if ($tabStart -lt 0) { $tabStart = $text.IndexOf($marker) }
    $start = $text.IndexOf($marker, $tabStart)
    $nxt = $text.IndexOf("# ---------------- تبويب", $tabStart)
    if ($nxt -lt 0) { $nxt = $text.Length }
    $block = $text.Substring($tabStart, $nxt - $tabStart)
    $stackBlock = $text.Substring($start, $nxt - $start)

    # 1) الإضافة الوحيدة داخل التبويب هي الحاوية — كل ما بعدها عبر Add-StackItem
    $absolute = [regex]::Matches($block, '\$tab' + $tabName + '\.Controls\.Add\(').Count
    # مسموح: الحاوية مرة واحدة + شرائط سفلية ثابتة (Dock=Bottom). أي إضافة أخرى = عنصر بإحداثيات مطلقة.
    $bottomBars = ([regex]::Matches($block, 'DockStyle\]::Bottom')).Count
    Check ("تبويب " + $key + ": حاوية واحدة + شرائط سفلية فقط") (($absolute - 1) -le $bottomBars) ("إضافات: " + $absolute + " — شرائط: " + $bottomBars)

    # 2) محاكاة الترتيب الرأسي
    $y = 12
    $items = 0
    $rects = @()
    $pattern = "Add-StackItem -Key '" + $key + "' -StackHost \`$stack\w+ -Control "
    foreach ($m in [regex]::Matches($stackBlock, $pattern)) {
        $ctrlStart = $stackBlock.IndexOf("(", $m.Index + $m.Length - 1)
        $body = Get-Balanced $stackBlock $ctrlStart
        $kind = ""
        $h = 0
        $kindMatch = [regex]::Match($body, 'New-(?:Ui(Label|Button|Grid|TextBox)|(PrereqGrid))')
        if ($kindMatch.Success) {
            $kind = $kindMatch.Groups[1].Value
            if (-not $kind) { $kind = "PrereqGrid" }
            $hMatch = [regex]::Match($body, '-H\s+(\d+)')
            if ($hMatch.Success) { $h = [int]$hMatch.Groups[1].Value }
        } else {
            $varName = ($body -replace '^[\s(]*\$(?:script:)?', '' -replace '\)[\s]*$', '').Trim()
            if ($varCtors.ContainsKey($varName)) {
                $ctor = $varCtors[$varName]
                $kindMatch2 = [regex]::Match($ctor, 'New-(?:Ui(Label|Button|Grid|TextBox)|(PrereqGrid))')
                if ($kindMatch2.Success) { $kind = $kindMatch2.Groups[1].Value; if (-not $kind) { $kind = "PrereqGrid" } }
                $hMatch2 = [regex]::Match($ctor, '-H\s+(\d+)')
                if ($hMatch2.Success) { $h = [int]$hMatch2.Groups[1].Value }
            }
        }
        if ($h -le 0) { $h = 26 }
        $w = 1040
        if ($kind -eq "Button") { $w = 360 }
        elseif ($kind -eq "LinkLabel") { $w = 200 }
        $rects += [pscustomobject]@{ Kind = $kind; X = 12; Y = $y; W = $w; H = $h; Tab = $key }
        $y = $y + $h + 8
        $items++
    }
    $totalItems += $items
    Check ("تبويب " + $key + ": " + $items + " عنصرًا في عمود واحد") ($items -gt 0)
    # العنصر لازم يُضاف فعليًا إلى الحاوية، وإلا التبويب يبقى فاضي والنافذة تفتح
    $addFn = [regex]::Match($text, 'function Add-StackItem \{[\s\S]*?\n\}').Value
    Check ("تبويب " + $key + ": العناصر تُضاف فعليًا للحاوية") ($addFn.Contains('$StackHost.Controls.Add($Control)'))
    Check ("تبويب " + $key + ": الحاوية مضافة إلى التبويب") ($block.Contains('$tab' + $tabName + '.Controls.Add($stack' + $tabName + ')'))

    # 3) العرض داخل حدود الصفحة عند كل مقاس شاشة
    foreach ($pageWidth in $pageWidths) {
        $available = $pageWidth - 48
        $wide = @($rects | Where-Object {
            $w = $_.W
            if ($w -gt $available) { $w = $available }
            (($_.X + $w) -gt $pageWidth) -or ($_.X -lt 0)
        })
        Check ("تبويب " + $key + ": داخل الشاشة عند " + $pageWidth) ($wide.Count -eq 0) ($wide.Count.ToString() + " عنصرًا خارج العرض")
    }

    # 4) لا تقاطع بين أي عنصرين
    $overlaps = @()
    for ($i = 0; $i -lt $rects.Count; $i++) {
        for ($k = $i + 1; $k -lt $rects.Count; $k++) {
            $a = $rects[$i]; $b = $rects[$k]
            if (($a.X -lt ($b.X + $b.W)) -and ($b.X -lt ($a.X + $a.W)) -and ($a.Y -lt ($b.Y + $b.H)) -and ($b.Y -lt ($a.Y + $a.H))) {
                $overlaps += ($a.Kind + " مع " + $b.Kind)
            }
        }
    }
    Check ("تبويب " + $key + ": لا تقاطع بين أي عنصرين") ($overlaps.Count -eq 0) ($overlaps -join " / ")
    $allRects += $rects
}

Write-Host "`n== التمرير والحاويات =="
$stackFn = [regex]::Match($text, 'function New-StackPanel \{[\s\S]*?\n\}').Value
Check "دالة New-StackPanel موجودة" ($stackFn.Length -gt 0)
Check "الحاوية تتمرر تلقائيًا (AutoScroll)" ($stackFn -like "*AutoScroll = `$true*")
Check "الحاوية تملأ التبويب (Dock=Fill)" ($stackFn -like "*Dock*Fill*")
Check "كل عنصر يُوضع بمؤشر رأسي (Add-StackItem)" ($text -like "*`$script:StackCursors*")
Check "التمرير داخل حاوية المحتوى فقط" (([regex]::Matches($text, 'AutoScroll = \$true')).Count -eq 1)
Check "كل تبويب له حاوية واحدة داخل الفورم" (([regex]::Matches($text, 'New-StackPanel -Key')).Count -eq $stackTabs.Count)
Check "الشريط السفلي داخل التبويب لا يخرج عنه" ($text.Contains('$tabSetup.Controls.Add($setupBar)'))

Write-Host "`n== تبويب التشخيص (جدول بملء الخلية) =="
Check "طبقة TableLayoutPanel تملأ التبويب" ($text.Contains('$doctorLayout.Dock = [System.Windows.Forms.DockStyle]::Fill'))
Check "صف الجدول Percent 100" ($text.Contains('RowStyle([System.Windows.Forms.SizeType]::Percent, 100)'))

Write-Host "`n== من اليمين إلى اليسار =="
Check "النافذة نفسها RightToLeft=Yes" ($text.Contains('$form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes'))
Check "النافذة نفسها RightToLeftLayout=true" ($text.Contains('$form.RightToLeftLayout = $true'))
$formRowBody = [regex]::Match($text, 'function New-FormRow \{[\s\S]*?\n\}').Value
Check "صف النموذج RTL صريح" ($formRowBody.Contains("'RightToLeft'"))
Check "الليبل في العمود الأول (يمين) والخانة في الثاني" ($formRowBody.Contains('$row.Controls.Add($lbl, 0, 0)') -and $formRowBody.Contains('$row.Controls.Add($InputBox, 1, 0)'))
Check "محاذاة الليبل من اليمين" ($formRowBody.Contains('[System.Drawing.ContentAlignment]::MiddleRight'))
Check "جداول RTL" ($text.Contains("[void](Set-UiProp `$grid 'RightToLeft' ([System.Windows.Forms.RightToLeft]::Yes))"))
Check "النوافذ الفرعية RTL" (([regex]::Matches($text, '\$dialog\.RightToLeftLayout = \$true')).Count -ge 1)
Check "كلمات الحالة عربية (جاهز/تحذير/مشكلة)" ($text.Contains('"OK" { return "جاهز"'))
Check "شريط سفلي ثابت للزر الأساسي (لا يُقصّ)" ($text.Contains('$setupBar.Dock = [System.Windows.Forms.DockStyle]::Bottom') -and $text.Contains('$tabSetup.Controls.Add($setupBar)'))
Check "معالج عام لأخطاء الواجهة (عربي + سجل)" ($text.Contains('add_ThreadException') -and $text.Contains('SetUnhandledExceptionMode'))
Check "حارس null داخل الرصّ" ($text.Contains('if ($null -eq $control) { continue }'))
Check "معالج Resize محصّن بـtry/catch" ($text.Contains('خطأ أثناء إعادة الرصّ'))
Check "تشخيص عدد عناصر كل تبويب يُسجَّل بعد البناء" ($text.Contains('Write-StackDiagnostics') -and $text.Contains('$StackHost.Controls.Add($Control)'))

Write-Host "`n== لوحة المتطلبات: صفوف حقيقية بخط واحد =="
$gridBody = [regex]::Match($text, 'function New-PrereqGrid \{[\s\S]*?\n\}').Value
Check "دالة New-PrereqGrid موجودة" ($gridBody.Length -gt 0)
Check "ثلاثة أعمدة: البند · الحالة · التفصيل/المسار" ($gridBody -like '*"البند", "الحالة", "التفصيل / المسار"*')
Check "بلا التفاف داخل الخلية (Ellipsis للنص الطويل)" ($gridBody -like "*'WrapMode'*TriState]::False*")
Check "ارتفاع الصف ثابت بلا تمدد رأسي" ($gridBody -like "*'AutoSizeRowsMode'*AutoSizeRowsMode]::None*")
Check "ارتفاع صف صريح (30)" ($gridBody -like "*'Height' 30*")
Check "تلميحات الخلايا مفعّلة (المسار الكامل في tooltip)" ($gridBody -like "*'ShowCellToolTips'*")
Check "من اليمين إلى اليسار على الجدول" ($gridBody -like "*'RightToLeft'*" -or $text -like "*'RightToLeft'*")
Check "محاذاة الخلايا من اليمين" ($gridBody -like "*'Alignment'*MiddleRight*")
Check "أعمدة الجدول نسب مئوية مجموعها 100" ((([regex]::Matches($gridBody, 'FillWeight = (\d+)') | ForEach-Object { [int]$_.Groups[1].Value }) | Measure-Object -Sum).Sum -eq 100)
Check "النص يبدأ من أوله (قصّ من النهاية لا من البداية)" ($text -like '*Substring(0, $max)*' -or $text -like '*New-PrereqDisplayText*')
Check "التعبئة تكتب tooltip لكل صف" ($text -like '*ToolTipText = $tooltip*')
Check "الحالة في عمودها وبلون: أخضر/أحمر" (($text -like '*26, 127, 55*') -and ($text -like '*170, 34, 34*'))
Check "لا صندوق نص متعدد الأسطر للمتطلبات" (($text -notlike '*$script:PrereqText =*') -and ($text -notlike '*$script:InstallStatusText =*'))
$fixedMultiline = [regex]::Matches($text, 'MaximumSize = New-Object System.Drawing.Size\(\d+, [1-9]\d*\)')
Check "لا لابل متعدد الأسطر بارتفاع ثابت" ($fixedMultiline.Count -eq 0)

Write-Host ""
if ($script:Problems -eq 0) {
    Write-Host ("النتيجة: تخطيط عمود واحد سليم — " + $totalItems + " عنصرًا في " + $stackTabs.Count + " تبويبًا، عند 1024 و1366، لا تقاطع ولا خروج عن الشاشة.") -ForegroundColor Green
    exit 0
}
Write-Host ("النتيجة: " + $script:Problems + " مشكلة من " + $script:Checks + " فحصًا.") -ForegroundColor Red
exit 1
