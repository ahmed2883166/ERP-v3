# حزمة العميل — البناء والتجميع والفحص

هذه الأدوات تنتج **مجلدًا واحدًا** يُنقل للعميل، بدوسة واحدة على ملف تشغيل في
جذره، بلا سورس بايثون مقروء وبلا Node ولا Python على جهاز العميل.

## قواعد التسليم (١٨ ديسمبر ٢٠٢٦)

* **الحزمة تُسلَّم بلا `.env`.** الأسرار تُولَّد على جهاز العميل في
  `Install-Admrail.cmd`. `--with-env` لبناء جهاز المالك وحده، و
  `verify_package.py` يرفض أي حزمة تحوي `.env` (إلا بـ`--allow-env`).
  السبب: `.env` فيه مفتاح تشفير الحقول ومفتاح النسخ؛ تسليمه يشارك مفاتيح
  جهاز المالك مع كل عميل، وفك ZIP فوق تثبيت قائم يمسح مفاتيح العميل فيصبح
  ما شُفّر بها غير مقروء ونسخه غير قابلة للاستعادة.
* **المثبّت داخل الحزمة** (`Install-Admrail.cmd` + `install-admrail.ps1`)،
  ويعمل بـ`erp-backend.exe` بلا Python.
* **لا إعادة بناء فوق تثبيت حي:** `package_client.py` يرفض أي مجلد فيه
  `system\.env` أو `system\versions` أو `system\pgdata` حتى مع `--replace`.
* **الترخيص الغائب تحذير لا فشل:** الحزمة بلا ترخيص تفتح بوضع القراءة فقط،
  وبيانات العميل مقروءة ومنسوخة (قرار أحمد ١٧ ديسمبر).

## المكوّنات

| الملف | الوظيفة |
| --- | --- |
| `build/nuitka/build_backend.py` | يترجم خلفية Django إلى `erp-backend.exe` (Nuitka standalone) |
| `build/package/owner_license_tool.py` | **أداة المالك الوحيدة** لإصدار التراخيص: تولّد زوج المفاتيح وتحفظ الخاص مشفّرًا، وتُصدر `license.json` |
| `build/package/make_license.py` | **قديمة — لا تُستخدم.** تحفظ المفتاح الخاص ملفًا صريحًا بلا تشفير، وتُنشئ زوجًا مستقلًا؛ خلطها مع الأداة الحالية ينتج مفتاحًا عامًا لا يطابق توقيع الترخيص |
| `build/package/package_client.py` | يجمّع مخرج البناء + `frontend/dist` في مجلد التوزيع |
| `build/package/verify_package.py` | قائمة تحقق: لا سورس، لا أسرار، هيكل، ترخيص، وتشغيل فعلي |
| `build/package/templates/` | `.env` وملفات التشغيل وتعليمات العميل |

## المتطلبات

* **الخلفية**: Python 3.12 (64-bit) + `pip install -r requirements.txt nuitka==4.4.3 ordered-set zstandard tzdata`.
  * ويندوز: MinGW64 ينزّله Nuitka تلقائيًا، أو MSVC إن كان مثبتًا (`--windows-compiler msvc`).
  * لينكس: `patchelf` مطلوب لوضع `--standalone` (حزمة النظام أو نسخة ثابتة على `PATH`)، ومُترجم C (`gcc`).
* **الواجهة**: Node.js + `npm ci && npm run build` في `frontend/`.
* **قاعدة بيانات للفحص**: PostgreSQL (أي إصدار حديث) وقاعدة **فارغة مخصصة للتجربة**.

## البناء خطوة بخطوة

```bash
# 1) الواجهة
cd frontend && npm ci && npm run build && cd ..

# 2) الخلفية المترجمة
python build/nuitka/build_backend.py --jobs 4 --vendor-pyc
#    المخرج: build/nuitka/out/erp_entry.dist

# 3) الترخيص (مرة واحدة عند بدء البيع، ثم أعد بناء الخلفية ليحمل المفتاح العام)
python build/package/owner_license_tool.py init-keys \
    --vault D:/keys/owner-license-key.enc --public-out D:/keys/public-key.pem
python build/package/owner_license_tool.py issue --vault D:/keys/owner-license-key.enc \
    --customer "اسم العميل" --expires 2027-12-31 --out license/license.json
#    الأداة الوحيدة لإصدار التراخيص هي owner_license_tool.py — لا تستخدم make_license.py.

# 4) التجميع
python build/package/package_client.py \
    --backend-dist build/nuitka/out/erp_entry.dist \
    --out dist-client/AdmrailERP \
    --license license/license.json --zip

# 5) الفحص قبل التسليم (قاعدة تجريبية فقط)
python build/package/verify_package.py --dir dist-client/AdmrailERP --smoke \
    --database-url postgresql://erp:pass@127.0.0.1:5432/erp_smoke
```

## ما يفعله ملف التشغيل عند العميل

`Start-Admrail.cmd` (ويندوز) أو `start-erp.sh` (لينكس) بالترتيب:

1. يقرأ `.env` من جذر الحزمة.
2. يفحص الترخيص: `erp-backend license_check` — توقيع ECDSA P-256 بالمفتاح العام
   المترجم داخل الخلفية، ثم تاريخ الانتهاء، ثم ارتباط الجهاز إن كان الترخيص
   مرتبطًا بجهاز.
3. يضبط مسارات الحزمة (`FRONTEND_DIST`, `ERP_STATIC_ROOT`, `ERP_MEDIA_ROOT`,
   `BACKUP_DIR`, `ENV_FILE`) حتى لا تعتمد الخلفية على مسار البناء.
4. `migrate --noinput` — التحديث لا يحتاج خطوة يدوية بعد أي إصدار.
5. `collectstatic --noinput` مرة واحدة (ملفات لوحة الإدارة).
6. `serve --host 127.0.0.1 --port <PORT>` ثم يفتح المتصفح.
7. أي فشل: رسالة عربية تشرح السبب وما يُفعل، وسجل في `logs/`.

## قيود يجب أن تُقال للعميل بصراحة

* **الخلفية مترجمة، لا مشفّرة.** كود المشروع يخرج كود آلة داخل الملف التنفيذي،
  لكن مكتبات الطرف الثالث (Django وDRF وpsycopg…) تُوزّع `.pyc`، وهي قابلة
  للتفكيك فنيًا. الترجمة ترفع كلفة النسخ، ولا تمنع الهندسة العكسية.
* **فحص الترخيص داخل البرنامج نفسه**: ملف التشغيل يفحص الترخيص قبل الخادم،
  وبوابة `core/license_gate.py` تفحصه أيضًا على كل طلب HTTP: أي طلب وترخيص
  البرنامج غير سارٍ (غائب، معدّل، منتهٍ، أو لجهاز آخر) يُرد بـ503 ورسالة
  عربية، فلا تعمل الشاشات ولا الـAPI بتشغيل
  `backend\erp-backend.exe serve` مباشرة. الاستثناءات مقصودة: `DEBUG=true`
  (تطوير)، و`manage.py test`، وأوامر الإدارة (`migrate`، `collectstatic`،
  `license_check`)، ومفتاح الإيقاف الصريح `LICENSE_ENFORCEMENT=off`، وكلها
  تحتاج تعديل `.env` أو تشغيلًا يدويًا — لا تُفعّل ترخيصًا صحيحًا.
* **`.env` مقروء للعميل** بالضرورة: فيه كلمة سر قاعدة بياناته. لا تُوضع فيه
  أسرار المورّد (مفتاح الترخيص الخاص لا يدخل الحزمة أبدًا).
* **HTTP محلي بلا TLS**: لذلك `SECURE_COOKIES=false` و`SESSION_COOKIE_SAMESITE=Lax`.
  فتح البرنامج على الشبكة (لا على 127.0.0.1) يحتاج شهادة HTTPS أو يُقرأ بكلمة
  السر على الشبكة.

## إصدار التراخيص عند المالك (أداة المالك فقط — لا تدخل حزمة العميل)

المفتاح الخاص **لا يُحفظ في المستودع ولا في الحزمة ولا يُرسل على أي قناة**.
يبقى على جهاز المالك مشفّرًا بكلمة سر يعرفها هو وحده، والمفتاح العام وحده
هو ما يُزرع في `backend/core/license_key.py` ويُبنى في الحزمة.

> **قاعدة واحدة:** المفتاح العام يُولَّد من نفس الأداة التي تُصدر الترخيص —
> `owner_license_tool.py`. `make_license.py` أداة قديمة (تحفظ المفتاح الخاص
> ملفًا صريحًا بلا تشفير) وكل تشغيل لها يُنشئ زوجًا مختلفًا، فأي ترخيص يُوقَّع
> بها لن يطابق مفتاحًا عامًا وُلّد بالأداة الحالية، والعكس صحيح.

### مرة واحدة: توليد الزوج على جهاز المالك

```bat
python build\package\owner_license_tool.py init-keys ^
    --vault C:\AdmrailKeys\owner-license-key.enc ^
    --public-out C:\AdmrailKeys\public-key.pem
```

* يسأل عن كلمة سر (وتأكيدها) — تُكتب على الطرفية فقط، ولا تظهر في سجل الأوامر.
* يحفظ المفتاح الخاص مشفّرًا (Fernet + PBKDF2-SHA256، 480 ألف تكرار، مِلح لكل ملف)
  في `--vault`، ولا يترك أي نسخة غير مشفّرة.
* يطبع المفتاح العام (وبصمته) ويكتبه في `--public-out` إن مُرّر.
* **المفتاح العام ليس سرًّا**: انسخه كما هو وزرعه في `backend/core/license_key.py`
  ثم ابنِ الحزمة. تغييره يلغي كل ترخيص صادر بالمفتاح السابق.

بعد ذلك، لإعادة طباعة المفتاح العام في أي وقت: `owner_license_tool.py show-public --vault ...`

### إصدار ترخيص لعميل

```bat
set ADMRAIL_KEY_VAULT=C:\AdmrailKeys\owner-license-key.enc
python build\package\owner_license_tool.py issue ^
    --customer "شركة النقل الثقيل" --duration year ^
    --branches 3 --users 10 --out license\license.json
```

| الخيار | المعنى |
|---|---|
| `--duration month\|year` | مدة من تاريخ الإصدار (افتراضيًا سنة) |
| `--expires 2027-12-31` | تاريخ انتهاء مخصص |
| `--no-expiry` | ترخيص بلا انتهاء |
| `--branches N` / `--users N` | حدود (0 أو تركها = بلا حد) |
| `--activities retail,accounting` | أنشطة مسموحة (تركها = كل الأنشطة) |
| `--machine <id>` | ربط الترخيص بجهاز واحد (تركه = أي جهاز) |

الأداة تسأل كلمة سر المفتاح عند الإصدار. الناتج `license.json` يُوضع في مجلد
`license` بجوار ملف تشغيل العميل (أو أي مسار في `ERP_LICENSE_FILE`).

### ما يتحقق منه البرنامج

* توقيع المفتاح بالمفتاح العام المبني في الحزمة — أي تعديل في الملف أو توقيع
  بمفتاح آخر يُرفض.
* تاريخ الانتهاء (بتاريخ القاهرة) — المنتهي يُرفض حتى لو التوقيع صحيح.
* الجهاز إن حُدّد في الترخيص (`ERP_MACHINE_ID`).
* حدود الفروع والمستخدمين عند الإضافة، والأنشطة عند إنشاء الشركة.

### اختبار المسار قبل التسليم

على جهاز به الحزمة: `LICENSE_ENFORCEMENT=on` و`DEBUG=false` وملف ترخيص صادر
بالأداة، ثم: إعداد شركة جديدة (يقبل)، فتح شاشة (البوابة تسمح)، محاولة فرع
زائد ومستخدم زائد (تُرفض)، ترخيص منتهٍ (يُرفض)، ترخيص موقّع بمفتاح آخر (يُرفض).
