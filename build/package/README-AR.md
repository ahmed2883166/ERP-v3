# حزمة العميل — البناء والتجميع والفحص

هذه الأدوات تنتج **مجلدًا واحدًا** يُنقل للعميل، بدوسة واحدة على ملف تشغيل في
جذره، بلا سورس بايثون مقروء وبلا Node ولا Python على جهاز العميل.

## المكوّنات

| الملف | الوظيفة |
| --- | --- |
| `build/nuitka/build_backend.py` | يترجم خلفية Django إلى `erp-backend.exe` (Nuitka standalone) |
| `build/package/make_license.py` | يولّد زوج مفاتيح الترخيص ويصدر تراخيص العملاء (أداة البائع) |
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
python build/package/make_license.py init-keys --private-key D:/keys/admrail-license.pem
python build/package/make_license.py issue --private-key D:/keys/admrail-license.pem \
    --customer "اسم العميل" --expires 2027-12-31 --out license/license.json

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
