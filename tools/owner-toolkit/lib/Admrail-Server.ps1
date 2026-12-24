#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : تشغيل البرنامج وإيقافه
# الخلفية = Django على 127.0.0.1:8000، الواجهة = سيرفر محلي على المنفذ المختار.
# كل متغيرات .env تُحمَّل في بيئة العمليتين، ومجلد أدوات PostgreSQL يُضاف إلى
# PATH حتى تعمل النسخ الاحتياطية من داخل البرنامج نفسه.
# ============================================================================

function Get-ErpEnvironment {
    <# بيئة تشغيل البرنامج: كل قيم .env + أدوات PostgreSQL على PATH #>
    $appRoot = Get-AppRoot
    $values = Read-EnvFile -Path (Get-EnvFilePath)
    $envMap = @{}
    foreach ($key in $values.Keys) { $envMap[$key] = [string]$values[$key] }
    $envMap["PYTHONUTF8"] = "1"
    $envMap["PYTHONIOENCODING"] = "utf-8"
    # وضع العميل: مسارات الحزمة صريحة، فلا تعتمد على BASE_DIR وقت التشغيل.
    if (Test-Path -LiteralPath (Join-Path $appRoot "client.json") -PathType Leaf) {
        $envMap["ENV_FILE"] = (Get-EnvFilePath -AppRoot $appRoot)
        $envMap["FRONTEND_DIST"] = (Join-Path $appRoot "web")
        $envMap["ERP_STATIC_ROOT"] = (Join-Path $appRoot "static")
        $envMap["ERP_MEDIA_ROOT"] = (Join-Path $appRoot "data\media")
        # النسخ ممنوع تكون جوه مجلد البرنامج: نستخدم المجلد المحفوظ،
        # وإلا الافتراضي على قرص النظام في مجلد مستقل.
        $clientBackupDir = ""
        if (Get-Command Get-BackupDirectory -ErrorAction SilentlyContinue) {
            try { $clientBackupDir = Get-BackupDirectory } catch { $clientBackupDir = "" }
        }
        if ([string]::IsNullOrWhiteSpace($clientBackupDir)) {
            $clientBase = $env:ProgramData
            if ([string]::IsNullOrWhiteSpace($clientBase)) {
                $clientDrive = $env:SystemDrive
                if ([string]::IsNullOrWhiteSpace($clientDrive)) { $clientDrive = "C:" }
                $clientBase = Join-Path $clientDrive "ProgramData"
            }
            $clientBackupDir = (Join-Path (Join-Path $clientBase "Admrail") "Backups")
        }
        $envMap["BACKUP_DIR"] = $clientBackupDir
    }
    $tools = Get-PgTools
    $pathParts = @()
    if ($tools -and $tools.BinDir) { $pathParts += $tools.BinDir }
    if ($env:PATH) { $pathParts += $env:PATH }
    $envMap["PATH"] = ($pathParts -join ";")
    return $envMap
}

function Get-ErpPidFile {
    param([ValidateSet("backend", "frontend")][string]$Name)
    return (Join-Path (Get-ToolkitStateRoot) ($Name + ".json"))
}

function Get-ErpProcessState {
    <# هل العملية التي سجّلناها ما زالت تعمل؟ #>
    param([ValidateSet("backend", "frontend")][string]$Name)
    $file = Get-ErpPidFile -Name $Name
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
    try {
        $record = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        $process = Get-Process -Id ([int]$record.pid) -ErrorAction SilentlyContinue
        if (-not $process) { return $null }
        return $record
    } catch {
        return $null
    }
}

function Save-ErpPidFile {
    param([ValidateSet("backend", "frontend")][string]$Name, [int]$ProcessId, [int]$Port)
    $record = [ordered]@{
        pid     = $ProcessId
        port    = $Port
        started = (Get-Date -Format "o")
    }
    ($record | ConvertTo-Json) | Set-Content -LiteralPath (Get-ErpPidFile -Name $Name) -Encoding UTF8
}

function Clear-ErpPidFile {
    param([ValidateSet("backend", "frontend")][string]$Name)
    $file = Get-ErpPidFile -Name $Name
    if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
}

function Get-ErpLogFile {
    param([ValidateSet("backend", "frontend", "build", "migrate")][string]$Name)
    $logs = Join-Path (Get-ToolkitStateRoot) "logs"
    return (Join-Path $logs ($Name + "-" + (Get-Date -Format "yyyyMMdd") + ".log"))
}

function Get-ErpBackendUrl {
    $config = Get-ToolkitConfig
    return ("http://127.0.0.1:" + $config.BackendPort)
}

function Get-ErpFrontendUrl {
    param([switch]$ForBrowser)
    $config = Get-ToolkitConfig
    $hostName = if ($ForBrowser) { "127.0.0.1" } else { "127.0.0.1" }
    return ("http://" + $hostName + ":" + $config.FrontendPort + "/")
}

function Invoke-ErpManage {
    <# تشغيل أمر Django (migrate, check, createsuperuser ...) مع بيئة البرنامج #>
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [scriptblock]$OnLine,
        [int]$TimeoutSec = 3600
    )
    $appRoot = Get-AppRoot
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» لمعرفة ما ينقص." }
    $isClient = Test-Path -LiteralPath (Join-Path $appRoot "client.json") -PathType Leaf
    # وضع العميل: الملف التنفيذي المترجم يقبل أوامر manage.py مباشرة بلا manage.py
    $backend = if ($isClient) { $appRoot } else { Join-Path $appRoot "backend" }
    $all = if ($isClient) { $Arguments } else { @("manage.py") + $Arguments }
    $result = $null
    if ($OnLine) {
        $result = Invoke-ProcessLive -FilePath $python -Arguments $all -WorkingDirectory $backend -Environment (Get-ErpEnvironment) -OnLine $OnLine -TimeoutSec $TimeoutSec
    } else {
        $result = Invoke-Process -FilePath $python -Arguments $all -WorkingDirectory $backend -Environment (Get-ErpEnvironment) -TimeoutSec $TimeoutSec
    }
    if ($null -eq $result) {
        return [pscustomobject]@{ ExitCode = -3; Output = ""; Error = "لم يرجع الأمر أي نتيجة — تحقق من مسار بايثون ومن مجلد المشروع." }
    }
    if ($null -eq $result.PSObject.Properties["Output"]) {
        $result | Add-Member -NotePropertyName Output -NotePropertyValue "" -Force
    }
    if ($null -eq $result.PSObject.Properties["Error"]) {
        $result | Add-Member -NotePropertyName Error -NotePropertyValue "" -Force
    }
    return $result
}

function Test-FrontendBuilt {
    param([string]$AppRoot)
    if (-not $AppRoot) { $AppRoot = Get-AppRoot }
    return (Test-Path -LiteralPath (Join-Path $AppRoot "frontend\dist\index.html") -PathType Leaf)
}

function Build-ErpFrontend {
    <# بناء واجهة React (npm ci ثم npm run build) — يحتاج Node.js على جهاز البناء
       $AppRoot يسمح ببناء واجهة تثبيت غير مجلد الأداة (حالة التحديث). #>
    param([string]$AppRoot = "", [scriptblock]$OnLine, [int]$TimeoutSec = 3600, [switch]$Force)
    $appRoot = if ($AppRoot) { $AppRoot } else { Get-AppRoot }
    $frontend = Join-Path $appRoot "frontend"
    # dist جاهز يعني لا بناء ولا Node ولا npm — نتخطى الخطوة كلها ونقولها صريحة.
    # إلا مع -Force: التحديث ينسخ `src` جديدًا فوق `dist` قديم، فتخطي البناء
    # هناك يعني واجهة قديمة مع باك إند جديد — وهو بالضبط ما نمنعه.
    if (-not $Force -and (Test-FrontendBuilt -AppRoot $appRoot)) {
        if ($OnLine) { & $OnLine "الواجهة موجودة — تخطي البناء." }
        Write-ToolkitLog "الواجهة موجودة — تخطي البناء."
        $existingConfig = Get-ToolkitConfig
        $existingConfig.FrontendBuilt = $true
        Save-ToolkitConfig -Config $existingConfig
        return
    }
    # قبل أي محاولة: لو Node قديم أو ناقص نقول السبب ونتوقف، بدل رسالة فشل عامة.
    # الحد من frontend\package.json نفسه (engines.node) لا من ثابت في الأداة.
    $nodeStatus = Get-NodeRuntimeStatus
    $nodeMinimum = Get-FrontendNodeMinimum -PackageRoot $appRoot
    $nodeProblem = Get-NodeVersionProblem -Status $nodeStatus -Minimum $nodeMinimum
    if ($nodeProblem) { throw ($nodeProblem + " البناء لم يُحاول.") }
    # npm من نسخة الأداة المحمولة أولًا ثم PATH — نفس اللي الفحص لاقاه
    $npmPath = Get-ErpNpmPath -Status $nodeStatus
    if ([string]::IsNullOrWhiteSpace($npmPath)) {
        throw ("npm غير موجود على هذا الجهاز — ثبّت Node " + $nodeMinimum + " أو أحدث، أو استخدم حزمة فيها واجهة مبنية.")
    }
    # عنوان الـ API يُبنى نسبيًا (/api) حتى يعمل من أي جهاز على الشبكة:
    # أي VITE_API_URL عالق في بيئة الأداة سيجعل الواجهة تنادي localhost:8000
    $staleApi = [Environment]::GetEnvironmentVariable("VITE_API_URL", "Process")
    if (-not [string]::IsNullOrEmpty($staleApi)) { [Environment]::SetEnvironmentVariable("VITE_API_URL", $null, "Process") }
    try {
        if ($OnLine) { & $OnLine "تثبيت حزم الواجهة (npm ci) ..." }
        $install = Invoke-ProcessLive -FilePath $npmPath -Arguments @("ci", "--no-audit", "--no-fund") -WorkingDirectory $frontend -OnLine $OnLine -TimeoutSec $TimeoutSec
        if ($install.ExitCode -ne 0) {
            if ($OnLine) { & $OnLine "npm ci فشل — المحاولة بـ npm install ..." }
            $install = Invoke-ProcessLive -FilePath $npmPath -Arguments @("install", "--no-audit", "--no-fund") -WorkingDirectory $frontend -OnLine $OnLine -TimeoutSec $TimeoutSec
            if ($install.ExitCode -ne 0) { throw "فشل تثبيت حزم الواجهة — راجع السجل أعلاه." }
        }
        if ($OnLine) { & $OnLine "بناء الواجهة (npm run build) ..." }
        $build = Invoke-ProcessLive -FilePath $npmPath -Arguments @("run", "build") -WorkingDirectory $frontend -OnLine $OnLine -TimeoutSec $TimeoutSec
        if ($build.ExitCode -ne 0) { throw "فشل بناء الواجهة — راجع السجل أعلاه." }
    } finally {
        if (-not [string]::IsNullOrEmpty($staleApi)) { [Environment]::SetEnvironmentVariable("VITE_API_URL", $staleApi, "Process") }
    }
    if (-not (Test-FrontendBuilt -AppRoot $appRoot)) { throw "انتهى البناء لكن frontend\dist\index.html غير موجود." }
    $config = Get-ToolkitConfig
    $config.FrontendBuilt = $true
    Save-ToolkitConfig -Config $config
    Write-ToolkitLog "تم بناء واجهة React."
    if ($OnLine) { & $OnLine "الواجهة جاهزة." }
}

function Start-ErpBackend {
    param([scriptblock]$OnLine, [int]$WaitSeconds = 90)
    $appRoot = Get-AppRoot
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات»." }
    $config = Get-ToolkitConfig
    $backend = Join-Path $appRoot "backend"
    $log = Get-ErpLogFile -Name "backend"
    $existing = Get-ErpProcessState -Name "backend"
    if ($existing) {
        if ($OnLine) { & $OnLine ("الخلفية تعمل بالفعل (pid " + $existing.pid + ")") }
        return
    }
    if (-not (Test-PortFree -Port $config.BackendPort -BindAddress "127.0.0.1")) {
        throw ("المنفذ " + $config.BackendPort + " مشغول بعملية أخرى — أغلقها أو غيّر منفذ الخلفية من الإعدادات.")
    }
    if ($OnLine) { & $OnLine ("تشغيل الخلفية على المنفذ " + $config.BackendPort + " ...") }
    $isClient = Test-Path -LiteralPath (Join-Path $appRoot "client.json") -PathType Leaf
    if ($isClient) {
        # وضع العميل: الملف التنفيذي يخدم الواجهة والـAPI معًا، وأوامر التشغيل من client.json
        $clientConfig = Get-Content -LiteralPath (Join-Path $appRoot "client.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $serveArgs = @($clientConfig.serve_args)
        if ($serveArgs.Count -eq 0) { $serveArgs = @("serve", "--host", "0.0.0.0", "--port", "{port}") }
        $arguments = @($serveArgs | ForEach-Object { ("$_").Replace("{port}", [string]$config.BackendPort) })
        $workingDir = $appRoot
    } else {
        $arguments = @("manage.py", "runserver", ("127.0.0.1:" + $config.BackendPort), "--noreload")
        $workingDir = $backend
    }
    $process = Start-ErpProcess -FilePath $python -Arguments $arguments -WorkingDirectory $workingDir -LogFile $log -Environment (Get-ErpEnvironment)
    Save-ErpPidFile -Name "backend" -ProcessId $process.Id -Port $config.BackendPort
    $ready = Wait-HttpReady -Url ((Get-ErpBackendUrl) + "/api/modules/activities/") -TimeoutSec $WaitSeconds
    if (-not $ready) {
        $tail = Get-Content -LiteralPath $log -Tail 25 -ErrorAction SilentlyContinue
        throw ("الخلفية لم ترد خلال " + $WaitSeconds + " ثانية. آخر سطور السجل:`n" + (($tail -join "`n")))
    }
    if ($OnLine) { & $OnLine "الخلفية جاهزة." }
}

function Start-ErpFrontend {
    param([scriptblock]$OnLine, [int]$WaitSeconds = 60)
    $appRoot = Get-AppRoot
    if (Test-Path -LiteralPath (Join-Path $appRoot "client.json") -PathType Leaf) {
        # وضع العميل: Django يخدم الواجهة المبنية بنفسه (core/spa.py) - لا عملية ثانية.
        if ($OnLine) { & $OnLine "وضع العميل: الخلفية المترجمة تخدم الواجهة بنفسها." }
        return
    }
    $python = Get-PythonExe
    $config = Get-ToolkitConfig
    $existing = Get-ErpProcessState -Name "frontend"
    if ($existing) {
        if ($OnLine) { & $OnLine ("الواجهة تعمل بالفعل (pid " + $existing.pid + ")") }
        return
    }
    if (-not (Test-FrontendBuilt -AppRoot $appRoot)) { throw "الواجهة غير مبنية — شغّل «بناء الواجهة» أولًا." }
    if (-not (Test-PortFree -Port $config.FrontendPort -BindAddress $config.BindAddress)) {
        throw ("المنفذ " + $config.FrontendPort + " مشغول — أغلق البرنامج الذي يستخدمه أو غيّر منفذ الواجهة.")
    }
    $serverScript = Join-Path $script:ToolkitRoot "py\serve_frontend.py"
    if (-not (Test-Path -LiteralPath $serverScript -PathType Leaf)) { throw "سيرفر الواجهة مفقود: $serverScript" }
    $log = Get-ErpLogFile -Name "frontend"
    $arguments = @(
        $serverScript,
        "--dist", (Join-Path $appRoot "frontend\dist"),
        "--port", [string]$config.FrontendPort,
        "--bind", $config.BindAddress,
        "--backend", (Get-ErpBackendUrl)
    )
    if ($OnLine) { & $OnLine ("تشغيل الواجهة على المنفذ " + $config.FrontendPort + " ...") }
    $process = Start-ErpProcess -FilePath $python -Arguments $arguments -WorkingDirectory $appRoot -LogFile $log -Environment (Get-ErpEnvironment)
    Save-ErpPidFile -Name "frontend" -ProcessId $process.Id -Port $config.FrontendPort
    $ready = Wait-HttpReady -Url ("http://127.0.0.1:" + $config.FrontendPort + "/") -TimeoutSec $WaitSeconds
    if (-not $ready) {
        $tail = Get-Content -LiteralPath $log -Tail 25 -ErrorAction SilentlyContinue
        throw ("الواجهة لم ترد خلال " + $WaitSeconds + " ثانية. آخر سطور السجل:`n" + (($tail -join "`n")))
    }
    if ($OnLine) { & $OnLine "الواجهة جاهزة." }
}

function Start-ErpProcess {
    <# تشغيل عملية خفية مع إعادة توجيه الخرج إلى ملفات سجل #>
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$WorkingDirectory,
        [string]$LogFile,
        [System.Collections.IDictionary]$Environment
    )
    # Start-Process لا يقبل بيئة خاصة (PowerShell 5.1): نضبطها مؤقتًا ثم نعيدها
    $saved = @{}
    if ($Environment) {
        foreach ($key in $Environment.Keys) {
            $saved[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
            [Environment]::SetEnvironmentVariable($key, [string]$Environment[$key], "Process")
        }
    }
    try {
        $parameters = @{
            FilePath               = $FilePath
            ArgumentList           = (ConvertTo-CommandLine -Arguments $Arguments)
            PassThru               = $true
            WindowStyle            = "Hidden"
        }
        if ($WorkingDirectory) { $parameters["WorkingDirectory"] = $WorkingDirectory }
        if ($LogFile) {
            $parameters["RedirectStandardOutput"] = $LogFile
            $parameters["RedirectStandardError"] = ($LogFile -replace '\.log$', '.err.log')
        }
        $process = Start-Process @parameters
    } finally {
        foreach ($key in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($key, $saved[$key], "Process")
        }
    }
    Write-ToolkitLog ("بدأت عملية: {0} {1} (pid {2})" -f $FilePath, ($Arguments -join " "), $process.Id)
    return $process
}

function Stop-ErpServer {
    param([scriptblock]$OnLine)
    foreach ($name in @("frontend", "backend")) {
        $state = Get-ErpProcessState -Name $name
        if ($state) {
            try {
                Stop-Process -Id ([int]$state.pid) -Force -ErrorAction Stop
                if ($OnLine) { & $OnLine ("أُوقفت " + $name + " (pid " + $state.pid + ")") }
                Write-ToolkitLog ("أُوقفت عملية {0} (pid {1})" -f $name, $state.pid)
            } catch {
                if ($OnLine) { & $OnLine ("تعذّر إيقاف " + $name + ": " + $_.Exception.Message) }
            }
        }
        Clear-ErpPidFile -Name $name
    }
    # تنظيف أي بقايا من تشغيلات سابقة (عملية بلا ملف pid)
    try {
        $patterns = @("serve_frontend.py", "manage.py runserver")
        $leftovers = @(Get-CimInstance Win32_Process -Filter "Name like '%python%'" -ErrorAction SilentlyContinue |
            Where-Object { $cmd = $_.CommandLine; $cmd -and ($patterns | Where-Object { $cmd -like ("*" + $_ + "*") }) })
        foreach ($leftover in $leftovers) {
            try {
                Stop-Process -Id $leftover.ProcessId -Force -ErrorAction Stop
                if ($OnLine) { & $OnLine ("أُوقفت عملية قديمة متبقية (pid " + $leftover.ProcessId + ")") }
            } catch { }
        }
    } catch { }
}

function Get-ErpStatus {
    <# حالة شاملة للعرض في الواجهة والتشخيص #>
    $appRoot = Get-AppRoot
    $config = Get-ToolkitConfig
    $envPath = Get-EnvFilePath
    $envValues = Read-EnvFile -Path $envPath
    $envExists = Test-Path -LiteralPath $envPath -PathType Leaf
    $status = [ordered]@{
        AppRoot         = $appRoot
        EnvFile         = $envExists
        EnvPath         = $envPath
        Python          = (Get-PythonExe)
        FrontendBuilt   = (Test-FrontendBuilt -AppRoot $appRoot)
        BackendRunning  = $false
        FrontendRunning = $false
        BackendPort     = $config.BackendPort
        FrontendPort    = $config.FrontendPort
        DatabaseName    = ""
        DatabaseOk      = $false
        DatabaseError   = ""
        ServerVersion   = ""
        Url             = ("http://127.0.0.1:" + $config.FrontendPort + "/")
    }
    $backendState = Get-ErpProcessState -Name "backend"
    $frontendState = Get-ErpProcessState -Name "frontend"
    if ($backendState) {
        $probe = Invoke-HttpProbe -Url ((Get-ErpBackendUrl) + "/api/modules/activities/") -TimeoutSec 3
        $status.BackendRunning = [bool]$probe.Ok
    }
    if ($frontendState) {
        $probe = Invoke-HttpProbe -Url $status.Url -TimeoutSec 3
        $status.FrontendRunning = [bool]$probe.Ok
    }
    if ($envValues.Contains("DATABASE_URL") -and $envValues["DATABASE_URL"]) {
        try {
            $parts = Get-DatabaseUrlParts -Url $envValues["DATABASE_URL"]
            $status.DatabaseName = $parts.Database
            $check = Test-PgAppConnection -Database $parts.Database -User $parts.User -Password $parts.Password -HostName $parts.Host -Port $parts.Port
            $status.DatabaseOk = [bool]$check.Ok
            if ($check.Ok) { $status.ServerVersion = [string]$check.ServerVersion } else { $status.DatabaseError = $check.Error }
        } catch {
            $status.DatabaseError = $_.Exception.Message
        }
    } else {
        $status.DatabaseError = "DATABASE_URL غير مضبوط في .env"
    }
    return [pscustomobject]$status
}

function Open-ErpBrowser {
    param([string]$Url)
    if (-not $Url) { $Url = Get-ErpFrontendUrl -ForBrowser }
    try {
        Start-Process $Url | Out-Null
        Write-ToolkitLog "فتح المتصفح على $Url"
    } catch {
        throw ("تعذّر فتح المتصفح تلقائيًا — افتح الرابط يدويًا: " + $Url)
    }
    return $Url
}
