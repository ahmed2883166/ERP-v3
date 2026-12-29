#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : قفل كلمة السر لأداة المالك
#
# الغرض: أداة المالك فيها النسخ الاحتياطي والاستعادة وقواعد البيانات وإصدار
# التراخيص. مين ما يفتحهاش غير صاحبها. الملف ده بيحط كلمة سر على *أداة المالك*
# وحدها — لا على برنامج العميل ولا على الواجهة ولا على أداة العميل.
#
# قواعد مقصودة:
#   * كلمة السر لا تُخزَّن أبدًا. يُخزَّن مشتق PBKDF2-HMAC-SHA256 بملح عشوائي
#     لكل كلمة سر، ومقارنة ثابتة الزمن. لا نص صريح في أي ملف ولا في أي سجل.
#   * كل شيء خارج الريبو: ملفات الحالة في مجلد الأداة المعتاد
#     (%LOCALAPPDATA%\Admrail ERP v3\OwnerToolkit).
#   * لا قفل نهائي: رمز استرجاع يُعرض مرة واحدة ويُكتب في ملف عند المالك،
#     ومفتاح تشفير النسخ الاحتياطي الموجود على الجهاز يصلح لإعادة الضبط.
#   * بلا اعتماد على Python: القفل يعمل قبل تثبيت أي متطلب، لأنه أول ما يشتغل.
#   * ملف القفل + ملف ختم (نسخة مطابقة). مسح أحدهما لا يفتح الأداة: الختم
#     يُرجع الملف، والملف يُرجع الختم. مسح الاثنين = أول تشغيل جديد، وهذا
#     حدّ معروف ومقصود (من يملك مجلد البرنامج يملك الكود نفسه).
# ============================================================================

$script:OwnerGateIterations = 260000
$script:OwnerGateMaxAttempts = 5
$script:OwnerGateMinLength = 8
$script:OwnerGateAlphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
$script:OwnerGateVersion = 1

function Write-OwnerGateLog {
    <# سجل الأداة إن وُجد، وإلا صامت. لا يُكتب أي سر هنا أبدًا. #>
    param([string]$Message, [string]$Level = "INFO")
    try {
        if (Get-Command Write-ToolkitLog -ErrorAction SilentlyContinue) { Write-ToolkitLog ("[قفل الأداة] " + $Message) $Level }
    } catch { }
}

function Get-OwnerGatePaths {
    <# مسارات ملف القفل وختمه. StateRoot للاختبار فقط. #>
    param([string]$StateRoot)
    if ([string]::IsNullOrWhiteSpace($StateRoot)) { $StateRoot = Get-ToolkitStateRoot }
    if (-not (Test-Path -LiteralPath $StateRoot -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $StateRoot | Out-Null
    }
    return [pscustomobject]@{
        Root = $StateRoot
        Gate = (Join-Path $StateRoot "owner-gate.json")
        Seal = (Join-Path $StateRoot "owner-gate.seal.json")
    }
}

function Get-OwnerGateRandomBytes {
    param([int]$Count = 16)
    $bytes = New-Object byte[] $Count
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { if ($rng -and $rng.Dispose) { $rng.Dispose() } }
    return $bytes
}

function New-OwnerGateHash {
    <#
      مشتق PBKDF2. يرجع الهاش والملح والخوارزمية الفعلية: على .NET أقدم من
      4.7.2 لا يوجد SHA256 في Rfc2898DeriveBytes، فنسقط إلى SHA1 ونسجّل ذلك
      في الملف، فتظل كلمة السر تتحقق على نفس الجهاز للأبد.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Secret,
        [byte[]]$Salt,
        [int]$Iterations = 0,
        [string]$Algo = "PBKDF2-HMAC-SHA256"
    )
    if (-not $Iterations -or $Iterations -lt 1) { $Iterations = $script:OwnerGateIterations }
    if (-not $Salt) { $Salt = Get-OwnerGateRandomBytes -Count 16 }
    $actual = $Algo
    $derive = $null
    try {
        $derive = New-Object System.Security.Cryptography.Rfc2898DeriveBytes($Secret, $Salt, $Iterations, [System.Security.Cryptography.HashAlgorithmName]::SHA256)
    } catch {
        if ($Algo -ne "PBKDF2-HMAC-SHA256") { throw }
        $derive = New-Object System.Security.Cryptography.Rfc2898DeriveBytes($Secret, $Salt, $Iterations)
        $actual = "PBKDF2-HMAC-SHA1"
        Write-OwnerGateLog ("إصدار .NET قديم: سيُستخدم PBKDF2-HMAC-SHA1 بدل SHA256.") "WARN"
    }
    try { $hash = $derive.GetBytes(32) } finally { if ($derive -and $derive.Dispose) { $derive.Dispose() } }
    return [pscustomobject]@{ Hash = $hash; Salt = $Salt; Iterations = $Iterations; Algo = $actual }
}

function Test-OwnerGateBytesEqual {
    <# مقارنة ثابتة الزمن: لا تخرج من أول بايت مختلف. #>
    param([byte[]]$A, [byte[]]$B)
    if ($null -eq $A -or $null -eq $B) { return $false }
    if ($A.Length -ne $B.Length) { return $false }
    $diff = 0
    for ($i = 0; $i -lt $A.Length; $i++) { $diff = $diff -bor ($A[$i] -bxor $B[$i]) }
    return ($diff -eq 0)
}

function New-OwnerGateEntry {
    <# مدخل تخزين واحد: خوارزمية + دورات + ملح + هاش (كلها Base64) #>
    param([Parameter(Mandatory = $true)][string]$Secret)
    $derived = New-OwnerGateHash -Secret $Secret
    return [ordered]@{
        algo       = $derived.Algo
        iterations = $derived.Iterations
        salt       = [System.Convert]::ToBase64String($derived.Salt)
        hash       = [System.Convert]::ToBase64String($derived.Hash)
    }
}

function Test-OwnerGateSecret {
    <# هل يطابق السرّ المدخل المدخل المخزَّن؟ #>
    param([string]$Secret, $Entry)
    if ($null -eq $Entry) { return $false }
    $saltText = [string]$Entry.salt
    $hashText = [string]$Entry.hash
    if ([string]::IsNullOrWhiteSpace($saltText) -or [string]::IsNullOrWhiteSpace($hashText)) { return $false }
    if ([string]::IsNullOrEmpty($Secret)) { return $false }
    try {
        $salt = [System.Convert]::FromBase64String($saltText)
        $expected = [System.Convert]::FromBase64String($hashText)
    } catch { return $false }
    $iterations = [int]$Entry.iterations
    $algo = [string]$Entry.algo
    if ($iterations -lt 1) { $iterations = $script:OwnerGateIterations }
    if ([string]::IsNullOrWhiteSpace($algo)) { $algo = "PBKDF2-HMAC-SHA256" }
    $derived = New-OwnerGateHash -Secret $Secret -Salt $salt -Iterations $iterations -Algo $algo
    return (Test-OwnerGateBytesEqual -A $expected -B $derived.Hash)
}

function New-OwnerGateRecoveryCode {
    <# رمز استرجاع: ٤ مجموعات × ٥ حروف من أبجدية ٣٢ حرفًا (بلا I/L/O/U) #>
    param([int]$Groups = 4, [int]$GroupLength = 5)
    $alphabet = $script:OwnerGateAlphabet
    $bytes = Get-OwnerGateRandomBytes -Count ($Groups * $GroupLength)
    $parts = @()
    for ($g = 0; $g -lt $Groups; $g++) {
        $chars = ""
        for ($i = 0; $i -lt $GroupLength; $i++) {
            $index = [int]$bytes[($g * $GroupLength) + $i] % $alphabet.Length
            $chars += [string]$alphabet[$index]
        }
        $parts += $chars
    }
    return ($parts -join "-")
}

function ConvertTo-OwnerGateCode {
    <# توحيد كتابة الرمز: حروف كبيرة، بلا شرطات ولا مسافات، وتصحيح الحروف الملتبسة #>
    param([string]$Code)
    if ([string]::IsNullOrWhiteSpace($Code)) { return "" }
    $clean = $Code.ToUpperInvariant() -replace "[^0-9A-Z]", ""
    $clean = $clean -replace "O", "0" -replace "[IL]", "1" -replace "U", "V"
    return $clean
}

function Get-OwnerGateBackupKeyFromEnv {
    <# مفتاح تشفير النسخ الاحتياطي الموجود على هذا الجهاز (فارغ لو مفيش .env) #>
    try {
        if (-not (Get-Command Get-EnvFilePath -ErrorAction SilentlyContinue)) { return "" }
        if (-not (Get-Command Read-EnvFile -ErrorAction SilentlyContinue)) { return "" }
        $path = Get-EnvFilePath
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return "" }
        $values = Read-EnvFile -Path $path
        if ($values.Contains("BACKUP_ENCRYPTION_KEY")) { return ([string]$values["BACKUP_ENCRYPTION_KEY"]).Trim() }
    } catch { }
    return ""
}

function Write-OwnerGateFile {
    <# كتابة ذرّية بلا BOM (الملفات يقرأها PowerShell نفسه، والـBOM يفسد المقارنة) #>
    param([Parameter(Mandatory = $true)][string]$Path, [Parameter(Mandatory = $true)][string]$Text)
    $encoding = New-Object System.Text.UTF8Encoding($false)
    $temp = $Path + ".tmp"
    [System.IO.File]::WriteAllText($temp, $Text, $encoding)
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue }
    Move-Item -LiteralPath $temp -Destination $Path -Force
}

function Get-OwnerGateFileHash {
    param([Parameter(Mandatory = $true)][string]$Text)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($Text)
        return [System.Convert]::ToBase64String($sha.ComputeHash($bytes))
    } finally { if ($sha -and $sha.Dispose) { $sha.Dispose() } }
}

function Save-OwnerGateRecord {
    <#
      يكتب ملف القفل ثم ختمه (نفس المحتوى + بصمة الملف). الترتيب مقصود:
      لو وقع انقطاع بين الكتابتين يبقى ملف القفل موجودًا ويمكن التحقق منه.
    #>
    param([Parameter(Mandatory = $true)]$Record, [string]$StateRoot)
    $paths = Get-OwnerGatePaths -StateRoot $StateRoot
    $json = ($Record | ConvertTo-Json -Depth 8)
    Write-OwnerGateFile -Path $paths.Gate -Text $json
    $seal = [ordered]@{
        version    = $script:OwnerGateVersion
        sealedAt   = (Get-Date).ToString("o")
        gateSha256 = (Get-OwnerGateFileHash -Text $json)
        record     = $Record
    }
    Write-OwnerGateFile -Path $paths.Seal -Text ($seal | ConvertTo-Json -Depth 8)
    if (Get-Command Protect-SecretFile -ErrorAction SilentlyContinue) {
        try { Protect-SecretFile -Path $paths.Gate } catch { }
        try { Protect-SecretFile -Path $paths.Seal } catch { }
    }
}

function Get-OwnerGateRecord {
    <#
      حالة القفل: FirstRun (أول تشغيل) أو Configured.
      الإصلاح الذاتي: ملف القفل والختم نسختان من نفس الشيء؛ لو واحد راح أو
      اتغيّر، التاني يرجّعه. المسح المتعمَّد للاثنين يبقى أول تشغيل جديد.
    #>
    param([string]$StateRoot)
    $paths = Get-OwnerGatePaths -StateRoot $StateRoot
    $gateText = $null
    $seal = $null
    if (Test-Path -LiteralPath $paths.Gate -PathType Leaf) {
        try { $gateText = [System.IO.File]::ReadAllText($paths.Gate, [System.Text.Encoding]::UTF8) } catch { $gateText = $null }
    }
    if (Test-Path -LiteralPath $paths.Seal -PathType Leaf) {
        try { $seal = [System.IO.File]::ReadAllText($paths.Seal, [System.Text.Encoding]::UTF8) | ConvertFrom-Json } catch { $seal = $null }
    }
    $result = [pscustomobject]@{ Mode = "FirstRun"; Record = $null; Restored = $false; Tampered = $false; Paths = $paths }

    if ($gateText) {
        try {
            $record = $gateText | ConvertFrom-Json
            if ($record -and $record.password -and $record.password.hash) {
                $result.Mode = "Configured"
                $result.Record = $record
                if (-not $seal) {
                    # ختم ناقص: نتحقق عادي ونعيد الختم بعد الدخول
                    Write-OwnerGateLog "ملف ختم القفل غير موجود — سيُعاد إنشاؤه بعد الدخول الناجح." "WARN"
                    return $result
                }
                $expected = [string]$seal.gateSha256
                $actual = Get-OwnerGateFileHash -Text $gateText
                if ($expected -and ($expected -ne $actual)) {
                    $result.Tampered = $true
                    Write-OwnerGateLog "ملف القفل اتغيّر بعد ختمه — سيُستَخدم الختم المطابق." "WARN"
                    if ($seal.record -and $seal.record.password -and $seal.record.password.hash) {
                        $result.Record = $seal.record
                        $result.Restored = $true
                        Save-OwnerGateRecord -Record $seal.record -StateRoot $StateRoot
                    }
                }
                return $result
            }
        } catch {
            Write-OwnerGateLog ("ملف القفل غير مقروء: " + $_.Exception.Message) "WARN"
        }
    }

    if ($seal -and $seal.record -and $seal.record.password -and $seal.record.password.hash) {
        # ملف القفل راح والختم باقٍ: نرجّعه من الختم بدل فتح الأداة بلا كلمة سر
        $result.Mode = "Configured"
        $result.Record = $seal.record
        $result.Restored = $true
        Write-OwnerGateLog "ملف القفل كان ناقصًا — اتستعاد من الختم." "WARN"
        Save-OwnerGateRecord -Record $seal.record -StateRoot $StateRoot
        return $result
    }
    return $result
}

function Test-OwnerGateConfigured {
    param([string]$StateRoot)
    return ((Get-OwnerGateRecord -StateRoot $StateRoot).Mode -eq "Configured")
}

function Set-OwnerGatePassword {
    <#
      يضع كلمة سر (أول مرة أو بعد استرجاع) ويكتب رمز استرجاع جديد.
      يرجع كائنًا فيه Record و RecoveryCode (الرمز نص صريح — يُعرض مرة واحدة).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Password,
        [string]$StateRoot,
        [string]$BackupKey
    )
    if ($Password.Length -lt $script:OwnerGateMinLength) {
        throw ("كلمة السر قصيرة: لازم " + $script:OwnerGateMinLength + " حروف على الأقل.")
    }
    if ([string]::IsNullOrWhiteSpace($BackupKey)) { $BackupKey = Get-OwnerGateBackupKeyFromEnv }
    $code = New-OwnerGateRecoveryCode
    $record = [ordered]@{
        version   = $script:OwnerGateVersion
        createdAt = (Get-Date).ToString("o")
        updatedAt = (Get-Date).ToString("o")
        machine   = [string]$env:COMPUTERNAME
        user      = [string]$env:USERNAME
        password  = (New-OwnerGateEntry -Secret $Password)
        recovery  = (New-OwnerGateEntry -Secret (ConvertTo-OwnerGateCode $code))
        backupKey = $null
    }
    if (-not [string]::IsNullOrWhiteSpace($BackupKey)) {
        $record.backupKey = New-OwnerGateEntry -Secret $BackupKey
    }
    Save-OwnerGateRecord -Record $record -StateRoot $StateRoot
    Write-OwnerGateLog ("اتضبطت كلمة سر أداة المالك على " + $env:COMPUTERNAME + " (الرمز محفوظ عند المالك، غير مكتوب هنا).")
    return [pscustomobject]@{ Record = $record; RecoveryCode = $code }
}

function Get-OwnerGateOneDriveRoots {
    <# جذور OneDrive المعروفة على الجهاز (متغيّرات البيئة قد تكون غائبة، فالفحص بالمسار كمان) #>
    $roots = @()
    foreach ($name in @("OneDrive", "OneDriveConsumer", "OneDriveCommercial")) {
        try {
            $value = [Environment]::GetEnvironmentVariable($name)
            if (-not [string]::IsNullOrWhiteSpace($value)) { $roots += $value }
        } catch { }
    }
    return $roots
}

function Test-OwnerGatePathInside {
    <# هل المسار جوه مجلد تاني؟ (بلا حساسية لحالة الحروف، مع فواصل ويندوز ولينكس) #>
    param([string]$Path, [string]$Base)
    if ([string]::IsNullOrWhiteSpace($Path) -or [string]::IsNullOrWhiteSpace($Base)) { return $false }
    try {
        $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
        $root = [System.IO.Path]::GetFullPath($Base).TrimEnd('\', '/')
    } catch { return $false }
    if ($full.Length -eq 0 -or $root.Length -eq 0) { return $false }
    if ($full.Equals($root, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    return ($full.StartsWith($root + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase) -or
            $full.StartsWith($root + "/", [System.StringComparison]::OrdinalIgnoreCase) -or
            $full.StartsWith($root + "\", [System.StringComparison]::OrdinalIgnoreCase))
}

function Get-OwnerGateRecoverySuggestion {
    <# مكان مقترح آمن لملف الرمز: بره مجلد البرنامج وبره OneDrive #>
    $drive = [string]$env:SystemDrive
    if (-not [string]::IsNullOrWhiteSpace($drive)) {
        return ($drive.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar + "Admrail-Keys")
    }
    $baseDir = [string]$env:HOME
    if ([string]::IsNullOrWhiteSpace($baseDir)) { $baseDir = [string]$env:USERPROFILE }
    if ([string]::IsNullOrWhiteSpace($baseDir)) { $baseDir = [System.IO.Path]::GetTempPath() }
    return (Join-Path $baseDir "Admrail-Keys")
}

function Test-OwnerGateRecoveryFolder {
    <# يرجّع "" لو المكان صالح لملف الرمز، أو سبب الرفض بالعربي #>
    param([string]$Path, [string]$StateRoot)
    if ([string]::IsNullOrWhiteSpace($Path)) { return "لم يُحدَّد مكان." }
    $full = ""
    try { $full = [System.IO.Path]::GetFullPath($Path) } catch { return "المسار غير صالح." }
    try {
        $paths = Get-OwnerGatePaths -StateRoot $StateRoot
        if (Test-OwnerGatePathInside -Path $full -Base $paths.Root) {
            return "المكان ده جوه مجلد حالة الأداة — الرمز لازم يكون بعيد عن ملف القفل نفسه."
        }
    } catch { }
    try {
        if (Get-Command Get-AppRoot -ErrorAction SilentlyContinue) {
            $appRoot = Get-AppRoot
            if ($appRoot -and (Test-OwnerGatePathInside -Path $full -Base $appRoot)) {
                return "المكان ده جوه مجلد البرنامج — أي حد يوصل للبرنامج هيوصل للرمز."
            }
        }
    } catch { }
    $suggestion = Get-OwnerGateRecoverySuggestion
    foreach ($root in (Get-OwnerGateOneDriveRoots)) {
        if (Test-OwnerGatePathInside -Path $full -Base $root) {
            return ("المكان ده جوه OneDrive، والملف هيتزامن على السحابة وعلى أي جهاز تاني — ورمز الاسترجاع بيفتح النسخ والاستعادة والتراخيص." + [Environment]::NewLine + "اختار مكان بره OneDrive، مثلًا: " + $suggestion + " أو فلاشة.")
        }
    }
    if ($full -match "(^|[\\/])OneDrive([ _-][^\\/]*)?([\\/]|$)") {
        return ("المكان ده جوه مجلد OneDrive، والملف هيتزامن على السحابة وعلى أي جهاز تاني." + [Environment]::NewLine + "اختار مكان بره OneDrive، مثلًا: " + $suggestion + " أو فلاشة.")
    }
    return ""
}

function Save-OwnerGateRecoveryFile {
    <#
      يكتب رمز الاسترجاع في ملف يختاره المالك، ويقصر صلاحياته على حسابه.
      يرفض الأماكن غير الآمنة (مجلد البرنامج، مجلد الحالة، أي مجلد داخل OneDrive).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Code,
        [Parameter(Mandatory = $true)][string]$Directory,
        [string]$StateRoot,
        [string]$Machine = ""
    )
    $reason = Test-OwnerGateRecoveryFolder -Path $Directory -StateRoot $StateRoot
    if ($reason) { throw $reason }
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $Directory | Out-Null
    }
    if ([string]::IsNullOrWhiteSpace($Machine)) { $Machine = [string]$env:COMPUTERNAME }
    $path = Join-Path $Directory "رمز استرجاع أداة المالك - Admrail.txt"
    $lines = @(
        "رمز استرجاع أداة المالك — Admrail ERP v3",
        ("تاريخ الإنشاء: " + (Get-Date -Format "yyyy-MM-dd HH:mm")),
        ("الجهاز: " + $Machine),
        "",
        ("رمز الاسترجاع: " + $Code),
        "",
        "الرمز ده بديل كلمة سر أداة المالك لو نسيتها.",
        "استخدامه: افتح أداة المالك ← في خانة كلمة السر اكتب «نسيت» ← رمز الاسترجاع ← اكتب الرمز.",
        "بعد الاستخدام يتغير الرمز، ويظهر رمز جديد مرة واحدة.",
        "",
        "تحذير: اللي معاه الرمز ده يقدر يفتح أداة المالك ويعمل نسخ واسترجاع وإصدار تراخيص.",
        "احفظه في مكان آمن خارج مجلد البرنامج، ومتنقلوش على واتساب ولا إيميل.",
        "لو الملف ده ضاع: مفتاح تشفير النسخ الاحتياطي الموجود على الجهاز يصلح بديلًا لإعادة الضبط."
    )
    Write-OwnerGateFile -Path $path -Text ($lines -join "`r`n")
    if (Get-Command Protect-SecretFile -ErrorAction SilentlyContinue) {
        try { Protect-SecretFile -Path $path } catch { }
    }
    Write-OwnerGateLog ("اتكتب ملف رمز الاسترجاع: " + $path + " (الرمز نفسه غير مسجَّل).")
    return $path
}

# ---------------------------------------------------------------- واجهة الإدخال

function Read-OwnerGateSecretConsole {
    <# قراءة سر من الطرفية: بلا صدى على الشاشة، وقراءة عادية لو الإدخال موجَّه (اختبار) #>
    param([string]$Prompt = "كلمة السر:")
    if ([Console]::IsInputRedirected) { return (Read-Host $Prompt) }
    $secure = Read-Host $Prompt -AsSecureString
    $ptr = [IntPtr]::Zero
    try {
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    } finally {
        if ($ptr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    }
}

function Show-OwnerGateMessage {
    <# رسالة للمالك: نفس صناديق الأداة في الواجهة، وسطور في الطرفية #>
    param([string]$Ui = "Console", [string]$Text = "", [string]$Title = "أداة المالك", [string]$Level = "Info")
    if ($Ui -eq "Gui") {
        if ($Level -eq "Error" -and (Get-Command Show-UiError -ErrorAction SilentlyContinue)) { Show-UiError $Text $Title; return }
        if ($Level -ne "Error" -and (Get-Command Show-UiInfo -ErrorAction SilentlyContinue)) { Show-UiInfo $Text $Title -NoLog; return }
        $icon = [System.Windows.Forms.MessageBoxIcon]::Information
        if ($Level -eq "Error") { $icon = [System.Windows.Forms.MessageBoxIcon]::Error }
        if ($Level -eq "Warn") { $icon = [System.Windows.Forms.MessageBoxIcon]::Warning }
        [void][System.Windows.Forms.MessageBox]::Show($Text, $Title, [System.Windows.Forms.MessageBoxButtons]::OK, $icon, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
        return
    }
    if ($Title) { Write-Host ""; Write-Host ("=== " + $Title + " ===") -ForegroundColor Cyan }
    $color = "Gray"
    if ($Level -eq "Error") { $color = "Red" }
    if ($Level -eq "Warn") { $color = "Yellow" }
    Write-Host $Text -ForegroundColor $color
}

function Read-OwnerGateSecret {
    <# إدخال سر واحد. يرجع النص، أو $null لو أُلغي. #>
    param([string]$Ui = "Console", [string]$Title = "أداة المالك", [string]$Prompt = "كلمة السر:", [string]$Note = "")
    if ($Ui -eq "Gui" -and (Get-Command Show-InputDialog -ErrorAction SilentlyContinue)) {
        return (Show-InputDialog -Title $Title -Prompt $Prompt -Password -Note $Note)
    }
    if ($Note) { Write-Host $Note -ForegroundColor DarkGray }
    return (Read-OwnerGateSecretConsole -Prompt $Prompt)
}

function Read-OwnerGateChoice {
    <# اختيار من بدائل قليلة. يرجع رقم الاختيار (0 للأول) أو -1 للإلغاء. #>
    param([string]$Ui = "Console", [string]$Title = "أداة المالك", [string]$Message = "", [string[]]$Options = @())
    if ($Options.Count -eq 0) { return -1 }
    if ($Ui -eq "Gui") {
        $buttons = [System.Windows.Forms.MessageBoxButtons]::YesNoCancel
        if ($Options.Count -eq 1) { $buttons = [System.Windows.Forms.MessageBoxButtons]::OKCancel }
        if ($Options.Count -eq 2) { $buttons = [System.Windows.Forms.MessageBoxButtons]::YesNo }
        $text = $Message
        if ($Options.Count -ge 1) { $text += [Environment]::NewLine + [Environment]::NewLine + ("نعم = " + $Options[0]) }
        if ($Options.Count -ge 2) { $text += [Environment]::NewLine + ("لا = " + $Options[1]) }
        if ($Options.Count -ge 3) { $text += [Environment]::NewLine + ("إلغاء = " + $Options[2]) }
        $answer = [System.Windows.Forms.MessageBox]::Show($text, $Title, $buttons, [System.Windows.Forms.MessageBoxIcon]::Question, [System.Windows.Forms.MessageBoxDefaultButton]::Button1, [System.Windows.Forms.MessageBoxOptions]::RtlReading)
        if ($answer -eq [System.Windows.Forms.DialogResult]::Yes -or $answer -eq [System.Windows.Forms.DialogResult]::OK) { return 0 }
        if ($answer -eq [System.Windows.Forms.DialogResult]::No) { return 1 }
        return -1
    }
    Write-Host ""
    Write-Host ("=== " + $Title + " ===") -ForegroundColor Cyan
    if ($Message) { Write-Host $Message }
    for ($i = 0; $i -lt $Options.Count; $i++) { Write-Host (("  {0}) {1}" -f ($i + 1), $Options[$i])) }
    Write-Host "  0) إلغاء"
    $answer = Read-Host "اختر رقمًا"
    $value = 0
    if (-not [int]::TryParse(([string]$answer).Trim(), [ref]$value)) { return -1 }
    if ($value -lt 1 -or $value -gt $Options.Count) { return -1 }
    return ($value - 1)
}

# ---------------------------------------------------------------- المسارات الكاملة

function Read-OwnerGateFolder {
    <# اختيار مجلد للحفظ: نافذة اختيار في الواجهة، ومسار مكتوب في الطرفية #>
    param([string]$Ui = "Console", [string]$Suggestion = "")
    if ($Ui -eq "Gui") {
        try {
            $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
            $dialog.Description = "اختار مكان آمن لملف رمز الاسترجاع (بره OneDrive ومش جوه مجلد البرنامج)"
            $dialog.ShowNewFolderButton = $true
            if ($Suggestion -and (Test-Path -LiteralPath $Suggestion -PathType Container)) { $dialog.SelectedPath = $Suggestion }
            $answer = $dialog.ShowDialog()
            if ($answer -eq [System.Windows.Forms.DialogResult]::OK) { return [string]$dialog.SelectedPath }
            return ""
        } catch { }
    }
    Write-Host ("المكان المقترح: " + $Suggestion) -ForegroundColor DarkGray
    $typed = Read-Host "اكتب مسار المجلد (Enter = المقترح، واكتب - للإلغاء)"
    if ($null -eq $typed) { return "" }
    $typed = ([string]$typed).Trim().Trim('"')
    if ($typed -eq "-") { return "" }
    if ($typed -eq "") { return $Suggestion }
    return $typed
}

function Show-OwnerGateRecoveryCode {
    <#
      يعرض الرمز على الشاشة مرة واحدة. لا يُكتب في أي مكان تلقائيًا:
      الملف النصي نسخة قابلة للاستخدام، فلازم موافقة صريحة ومكان يختاره المالك.
      يرجع مسار الملف لو اتحفظ، أو "" لو المالك اختار عدم الحفظ.
    #>
    param([string]$Ui = "Console", [string]$Code, [string]$StateRoot, [string]$Directory)
    $text = @(
        "رمز استرجاع أداة المالك — يُعرض مرة واحدة بس:",
        "",
        ("    " + $Code),
        "",
        "الرمز ده بديل كلمة السر لو نسيتها، واللي معاه يقدر يفتح الأداة (نسخ واستعادة وتراخيص).",
        "الرمز محفوظ عندنا مُشفَّرًا بس — فلو ضاع مفيش طريقة تُستخرج، والطريق التاني هو مفتاح تشفير النسخ الاحتياطي.",
        "متكتبوش في واتساب ولا إيميل ولا صورة."
    ) -join [Environment]::NewLine
    Show-OwnerGateMessage -Ui $Ui -Title "رمز الاسترجاع — مرة واحدة" -Text $text

    $want = Read-OwnerGateChoice -Ui $Ui -Title "تحفظ الرمز في ملف؟" -Message "ملف الرمز هو النسخة الوحيدة اللي تنفع وقت الحاجة. تحبه يتحفظ في مكان آمن تختاره؟" -Options @(
        "أيوة، احفظه في ملف",
        "لأ، هحفظه بنفسي"
    )
    if ($want -ne 0) {
        Show-OwnerGateMessage -Ui $Ui -Title "الرمز مش محفوظ في ملف" -Text ("لو ضاع الرمز ده، مفيش طريقة تستخرجه — الطريق التاني لإعادة الضبط هو مفتاح تشفير النسخ الاحتياطي الموجود على الجهاز (أو نسختك منه)." + [Environment]::NewLine + [Environment]::NewLine + "اكتبه/صوّره دلوقتي لو محتاجه.") -Level "Warn"
        Write-OwnerGateLog "المالك اختار عدم حفظ رمز الاسترجاع في ملف." "WARN"
        return ""
    }

    $target = $Directory
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        if ([string]::IsNullOrWhiteSpace($target)) {
            $target = Read-OwnerGateFolder -Ui $Ui -Suggestion (Get-OwnerGateRecoverySuggestion)
        }
        if ([string]::IsNullOrWhiteSpace($target)) { break }
        $reason = Test-OwnerGateRecoveryFolder -Path $target -StateRoot $StateRoot
        if (-not $reason) {
            try {
                $path = Save-OwnerGateRecoveryFile -Code $Code -Directory $target -StateRoot $StateRoot
                Show-OwnerGateMessage -Ui $Ui -Title "اتحفظ الرمز" -Text ("الملف: " + $path + [Environment]::NewLine + [Environment]::NewLine + "صلاحياته مقصورة على حساب ويندوز الحالي. احفظه في مكان آمن (فلاشة مثلًا) — من غيره إعادة الضبط بمفتاح النسخ الاحتياطي بس.")
                return $path
            } catch {
                $reason = $_.Exception.Message
            }
        }
        Show-OwnerGateMessage -Ui $Ui -Title "المكان مش مناسب" -Text $reason -Level "Warn"
        $target = ""
    }
    Show-OwnerGateMessage -Ui $Ui -Title "الرمز مش محفوظ في ملف" -Text "مفيش ملف اتحفظ. لو ضاع الرمز، إعادة الضبط بمفتاح تشفير النسخ الاحتياطي." -Level "Warn"
    Write-OwnerGateLog "لم يُحفظ رمز الاسترجاع في ملف (مكان غير صالح أو إلغاء)." "WARN"
    return ""
}

function Invoke-OwnerGateSetup {
    <# أول تشغيل: اختيار كلمة سر ثم عرض رمز الاسترجاع. يرجع $true لو تم. #>
    param([string]$Ui = "Console", [string]$StateRoot, [string]$RecoveryDirectory)
    $intro = @(
        "أداة المالك أول مرة على الجهاز ده.",
        "",
        "الأداة دي فيها النسخ الاحتياطي والاستعادة وقواعد البيانات وإصدار التراخيص —",
        "فمن دلوقتي مش هتفتح غير بكلمة سر تختارها أنت.",
        "",
        ("الكلمة لازم " + $script:OwnerGateMinLength + " حروف على الأقل، ومش هتتخزن في أي مكان كنص —"),
        "بنحفظ مشتقها المشفّر بس، فلو نسيتها ما ينفعش تُستخرج، ينفع تتعمل من جديد بالاسترجاع."
    ) -join [Environment]::NewLine
    Show-OwnerGateMessage -Ui $Ui -Title "أداة المالك — كلمة سر جديدة" -Text $intro

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $first = Read-OwnerGateSecret -Ui $Ui -Title "كلمة سر أداة المالك" -Prompt "كلمة السر الجديدة:"
        if ($null -eq $first) { Show-OwnerGateMessage -Ui $Ui -Title "أُلغيت" -Text "لم تُضبط كلمة سر. أداة المالك لن تفتح بدونها." -Level "Warn"; return $false }
        if ($first.Length -lt $script:OwnerGateMinLength) {
            Show-OwnerGateMessage -Ui $Ui -Title "كلمة السر قصيرة" -Text ("لازم " + $script:OwnerGateMinLength + " حروف على الأقل.") -Level "Warn"
            continue
        }
        $second = Read-OwnerGateSecret -Ui $Ui -Title "تأكيد كلمة السر" -Prompt "أعد كتابة كلمة السر:"
        if ($null -eq $second) { Show-OwnerGateMessage -Ui $Ui -Title "أُلغيت" -Text "لم تُضبط كلمة سر. أداة المالك لن تفتح بدونها." -Level "Warn"; return $false }
        if ($first -ne $second) {
            Show-OwnerGateMessage -Ui $Ui -Title "الكلمتان مختلفتان" -Text "أعد المحاولة: اكتب نفس الكلمة في الخانتين." -Level "Warn"
            continue
        }
        try {
            $result = Set-OwnerGatePassword -Password $first -StateRoot $StateRoot
        } catch {
            Show-OwnerGateMessage -Ui $Ui -Title "تعذّر حفظ كلمة السر" -Text $_.Exception.Message -Level "Error"
            return $false
        }
        $null = Show-OwnerGateRecoveryCode -Ui $Ui -Code $result.RecoveryCode -StateRoot $StateRoot -Directory $RecoveryDirectory
        return $true
    }
    Show-OwnerGateMessage -Ui $Ui -Title "لم تُضبط كلمة سر" -Text "المحاولات انتهت. شغّل الأداة تاني وجرب من جديد." -Level "Error"
    return $false
}

function Invoke-OwnerGateReset {
    <# إعادة الضبط: رمز الاسترجاع أو مفتاح النسخ الاحتياطي. ترجع $true لو اتعملت. #>
    param([string]$Ui = "Console", [string]$StateRoot, $Record, [string]$RecoveryDirectory)
    $choice = Read-OwnerGateChoice -Ui $Ui -Title "نسيت كلمة السر" -Message "اختار طريقة إعادة الضبط:" -Options @(
        "رمز الاسترجاع (الملف اللي اتحفظ عند ضبط كلمة السر)",
        "مفتاح تشفير النسخ الاحتياطي المسجَّل على الجهاز ده (.env)",
        "مفتاح تشفير النسخ الاحتياطي كتابةً (من نسختك المحفوظة)"
    )
    if ($choice -lt 0) { return $false }

    $verified = $false
    if ($choice -eq 0) {
        $code = Read-OwnerGateSecret -Ui $Ui -Title "رمز الاسترجاع" -Prompt "رمز الاسترجاع:" -Note "اكتب الرمز بأي شكل (بشرطات أو بدونها) — الحروف الكبيرة والصغيرة واحد."
        if ($null -eq $code) { return $false }
        $verified = Test-OwnerGateSecret -Secret (ConvertTo-OwnerGateCode $code) -Entry $Record.recovery
        if (-not $verified) { Show-OwnerGateMessage -Ui $Ui -Title "رمز غير صحيح" -Text "الرمز مش مطابق. راجع الملف اللي اتحفظ عند ضبط كلمة السر." -Level "Error"; return $false }
    } elseif ($choice -eq 1) {
        $key = Get-OwnerGateBackupKeyFromEnv
        if ([string]::IsNullOrWhiteSpace($key)) {
            Show-OwnerGateMessage -Ui $Ui -Title "لا يوجد مفتاح على الجهاز" -Text "مفيش مفتاح نسخ احتياطي في .env على الجهاز ده. استخدم رمز الاسترجاع أو اكتب المفتاح من نسختك." -Level "Warn"
            return $false
        }
        $verified = Test-OwnerGateSecret -Secret $key -Entry $Record.backupKey
        if (-not $verified) {
            Show-OwnerGateMessage -Ui $Ui -Title "المفتاح غير مطابق" -Text "المفتاح المسجَّل على الجهاز ده مش هو اللي اتضبطت بيه كلمة السر (غالبًا المفتاح اتغيّر بعدها). استخدم رمز الاسترجاع، أو اكتب المفتاح القديم من نسختك." -Level "Error"
            return $false
        }
    } else {
        $key = Read-OwnerGateSecret -Ui $Ui -Title "مفتاح النسخ الاحتياطي" -Prompt "مفتاح تشفير النسخ الاحتياطي:" -Note "من نسختك المحفوظة (ملف المفاتيح أو الفلاشة)."
        if ($null -eq $key) { return $false }
        $verified = Test-OwnerGateSecret -Secret ([string]$key).Trim() -Entry $Record.backupKey
        if (-not $verified) { Show-OwnerGateMessage -Ui $Ui -Title "المفتاح غير مطابق" -Text "المفتاح مش هو اللي اتضبطت بيه كلمة السر." -Level "Error"; return $false }
    }

    Write-OwnerGateLog "إعادة ضبط كلمة سر أداة المالك (الطريقة: " + $choice + ")." "WARN"
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $first = Read-OwnerGateSecret -Ui $Ui -Title "كلمة سر جديدة" -Prompt "كلمة السر الجديدة:"
        if ($null -eq $first) { return $false }
        if ($first.Length -lt $script:OwnerGateMinLength) {
            Show-OwnerGateMessage -Ui $Ui -Title "كلمة السر قصيرة" -Text ("لازم " + $script:OwnerGateMinLength + " حروف على الأقل.") -Level "Warn"
            continue
        }
        $second = Read-OwnerGateSecret -Ui $Ui -Title "تأكيد كلمة السر" -Prompt "أعد كتابة كلمة السر:"
        if ($null -eq $second) { return $false }
        if ($first -ne $second) {
            Show-OwnerGateMessage -Ui $Ui -Title "الكلمتان مختلفتان" -Text "أعد المحاولة." -Level "Warn"
            continue
        }
        $result = Set-OwnerGatePassword -Password $first -StateRoot $StateRoot
        $null = Show-OwnerGateRecoveryCode -Ui $Ui -Code $result.RecoveryCode -StateRoot $StateRoot -Directory $RecoveryDirectory
        Show-OwnerGateMessage -Ui $Ui -Title "تم" -Text "كلمة السر الجديدة شغالة. رمز الاسترجاع القديم اتلغى، والجديد اتعرض فوق — احفظه."
        return $true
    }
    return $false
}

function Invoke-OwnerGateLogin {
    <# شاشة كلمة السر عند كل تشغيل. ترجع $true لو دخل. #>
    param([string]$Ui = "Console", [string]$StateRoot, $Record, [string]$RecoveryDirectory, [int]$MaxAttempts = 0)
    if ($MaxAttempts -le 0) { $MaxAttempts = $script:OwnerGateMaxAttempts }
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        $remaining = $MaxAttempts - $attempt + 1
        $note = "كلمة سر أداة المالك. لو نسيتها: اكتب «نسيت» في الخانة واضغط موافق."
        $answer = Read-OwnerGateSecret -Ui $Ui -Title "أداة المالك — كلمة السر" -Prompt "كلمة السر:" -Note $note
        if ($null -eq $answer) { Show-OwnerGateMessage -Ui $Ui -Title "أُغلقت" -Text "لم تُدخل كلمة سر." -Level "Warn"; return $false }
        if (($answer.Trim().ToLowerInvariant()) -eq "نسيت" -or ($answer.Trim().ToLowerInvariant()) -eq "forgot") {
            if (Invoke-OwnerGateReset -Ui $Ui -StateRoot $StateRoot -Record $Record -RecoveryDirectory $RecoveryDirectory) { return $true }
            continue
        }
        if (Test-OwnerGateSecret -Secret $answer -Entry $Record.password) {
            Write-OwnerGateLog "دخول أداة المالك بكلمة السر."
            if (-not $Record.backupKey) {
                # ترقية: كلمة السر اتضبطت قبل وجود .env — نسجّل المفتاح دلوقتي لمسار الاسترجاع
                $key = Get-OwnerGateBackupKeyFromEnv
                if (-not [string]::IsNullOrWhiteSpace($key)) {
                    try {
                        $updated = $Record | ConvertTo-Json -Depth 8 | ConvertFrom-Json
                        $updated.backupKey = (New-OwnerGateEntry -Secret $key)
                        $updated.updatedAt = (Get-Date).ToString("o")
                        Save-OwnerGateRecord -Record $updated -StateRoot $StateRoot
                        Write-OwnerGateLog "اتسجّل مفتاح النسخ الاحتياطي لمسار إعادة الضبط."
                    } catch { Write-OwnerGateLog ("تعذّر تسجيل مفتاح النسخ: " + $_.Exception.Message) "WARN" }
                }
            }
            return $true
        }
        Write-OwnerGateLog ("محاولة كلمة سر فاشلة (" + $attempt + " من " + $MaxAttempts + ").") "WARN"
        if ($remaining -gt 1) {
            Show-OwnerGateMessage -Ui $Ui -Title "كلمة السر غير صحيحة" -Text ("باقي " + ($remaining - 1) + " محاولة.") -Level "Warn"
        }
    }
    Write-OwnerGateLog "عدد محاولات كلمة السر انتهى — أُغلقت الأداة." "WARN"
    Show-OwnerGateMessage -Ui $Ui -Title "أُغلقت أداة المالك" -Text ("كلمة السر غلط " + $MaxAttempts + " مرات. الأداة هتقفل." + [Environment]::NewLine + [Environment]::NewLine + "لو نسيتها: شغّلها تاني واكتب «نسيت» في خانة كلمة السر، وهتختار رمز الاسترجاع أو مفتاح النسخ الاحتياطي.") -Level "Error"
    return $false
}

function Invoke-OwnerGate {
    <#
      البوابة: تُنادى قبل أي قائمة أو نافذة. ترجع $true = افتح، $false = اقفل.
      أول تشغيل = ضبط كلمة سر. بعد كده = كلمة السر أو استرجاع.
    #>
    param(
        [ValidateSet("Gui", "Console")][string]$Ui = "Console",
        [string]$StateRoot,
        [string]$RecoveryDirectory
    )
    try {
        $state = Get-OwnerGateRecord -StateRoot $StateRoot
    } catch {
        Show-OwnerGateMessage -Ui $Ui -Title "تعذّر قراءة قفل الأداة" -Text $_.Exception.Message -Level "Error"
        return $false
    }
    if ($state.Mode -ne "Configured") {
        Write-OwnerGateLog "أول تشغيل لأداة المالك على هذا الجهاز: ضبط كلمة سر."
        return (Invoke-OwnerGateSetup -Ui $Ui -StateRoot $StateRoot -RecoveryDirectory $RecoveryDirectory)
    }
    if ($state.Restored) { Show-OwnerGateMessage -Ui $Ui -Title "ملاحظة" -Text "ملف قفل الأداة كان ناقصًا أو متغيّرًا، واتستعاد نسخته المطابقة. لو مش أنت اللي مسحته، غيّر كلمة السر." -Level "Warn" }
    return (Invoke-OwnerGateLogin -Ui $Ui -StateRoot $StateRoot -Record $state.Record -RecoveryDirectory $RecoveryDirectory)
}

function Invoke-OwnerGateChangePassword {
    <# تغيير كلمة السر من داخل الأداة (يطلب الحالية أولًا) #>
    param([string]$Ui = "Console", [string]$StateRoot, [string]$RecoveryDirectory)
    $state = Get-OwnerGateRecord -StateRoot $StateRoot
    if ($state.Mode -ne "Configured") {
        Show-OwnerGateMessage -Ui $Ui -Title "لا توجد كلمة سر" -Text "مفيش كلمة سر محفوظة على الجهاز ده." -Level "Warn"
        return $false
    }
    $current = Read-OwnerGateSecret -Ui $Ui -Title "تغيير كلمة السر" -Prompt "كلمة السر الحالية:"
    if ($null -eq $current) { return $false }
    if (-not (Test-OwnerGateSecret -Secret $current -Entry $state.Record.password)) {
        Show-OwnerGateMessage -Ui $Ui -Title "كلمة السر غير صحيحة" -Text "مفيش تغيير." -Level "Error"
        return $false
    }
    $first = Read-OwnerGateSecret -Ui $Ui -Title "كلمة السر الجديدة" -Prompt "كلمة السر الجديدة:"
    if ($null -eq $first) { return $false }
    if ($first.Length -lt $script:OwnerGateMinLength) {
        Show-OwnerGateMessage -Ui $Ui -Title "كلمة السر قصيرة" -Text ("لازم " + $script:OwnerGateMinLength + " حروف على الأقل.") -Level "Warn"
        return $false
    }
    $second = Read-OwnerGateSecret -Ui $Ui -Title "تأكيد كلمة السر" -Prompt "أعد كتابة كلمة السر:"
    if ($null -eq $second -or $first -ne $second) {
        Show-OwnerGateMessage -Ui $Ui -Title "لم تتغير" -Text "الكلمتان مختلفتان أو أُلغي الإدخال." -Level "Warn"
        return $false
    }
    $result = Set-OwnerGatePassword -Password $first -StateRoot $StateRoot
    $null = Show-OwnerGateRecoveryCode -Ui $Ui -Code $result.RecoveryCode -StateRoot $StateRoot -Directory $RecoveryDirectory
    Write-OwnerGateLog "اتغيرت كلمة سر أداة المالك."
    return $true
}

function Get-OwnerGateSummary {
    <# سطر حالة للعرض في القوائم #>
    param([string]$StateRoot)
    $state = Get-OwnerGateRecord -StateRoot $StateRoot
    if ($state.Mode -ne "Configured") { return "كلمة سر الأداة: غير مضبوطة (تُضبط عند أول تشغيل)." }
    $created = [string]$state.Record.createdAt
    $stamp = ""
    try { if ($created) { $stamp = ([datetime]$created).ToString("yyyy-MM-dd HH:mm") } } catch { }
    $hasKey = "لا"
    if ($state.Record.backupKey) { $hasKey = "نعم" }
    return ("كلمة سر الأداة: مضبوطة" + $(if ($stamp) { " — " + $stamp } else { "" }) + " — إعادة الضبط بمفتاح النسخ: " + $hasKey)
}
