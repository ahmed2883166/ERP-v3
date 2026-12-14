<#
  فحص ثابت لخصائص الواجهة: يقرأ كل تعيين خاصية في ملف الأداة ويتأكد أن الخاصية
  موجودة على نوع العنصر (Label, Button, DataGridView, TableLayoutPanel ...).
  السبب: خاصية واحدة خاطئة تُسقط بناء النافذة، وأحمد لا يستطيع فتح الأداة.
  يعمل بلا WinForms (تحليل نصي)، على ويندوز وعلى PowerShell 7 في لينكس.

  الاستخدام: powershell -NoProfile -File tests\Test-UiProperties.ps1
#>
param([string]$Source = (Join-Path $PSScriptRoot "..\Admrail-Owner-Toolkit.ps1"))
$ErrorActionPreference = "Stop"

$props = @{
    Label = 'Text Location Size AutoSize MaximumSize MinimumSize Font ForeColor BackColor AutoEllipsis Dock Anchor Margin Padding Visible Enabled RightToLeft TextAlign BorderStyle UseMnemonic'
    Button = 'Text Location Size Font BackColor ForeColor UseVisualStyleBackColor Dock Anchor Margin Padding Visible Enabled FlatStyle DialogResult TextAlign Tag RightToLeft'
    TextBox = 'Text Location Size Width Height Multiline ReadOnly ScrollBars WordWrap RightToLeft Font BackColor ForeColor Dock Anchor Margin Padding Visible Enabled UseSystemPasswordChar BorderStyle MaxLength AcceptsReturn SelectionStart SelectionLength TextLength'
    DataGridView = 'Location Size Dock Anchor Margin Padding Visible Enabled ReadOnly AllowUserToAddRows AllowUserToDeleteRows AllowUserToResizeRows AllowUserToResizeColumns AllowUserToOrderColumns MultiSelect SelectionMode AutoSizeColumnsMode AutoSizeRowsMode RowHeadersVisible ColumnHeadersVisible ScrollBars RightToLeft BackgroundColor Font DefaultCellStyle ColumnHeadersDefaultCellStyle RowTemplate GridColor BorderStyle EditMode AutoGenerateColumns'
    DataGridViewRow = 'MinimumHeight Height DefaultCellStyle ReadOnly Visible DividerHeight Frozen'
    DataGridViewCellStyle = 'WrapMode Alignment Font BackColor ForeColor Padding NullValue SelectionBackColor'
    DataGridViewColumn = 'Name HeaderText ReadOnly FillWeight AutoSizeMode Width MinimumWidth DefaultCellStyle'
    TableLayoutPanel = 'Dock Anchor AutoSize AutoSizeMode ColumnCount RowCount Padding Margin Visible Enabled Location Size RowStyles ColumnStyles GrowStyle CellBorderStyle RightToLeft BackColor Tag Width Height AutoScroll Controls MinimumSize MaximumSize AutoScrollMinSize'
    FlowLayoutPanel = 'Dock Anchor AutoSize AutoSizeMode FlowDirection WrapContents Margin Padding Visible Enabled Location Size RightToLeft BackColor Tag Width Height Controls'
    TabControl = 'Location Size Dock Anchor Margin Padding Font Visible Enabled RightToLeft ItemSize Appearance'
    TabPage = 'Text Padding BackColor ForeColor Visible Enabled Location Size Dock AutoScroll Margin RightToLeft'
    GroupBox = 'Text Location Size Dock Anchor Margin Padding Visible Enabled Font ForeColor BackColor'
    Form = 'Text Size ClientSize MinimumSize MaximumSize StartPosition FormBorderStyle MaximizeBox MinimizeBox RightToLeft RightToLeftLayout Font BackColor Controls AutoScaleMode Icon ShowInTaskbar TopMost KeyPreview AcceptButton CancelButton Cursor'
    DataGridViewTextBoxColumn = 'Name HeaderText ReadOnly FillWeight AutoSizeMode Width MinimumWidth DefaultCellStyle SortMode'
    FolderBrowserDialog = 'Description SelectedPath RootFolder ShowNewFolderButton'
    OpenFileDialog = 'Title Filter FileName InitialDirectory Multiselect'
    SaveFileDialog = 'Title Filter FileName InitialDirectory DefaultExt'
    Font = 'Name Size Style Bold'
    Timer = 'Interval Enabled'
    CheckBox = 'Text Location Size Checked Font ForeColor BackColor Dock Anchor Margin Padding Visible Enabled RightToLeft ThreeState TextAlign Tag'
    LinkLabel = 'Text Location Size Font ForeColor LinkColor Dock Anchor Margin Padding Visible Enabled LinkArea Tag RightToLeft TextAlign'
    RadioButton = 'Text Location Size Checked Font Visible Enabled'
    Panel = 'Margin Location Size BackColor Dock AutoScroll Padding Tag Visible Enabled Anchor MinimumSize MaximumSize Width Height Controls BorderStyle RightToLeft AutoScrollMinSize'
    NotifyIcon = 'Text Icon Visible'
    RowStyle = 'Height SizeType'
    ColumnStyle = 'Width SizeType'
}

$text = Get-Content -LiteralPath $Source -Raw -Encoding UTF8
$typeOf = @{}
foreach ($m in [regex]::Matches($text, '\$(?:script:)?(\w+)\s*=\s*New-Object\s+System\.Windows\.Forms\.([\w]+)')) {
    $name = $m.Groups[1].Value
    $newType = $m.Groups[2].Value
    if ($typeOf.ContainsKey($name) -and $typeOf[$name] -ne $newType) { $typeOf[$name] = '__ambiguous__' }
    else { $typeOf[$name] = $newType }
}
foreach ($m in [regex]::Matches($text, '\$(?:script:)?(\w+)\s*=\s*New-Ui(Label|Button|Grid|TextBox)')) {
    $map = @{ Label = 'Label'; Button = 'Button'; Grid = 'DataGridView'; TextBox = 'TextBox' }
    $typeOf[$m.Groups[1].Value] = $map[$m.Groups[2].Value]
}

$checked = 0; $bad = @(); $unknown = @()
foreach ($m in [regex]::Matches($text, '\$(?:script:)?(\w+)((?:\.(?:Columns\[[^\]]+\]|RowTemplate|DefaultCellStyle|ColumnHeadersDefaultCellStyle|RowStyles\[[^\]]+\]|Controls))*)\s*\.\s*(\w+)\s*=')) {
    $var = $m.Groups[1].Value
    $chain = $m.Groups[2].Value
    $prop = $m.Groups[3].Value
    $type = $null
    if ($typeOf.ContainsKey($var)) { $type = $typeOf[$var] }
    if ($type -eq '__ambiguous__') { continue }
    if ($var -match 'RowStyle$') { $type = 'RowStyle' }
    if ($var -match 'ColumnStyle$') { $type = 'ColumnStyle' }
    if ($chain -match 'Columns\[') { $type = 'DataGridViewColumn' }
    elseif ($chain -match 'RowTemplate') { $type = 'DataGridViewRow' }
    elseif ($chain -match 'DefaultCellStyle|ColumnHeadersDefaultCellStyle') { $type = 'DataGridViewCellStyle' }
    elseif ($chain -match 'RowStyles\[') { $type = 'RowStyle' }
    elseif ($chain -match 'ColumnStyles\[') { $type = 'ColumnStyle' }
    elseif ($chain) { $type = $null }
    if (-not $type) {
        if ($var -in @('config', 'answers', 'result', 'summary', 'item', 'report', 'status', 'state', 'control', 'row', 'line', 'panel', 'lbl', 'title')) { continue }
        $unknown += ("`$" + $var + $chain + "." + $prop)
        continue
    }
    $checked++
    $allowed = $props[$type]
    if (-not $allowed) { $unknown += ($type + "." + $prop); continue }
    if (($allowed -split '\s+') -notcontains $prop) {
        $bad += [pscustomobject]@{ Line = $text.Substring(0, $m.Index).Split("`n").Count; Type = $type; Prop = $prop }
    }
}

Write-Host ("خصائص مفحوصة: " + $checked)
if ($bad.Count -gt 0) {
    Write-Host "خاصية غير موجودة على النوع:" -ForegroundColor Red
    foreach ($b in $bad) { Write-Host ("  سطر " + $b.Line + ": " + $b.Type + "." + $b.Prop) -ForegroundColor Red }
}
if ($unknown.Count -gt 0) {
    Write-Host ("مستقبِل غير معروف النوع (" + $unknown.Count + ") — راجعه يدويًا:") -ForegroundColor Yellow
    foreach ($u in ($unknown | Select-Object -Unique | Select-Object -First 15)) { Write-Host ("  " + $u) -ForegroundColor Yellow }
}
if ($bad.Count -eq 0) { Write-Host "النتيجة: كل خاصية مفحوصة موجودة على نوعها." -ForegroundColor Green; exit 0 }
Write-Host ("النتيجة: " + $bad.Count + " خاصية غير صحيحة.") -ForegroundColor Red
exit 1
