@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title ERP-v3 — تشغيل البرنامج
rem ملف العميل: يوضع في جذر مجلد البرنامج ويُشغَّل بدوسة واحدة.
cd /d "%~dp0"
set "ROOT=%~dp0"
set "PYEXE=%ROOT%.venv\Scripts\python.exe"
set "PYURL=https://www.python.org/ftp/python/3.12.10/python-3.12.10.exe"
set "TMPD=%TEMP%\erp-v3-run"
set "PGPORT=5433"
if not exist "%TMPD%" mkdir "%TMPD%" >nul 2>&1

echo ==========================================================
echo    ERP-v3 — تشغيل البرنامج
echo ==========================================================
echo.
echo ملاحظة: أي خطوة مكتوب أمامها «تحتاج إنترنت» تنزّل ملفات.
echo كل الخطوات تعمل وحدها — لا تحتاج كتابة أوامر.
echo.

rem ==========================================================
rem  0) صلاحيات المسؤول — تُرفع تلقائيًا عند الحاجة
rem ==========================================================
set "IS_ADMIN=0"
net session >nul 2>&1
if not errorlevel 1 set "IS_ADMIN=1"
if "!IS_ADMIN!"=="1" goto :admin_ok
echo [0/7] رفع صلاحيات المسؤول ...
echo       قد تظهر نافذة تأكيد من ويندوز — اضغط «نعم».
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Start-Process -FilePath '%~f0' -Verb RunAs; exit 0 } catch { exit 1 }" >nul 2>&1
if errorlevel 1 (
    echo.
    echo       تعذّر رفع الصلاحيات تلقائيًا.
    echo       سنكمل الآن. لو احتجنا تثبيت PostgreSQL سنطلب منك
    echo       تشغيل الملف بالزر الأيمن ثم «Run as administrator».
    echo.
) else (
    rem النسخة الجديدة تعمل بصلاحيات المسؤول — هذه النافذة تنتهي.
    exit /b 0
)
:admin_ok
if "!IS_ADMIN!"=="1" echo [0/7] يعمل بصلاحيات المسؤول — جيد.
echo.

rem ==========================================================
rem  1) بايثون 3.12 أو أحدث
rem ==========================================================
echo [1/7] البحث عن بايثون 3.12 أو أحدث ...
set "PY_CMD="
set "PY_WHERE="

py -3.12 -c "import sys; sys.exit(0 if sys.version_info>=(3,12) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py -3.12"
    set "PY_WHERE=py -3.12"
    goto :py_ready
)
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,12) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py -3"
    set "PY_WHERE=py -3"
    goto :py_ready
)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,12) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    set "PY_WHERE=python"
    goto :py_ready
)

echo       بايثون غير موجود على الجهاز — سيُنزَّل ويُثبَّت الآن.
echo       هذه الخطوة تحتاج إنترنت، وحجم التنزيل حوالي ٢٦ ميجابايت،
echo       وتأخذ من دقيقة إلى ثلاث دقائق. لا تُغلق النافذة.
echo.

if exist "%TMPD%\python-installer.exe" del /q "%TMPD%\python-installer.exe" >nul 2>&1
echo       تنزيل مثبّت بايثون الرسمي من python.org ...
curl.exe -L --fail --silent --show-error --output "%TMPD%\python-installer.exe" "%PYURL%" >nul 2>&1
if errorlevel 1 (
    echo       تعذّر التنزيل بأداة curl — المحاولة بأداة PowerShell ...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -Uri '%PYURL%' -OutFile '%TMPD%\python-installer.exe' -UseBasicParsing; exit 0 } catch { exit 1 }" >nul 2>&1
)
if not exist "%TMPD%\python-installer.exe" (
    echo.
    echo [خطأ] تعذّر تنزيل مثبّت بايثون.
    echo تأكد من اتصال الإنترنت، أو نزّل المثبّت يدويًا من:
    echo    https://www.python.org/downloads/windows/
    echo واختر Python 3.12 ثم شغّل هذا الملف من جديد.
    goto :fail
)
echo       التنزيل تم. جارٍ التثبيت الصامت — قد تظهر نافذة تقدم ثم تختفي.
start /wait "" "%TMPD%\python-installer.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_launcher=1 InstallLauncherAllUsers=0
set "PYRC=!errorlevel!"
if not "!PYRC!"=="0" if not "!PYRC!"=="3010" (
    echo.
    echo [خطأ] فشل تثبيت بايثون — رمز النتيجة: !PYRC!
    echo جرّب تشغيل هذا الملف بالزر الأيمن ثم «تشغيل كمسؤول»،
    echo أو ثبّت بايثون يدويًا من https://www.python.org/downloads/windows/
    goto :fail
)

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PY_CMD=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    set "PY_WHERE=Python312 في مجلد المستخدم"
    goto :py_ready
)
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" (
    set "PY_CMD=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    set "PY_WHERE=Python313 في مجلد المستخدم"
    goto :py_ready
)
if exist "%ProgramFiles%\Python312\python.exe" (
    set "PY_CMD=%ProgramFiles%\Python312\python.exe"
    set "PY_WHERE=Python312 في Program Files"
    goto :py_ready
)

echo.
echo [خطأ] تم التثبيت لكن لم يُعثر على python.exe في مكانه المعتاد.
echo اقفل هذه النافذة وافتحها من جديد — بعدها سيتعرّف على بايثون.
goto :fail

:py_ready
echo       بايثون موجود وجاهز — المصدر: !PY_WHERE!

rem ==========================================================
rem  2) Node.js
rem ==========================================================
echo [2/7] البحث عن Node.js ...
where node >nul 2>&1
if errorlevel 1 (
    echo.
    echo [خطأ] Node.js غير مثبّت على هذا الجهاز، وهو مطلوب للواجهة.
    echo نزّله من: https://nodejs.org/en/download — اختر النسخة LTS.
    echo بعد التثبيت اقفل هذه النافذة وشغّل الملف من جديد.
    echo تنزيل Node.js يحتاج إنترنت.
    goto :fail
)
for /f "delims=" %%v in ('node --version 2^>^&1') do set "NODEVER=%%v"
echo       موجود: !NODEVER!

rem ==========================================================
rem  3) البيئة الافتراضية
rem ==========================================================
if exist "%PYEXE%" (
    echo [3/7] البيئة الافتراضية .venv موجودة — تخطّي الإنشاء.
) else (
    echo [3/7] إنشاء البيئة الافتراضية .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo.
        echo [خطأ] تعذّر إنشاء .venv.
        echo تأكد أن مجلد المشروع ليس للقراءة فقط.
        goto :fail
    )
)
if not exist "%PYEXE%" (
    echo.
    echo [خطأ] لم يُعثر على .venv\Scripts\python.exe.
    echo احذف مجلد .venv ثم شغّل الملف من جديد.
    goto :fail
)

rem ==========================================================
rem  4) مكتبات الخلفية والواجهة
rem ==========================================================
echo [4/7] تثبيت مكتبات الخلفية — تحتاج إنترنت أول مرة، وتأخذ عدة دقائق ...
"%PYEXE%" -m pip install --upgrade pip --quiet >nul 2>&1
"%PYEXE%" -m pip install -r "%ROOT%requirements.txt" --quiet
if errorlevel 1 (
    echo.
    echo [خطأ] تعذّر تثبيت مكتبات الخلفية.
    echo الأسباب الشائعة: لا يوجد إنترنت، أو انقطاع أثناء التنزيل.
    echo أعد تشغيل الملف — سيكمل من حيث توقف.
    goto :fail
)

if exist "%ROOT%frontend\node_modules" (
    echo [5/7] مكتبات الواجهة مثبّتة بالفعل — تخطّي npm install.
) else (
    echo [5/7] تثبيت مكتبات الواجهة — تحتاج إنترنت، وتأخذ عدة دقائق ...
    pushd "%ROOT%frontend"
    call npm install --no-audit --no-fund
    if errorlevel 1 (
        popd
        echo.
        echo [خطأ] تعذّر تثبيت مكتبات الواجهة.
        echo تأكد من اتصال الإنترنت وأن Node.js نسخة 20 أو أحدث.
        goto :fail
    )
    popd
)

rem ==========================================================
rem  5) PostgreSQL — استخدام الموجود أو تثبيت صامت
rem ==========================================================
echo [6/7] البحث عن PostgreSQL ...
call :find_psql
if defined PSQL goto :pg_found
call :install_postgres
if errorlevel 1 goto :fail
call :find_psql
if not defined PSQL (
    echo.
    echo [خطأ] تم تثبيت PostgreSQL لكن أداة psql لم تُعثر عليها.
    echo اقفل هذه النافذة وافتحها من جديد ثم شغّل الملف مرة أخرى.
    goto :fail
)
goto :pg_ready

:pg_found
echo       PostgreSQL موجود على الجهاز — لن يُثبَّت شيء ولن يتغيّر أي إعداد.
goto :pg_check_port

:pg_ready
:pg_check_port
set "PGLIVE="
call :probe_port 5433
if not defined PGLIVE call :probe_port 5432
if not defined PGLIVE (
    echo       الخدمة لا تستجيب — محاولة تشغيلها تلقائيًا ...
    for %%S in (postgresql-x64-19 postgresql-x64-18 postgresql-x64-17 postgresql-x64-16 postgresql-x64-15) do (
        net start %%S >nul 2>&1
    )
    timeout /t 5 >nul
    call :probe_port 5433
    if not defined PGLIVE call :probe_port 5432
)
if not defined PGLIVE (
    echo.
    echo [خطأ] PostgreSQL مثبّت لكنه لا يستجيب على المنفذ 5433 ولا 5432.
    echo شغّل خدمة PostgreSQL من: services.msc ثم أعد تشغيل هذا الملف.
    echo لو مثبّت على منفذ آخر، افتح ملف .env وعدّل DATABASE_URL.
    goto :fail
)
set "PGPORT=!PGLIVE!"
echo       PostgreSQL يستجيب على المنفذ !PGPORT! .

rem ==========================================================
rem  6) قاعدة البيانات وملف .env
rem ==========================================================
if exist "%ROOT%.env" (
    echo [7/7] تثبيت قائم: ملف .env موجود — لن نغيّر أي إعداد فيه.
    echo       تنبيه: تأكد أن DEBUG=false وأن ALLOWED_HOSTS لا تحوي * قبل
    echo       تشغيل البرنامج عند عميل.
    set "PENDING="
    pushd "%ROOT%backend"
    for /f "delims=" %%m in ('"%PYEXE%" manage.py showmigrations --plan 2^>nul ^| findstr /c:"[ ]"') do set "PENDING=1"
    popd
    if not defined PENDING (
        echo       لا توجد تحديثات معلّقة على قاعدة البيانات — تشغيل مباشر.
        goto :run
    )
    echo.
    echo       يوجد تحديث على قاعدة البيانات. قبل أي تغيير نأخذ نسخة
    echo       احتياطية كاملة، ولو فشلت يتوقف كل شيء.
    call :backup_db
    if errorlevel 1 goto :fail
    echo.
    set "GOMIG="
    set /p "GOMIG=      تحديث جداول قاعدة البيانات الآن؟ اكتب y للمتابعة، أو Enter للتشغيل فقط: "
    if /i not "!GOMIG!"=="y" (
        echo       تم تخطّي التحديث — لم يتغيّر أي شيء في قاعدة البيانات.
        goto :run
    )
    goto :migrate
)

echo [7/7] إعداد أول مرة: قاعدة البيانات وملف .env
set "PGSUPERPASS="
if defined PGGENERATED set "PGSUPERPASS=!PGGENERATED!"
if not defined PGSUPERPASS (
    echo.
    echo       PostgreSQL كان مثبّتًا على الجهاز قبل هذا الملف، فلا نعرف
    echo       كلمة سر مستخدم postgres. اكتبها مرة واحدة هنا لإنشاء
    echo       قاعدة البيانات، ولن تُطلب منك مرة أخرى.
    set /p "PGSUPERPASS=      كلمة سر postgres: "
)
if "!PGSUPERPASS!"=="" (
    echo.
    echo [خطأ] كلمة سر postgres مطلوبة لإنشاء القاعدة. لم يُكتب أي شيء.
    goto :fail
)
set "PGPASSWORD=!PGSUPERPASS!"

set "ERPPASS="
for /f "delims=" %%p in ('"%PYEXE%" -c "import secrets;print(secrets.token_urlsafe(24))"') do set "ERPPASS=%%p"
if "!ERPPASS!"=="" (
    echo.
    echo [خطأ] تعذّر توليد كلمة سر لمستخدم قاعدة البيانات.
    goto :fail
)

echo       إنشاء مستخدم قاعدة البيانات erp ...
"!PSQL!" -U postgres -h localhost -p !PGPORT! -d postgres -v ON_ERROR_STOP=1 -c "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='erp') THEN CREATE ROLE erp LOGIN PASSWORD '!ERPPASS!' CREATEDB; ELSE ALTER ROLE erp WITH LOGIN PASSWORD '!ERPPASS!' CREATEDB; END IF; END $$;" >nul 2>&1
if errorlevel 1 (
    echo.
    echo [خطأ] تعذّر إنشاء مستخدم قاعدة البيانات.
    echo تأكد أن كلمة سر postgres صحيحة وأن المنفذ !PGPORT! هو منفذ PostgreSQL.
    set "PGPASSWORD="
    goto :fail
)

set "DBEXISTS="
"!PSQL!" -U postgres -h localhost -p !PGPORT! -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='erp_v3'" > "%TMPD%\dbcheck.txt" 2>nul
findstr /c:"1" "%TMPD%\dbcheck.txt" >nul 2>&1
if not errorlevel 1 set "DBEXISTS=1"
if "!DBEXISTS!"=="1" (
    echo       قاعدة erp_v3 موجودة — تخطّي الإنشاء.
) else (
    echo       إنشاء قاعدة erp_v3 ...
    "!PSQL!" -U postgres -h localhost -p !PGPORT! -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE erp_v3 OWNER erp" >nul 2>&1
    if errorlevel 1 (
        echo.
        echo [خطأ] تعذّر إنشاء قاعدة erp_v3.
        set "PGPASSWORD="
        goto :fail
    )
)
set "PGPASSWORD="

set "SECRET="
for /f "delims=" %%s in ('"%PYEXE%" -c "import secrets;print(secrets.token_urlsafe(50))"') do set "SECRET=%%s"
set "BACKUPKEY="
for /f "delims=" %%k in ('"%PYEXE%" -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"') do set "BACKUPKEY=%%k"
if "!SECRET!"=="" (
    echo.
    echo [خطأ] تعذّر توليد مفتاح الأمان.
    goto :fail
)

> "%ROOT%.env" echo # ملف البيئة — أُنشئ تلقائيًا بواسطة تشغيل-البرنامج.bat
>> "%ROOT%.env" echo # احتفظ بنسخة من BACKUP_ENCRYPTION_KEY خارج الجهاز: بدونه لا تُستعاد النسخ الاحتياطية.
>> "%ROOT%.env" echo.
>> "%ROOT%.env" echo DATABASE_URL=postgres://erp:!ERPPASS!@localhost:!PGPORT!/erp_v3
>> "%ROOT%.env" echo SECRET_KEY=!SECRET!
>> "%ROOT%.env" echo DEBUG=true
>> "%ROOT%.env" echo ALLOWED_HOSTS=localhost,127.0.0.1
>> "%ROOT%.env" echo CORS_ALLOWED_ORIGINS=http://localhost:5173
>> "%ROOT%.env" echo BACKUP_ENCRYPTION_KEY=!BACKUPKEY!
>> "%ROOT%.env" echo VITE_API_URL=http://localhost:8000/api
echo       تم إنشاء ملف .env.

:migrate
echo.
echo تهيئة جداول قاعدة البيانات — قد تأخذ دقيقة ...
pushd "%ROOT%backend"
"%PYEXE%" manage.py migrate --noinput
if errorlevel 1 (
    popd
    echo.
    echo [خطأ] فشل تهيئة الجداول.
    echo تأكد أن PostgreSQL يعمل وأن DATABASE_URL في ملف .env صحيح.
    echo تفاصيل الخطأ مطبوعة أعلى هذه الرسالة.
    goto :fail
)
popd

rem ==========================================================
rem  7) التشغيل
rem ==========================================================
:run
echo.
echo ==========================================================
echo    تشغيل البرنامج — لا تُغلق هذه النافذة
echo ==========================================================
echo.
echo الواجهة ستفتح على: http://localhost:5173
echo الخلفية تعمل على:  http://localhost:8000
echo للإيقاف: أغلق هذه النافذة.
echo.

start "" cmd /c "timeout /t 12 >nul & start "" http://localhost:5173"

pushd "%ROOT%backend"
start "ERP-v3 — الخلفية" /min "%PYEXE%" manage.py runserver 127.0.0.1:8000
popd

pushd "%ROOT%frontend"
call npm run dev
popd

echo.
echo توقّف تشغيل الواجهة. لو ظهر خطأ أعلى هذه الرسالة، اقرأه ثم أعد التشغيل.
pause
exit /b 0

rem ==========================================================
rem  إجراءات مساعدة
rem ==========================================================
:find_psql
set "PSQL="
where psql >nul 2>&1
if not errorlevel 1 set "PSQL=psql"
if defined PSQL exit /b 0
for /d %%d in ("C:\Program Files\PostgreSQL\*") do (
    if exist "%%d\bin\psql.exe" set "PSQL=%%d\bin\psql.exe"
)
exit /b 0

:probe_port
set "PGLIVE="
set "PGREADY="
where pg_isready >nul 2>&1
if not errorlevel 1 (
    pg_isready -h localhost -p %~1 >nul 2>&1
    if not errorlevel 1 set "PGREADY=1"
)
if not defined PGREADY (
    for /d %%d in ("C:\Program Files\PostgreSQL\*") do (
        if exist "%%d\bin\pg_isready.exe" (
            "%%d\bin\pg_isready.exe" -h localhost -p %~1 >nul 2>&1
            if not errorlevel 1 set "PGREADY=1"
        )
    )
)
if defined PGREADY set "PGLIVE=%~1"
exit /b 0

:install_postgres
echo.
echo ----------------------------------------------------------
echo  PostgreSQL غير موجود — سيُنزَّل ويُثبَّت الآن
echo ----------------------------------------------------------
echo.
echo  هذه الخطوة تحتاج إنترنت، وحجم التنزيل حوالي ٣٥٠ ميجابايت،
echo  وتأخذ من خمس إلى خمس عشرة دقيقة حسب سرعة الاتصال.
echo.
if not "!IS_ADMIN!"=="1" (
    echo [خطأ] تثبيت PostgreSQL يحتاج صلاحيات المسؤول.
    echo دوس كليك يمين على هذا الملف واختار «Run as administrator»
    echo ثم شغّله من جديد — سيكمل من هذه الخطوة.
    exit /b 1
)

set "PGGENERATED="
for /f "delims=" %%g in ('"%PYEXE%" -c "import secrets;print(secrets.token_urlsafe(18))"') do set "PGGENERATED=%%g"
if "!PGGENERATED!"=="" (
    echo [خطأ] تعذّر توليد كلمة سر مستخدم postgres.
    exit /b 1
)

if exist "%TMPD%\pg-installer.exe" del /q "%TMPD%\pg-installer.exe" >nul 2>&1
set "PGOK="
for %%V in (16.16-1 16.10-1 16.4-1) do (
    if not defined PGOK (
        echo  تنزيل مثبّت PostgreSQL %%V من EDB ...
        curl.exe -L --fail --silent --show-error --output "%TMPD%\pg-installer.exe" "https://get.enterprisedb.com/postgresql/postgresql-%%V-windows-x64.exe" >nul 2>&1
        if not errorlevel 1 set "PGOK=%%V"
    )
)
if not defined PGOK (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -Uri 'https://get.enterprisedb.com/postgresql/postgresql-16.16-1-windows-x64.exe' -OutFile '%TMPD%\pg-installer.exe' -UseBasicParsing; exit 0 } catch { exit 1 }" >nul 2>&1
    if not errorlevel 1 set "PGOK=16.16-1"
)
if not defined PGOK (
    echo.
    echo [خطأ] تعذّر تنزيل مثبّت PostgreSQL.
    echo نزّله يدويًا من: https://www.enterprisedb.com/downloads/postgres-postgresql-downloads
    echo اختر إصدار 16 لنظام Windows x86-64، وثبّته على المنفذ 5433،
    echo ثم شغّل هذا الملف من جديد.
    exit /b 1
)

echo  التنزيل تم. جارٍ التثبيت الصامت على المنفذ !PGPORT! — لا تُغلق النافذة.
start /wait "" "%TMPD%\pg-installer.exe" --mode unattended --unattendedmodeui none --superpassword "!PGGENERATED!" --serverport !PGPORT! --enable-components server,commandlinetools --disable-components pgAdmin,stackbuilder
set "PGRC=!errorlevel!"
if not "!PGRC!"=="0" (
    echo.
    echo [خطأ] فشل تثبيت PostgreSQL — رمز النتيجة: !PGRC!
    echo جرّب تشغيل هذا الملف كمسؤول مرة أخرى، أو ثبّت PostgreSQL يدويًا
    echo من https://www.enterprisedb.com/downloads/postgres-postgresql-downloads
    exit /b 1
)
echo.
echo ==========================================================
echo  كلمة سر مستخدم postgres — احفظها الآن في مكان آمن
echo ==========================================================
echo.
echo     !PGGENERATED!
echo.
echo  هذه هي المرة الوحيدة التي تُعرض فيها. لن تُكتب في أي ملف
echo  داخل المشروع، وستحتاجها فقط لو أردت إدارة قاعدة البيانات يدويًا.
echo.
pause
echo  انتظار جاهزية خدمة PostgreSQL ...
timeout /t 20 >nul
exit /b 0

:fail
echo.
echo ----------------------------------------------------------
echo    توقّف التشغيل بسبب الخطأ أعلاه — لم يكمل أي خطوة تالية.
echo ----------------------------------------------------------
echo.
pause
exit /b 1


rem ==========================================================
rem  إجراءات النسخ الاحتياطي
rem ==========================================================
:find_pg_dump
set "PGDUMP="
where pg_dump >nul 2>&1
if not errorlevel 1 set "PGDUMP=pg_dump"
if defined PGDUMP exit /b 0
for /d %%d in ("C:\Program Files\PostgreSQL\*") do (
    if exist "%%d\bin\pg_dump.exe" set "PGDUMP=%%d\bin\pg_dump.exe"
)
exit /b 0

:backup_db
set "BACKUPDIR=%ROOT%backups"
if not exist "%BACKUPDIR%" mkdir "%BACKUPDIR%" >nul 2>&1
call :find_pg_dump
if not defined PGDUMP (
    echo [خطأ] أداة pg_dump غير موجودة — لا يمكن أخذ نسخة احتياطية.
    echo ثبّت أدوات PostgreSQL أو أضف مجلد bin إلى PATH، ثم أعد التشغيل.
    exit /b 1
)
set "DBPARTS="
for /f "delims=" %%u in ('"%PYEXE%" -c "import re,pathlib;t=pathlib.Path(r'%ROOT%.env').read_text(encoding='utf-8',errors='replace');m=re.search(r'^DATABASE_URL=postgres(?:ql)?://([^:]+):([^@]*)@([^:/]+):(\d+)/([A-Za-z0-9_]+)',t,re.M);print('|'.join(m.groups()) if m else '')"') do set "DBPARTS=%%u"
if not defined DBPARTS (
    echo [خطأ] تعذّر قراءة بيانات قاعدة البيانات من ملف .env.
    echo تأكد أن سطر DATABASE_URL موجود بالصيغة: postgres://user:pass@host:port/db
    exit /b 1
)
for /f "tokens=1-5 delims=|" %%a in ("!DBPARTS!") do (
    set "DBUSER=%%a"
    set "DBPASS=%%b"
    set "DBHOST=%%c"
    set "DBPORT=%%d"
    set "DBNAME=%%e"
)
set "STAMP="
for /f "delims=" %%t in ('"%PYEXE%" -c "import datetime;print(datetime.datetime.now().strftime('%%Y%%m%%d-%%H%%M%%S'))"') do set "STAMP=%%t"
if "!STAMP!"=="" set "STAMP=backup"
set "BACKUPFILE=!BACKUPDIR!\!DBNAME!_!STAMP!.dump"
set "PGPASSWORD=!DBPASS!"
echo       قاعدة البيانات: !DBNAME! على !DBHOST!:!DBPORT!
echo       إنشاء نسخة احتياطية ...
"%PGDUMP%" -h !DBHOST! -p !DBPORT! -U !DBUSER! -Fc -f "!BACKUPFILE!" "!DBNAME!"
if errorlevel 1 (
    set "PGPASSWORD="
    echo.
    echo [خطأ] فشل إنشاء النسخة الاحتياطية — لن يكمل التحديث.
    echo تأكد أن PostgreSQL يعمل، وأن pg_dump من نفس إصدار الخادم.
    echo لم يتغيّر أي شيء في قاعدة البيانات.
    exit /b 1
)
set "PGPASSWORD="
for %%f in ("!BACKUPFILE!") do set "BACKUPSIZE=%%~zf"
echo       تم: !BACKUPFILE! — الحجم: !BACKUPSIZE! بايت.
exit /b 0
