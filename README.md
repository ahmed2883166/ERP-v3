# ERP-v3 — نظام محاسبي موديولار على نمط أودو

نظام ERP عربي (RTL) يخدم أي نشاط تجاري: **تجزئة، خدمات، نقل بضائع، طبي، مقاولات** —
بنظام موديولات يُفعَّل حسب النشاط الذي تختاره الشركة، وقاعدة بيانات واحدة،
ونواة محاسبية واحدة هي مصدر الحقيقة لكل القيود.

> **الحالة: المرحلة 1 مكتملة** — النواة + المحاسبة + الخزينة + الشركاء + التجزئة كاملة،
> والخدمات والنقل والطبي والمقاولات كموديولات أساسية (CRUD)، وموديول الصلاحيات كامل،
> وموديول مطعم مثال يثبت سهولة إضافة نشاط جديد. 33 اختبارًا خلفيًا تمر جميعها.

---

## الإصدارات المثبّتة (Verified latest stable — 2026-12-03)

| المكوّن | الإصدار |
|---|---|
| Python | **3.14** (هدف التشغيل — انظر Docker) |
| Django | **6.1.4** |
| Django REST Framework | **3.18.3** |
| django-cors-headers | **4.9.0** |
| PostgreSQL | **19** (أحدث إصدار مستقر، صدر 2026-11-19، مدعوم حتى نوفمبر 2031) |
| Node.js | **24 LTS** |
| React / react-dom | **19.3.1** |
| TypeScript | **7.0.2** |
| Vite | **8.4.1** |
| @vitejs/plugin-react | **6.3.1** |

الإصدارات مثبّتة بدقة (`==` في `requirements.txt`، وبدون `^`/`~` في `frontend/package.json`)
ليكون البناء قابلًا لإعادة الإنتاج. ملاحظة: بيئة التطوير الحالية تعمل بـ Python 3.12،
والإصدار المستهدف للإنتاج هو 3.14 عبر Docker.

---

## التشغيل — وضعان بنفس الكود

المشروع نفسه يعمل في وضعين، والاختيار بالملف والإعدادات فقط —
لا كود مختلف، لا نسخة ثانية:

| | الشبكة المحلية (LAN) | السحابة (VPS) |
|---|---|---|
| الملف | `docker-compose.yml` | `docker-compose.cloud.yml` |
| العنوان | `http://<IP-السيرفر>/` | `https://<DOMAIN>/` |
| HTTPS | لا (شبكة داخلية) | تلقائي عبر Caddy (Let's Encrypt) |
| الخلفية | runserver على `0.0.0.0:8000` | gunicorn × 3 عمال |
| قاعدة البيانات | PostgreSQL 19 (نفسها) | PostgreSQL 19 (نفسها) |
| إنترنت | غير مطلوب إطلاقًا | مطلوب للنطاق والشهادة فقط |

### الوضع الأول: الشبكة المحلية (LAN) — للاستخدام اليومي في المكان

على جهاز السيرفر (أي جهاز في المكان — Windows أو Linux)، والمتطلب الوحيد هو **Docker**:

**Windows:**
```
كليك مزدوج على run-lan.bat
```
أو من PowerShell: `.\run-lan.ps1`

**Linux / macOS:**
```bash
./run-lan.sh
```

السكربت يبني الصور (أول مرة فقط)، يشغّل PostgreSQL + الخلفية + الواجهة،
ثم يطبع عنوان السيرفر على الشبكة، مثال:

```
النظام يعمل على الشبكة المحلية:
  من هذا الجهاز: http://localhost/
  من أي جهاز على نفس الشبكة: http://192.168.1.50/
```

**من أي جهاز آخر على نفس الشبكة:** افتح المتصفح واكتب `http://192.168.1.50/`
(استبدل بالـ IP الذي طبعه السكربت) — لا برنامج يُثبَّت، لا إعدادات في الأجهزة الأخرى.
لمعرفة IP السيرفر يدويًا: على Windows اكتب `ipconfig` في موجه الأوامر (سطر IPv4 Address)،
وعلى Linux اكتب `hostname -I`.

**ملاحظات الشبكة:**
- المنفذ الوحيد المفتوح للشبكة هو **80** (الواجهة + الـ API معًا عبر Caddy).
  منفذ قاعدة البيانات (5432) مقيد على السيرفر نفسه (`127.0.0.1`) — لا يصل إليه أحد من الشبكة.
- **جدار الحماية (Windows):** عند أول تشغيل قد يسألك Windows Defender Firewall عن السماح —
  اضغط Allow. إن لم يظهر السؤال: افتح `Windows Defender Firewall ← Allow an app` واسمح لـ Docker.
- **بدون إنترنت تمامًا:** الواجهة مبنية بكل أصولها محليًا (لا خطوط Google ولا CDN —
  تم التحقق من حزمة البناء: لا أي مرجع خارجي)، والخلفية وقاعدة البيانات محلية.
  بعد البناء الأول، يعمل النظام يوميًا بلا إنترنت.
- **الإيقاف:** `.\stop-lan.ps1` أو `./stop-lan.sh` (البيانات تبقى في volume `pgdata` وتعود عند التشغيل).
- **إعادة البناء بعد تعديل الكود:** `docker compose up -d --build` (أو أعد تشغيل سكربت LAN).

### الوضع الثاني: السحابة (VPS) — للوصول من أي مكان

**المتطلبات:** سيرفر VPS (Ubuntu 24.04 مثلًا) + Docker + نطاق (domain) يشير إليه.

```bash
# 1) على السيرفر: ثبّت Docker ثم انسخ المشروع
git clone <رابط المستودع> erp-v3 && cd erp-v3

# 2) الإعدادات — املأ DOMAIN و SECRET_KEY و POSTGRES_PASSWORD
cp .env.example .env
nano .env
# DOMAIN=erp.example.com
# SECRET_KEY=<مفتاح طويل عشوائي: python -c "import secrets; print(secrets.token_urlsafe(50))">
# POSTGRES_PASSWORD=<كلمة سر قوية>
# (سجل DNS من نوع A للنطاق يجب أن يشير إلى IP السيرفر قبل التشغيل)

# 3) التشغيل
docker compose -f docker-compose.cloud.yml up -d --build

# 4) التحقق
docker compose -f docker-compose.cloud.yml ps
docker compose -f docker-compose.cloud.yml logs -f web
# افتح https://erp.example.com/ — الشهادة تُصدَر تلقائيًا خلال دقيقة
```

**المنافذ المفتوحة للخارج: 80 و 443 فقط** (Caddy). قاعدة البيانات داخلية تمامًا —
لا منفذ لها على الإنترنت. الخلفية تعمل بـ gunicorn (3 عمال) و `DEBUG=false`،
والمفتاح السري إلزامي (الإعدادات ترفض الإقلاع بدونه).

**نسخة احتياطية لقاعدة البيانات (مهم):**

```bash
# نسخ احتياطي (من مجلد المشروع على السيرفر)
docker compose -f docker-compose.cloud.yml exec -T db \
  pg_dump -U erp erp_v3 > backup-$(date +%F).sql

# استرجاع (ينهي الاتصالات أولًا — الأفضل إيقاف الخلفية لحظتها)
docker compose -f docker-compose.cloud.yml stop backend
docker compose -f docker-compose.cloud.yml exec -T db \
  psql -U erp -d erp_v3 < backup-2026-12-03.sql
docker compose -f docker-compose.cloud.yml start backend

# نسخ تلقائي كل ليلة 2 صباحًا (crontab على السيرفر)
0 2 * * * cd /root/erp-v3 && docker compose -f docker-compose.cloud.yml exec -T db pg_dump -U erp erp_v3 > /root/backups/backup-$(date +\%F).sql
```

**إيقاف السحابة:** `docker compose -f docker-compose.cloud.yml down` (البيانات تبقى في volume `pgdata`).

### التطوير المحلي (بدون Docker)

```bash
# الخلفية
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd backend
python manage.py migrate
python manage.py runserver          # http://localhost:8000

# الواجهة (نافذة أخرى)
cd frontend
npm install
npm run dev                          # http://localhost:5173 (الـ /api تُحوَّل للخلفية)
```

بدون `DATABASE_URL` تعمل الخلفية على SQLite محلي (`backend/db.sqlite3`) —
مناسبة للتطوير فقط. للإنتاج اضبط `DATABASE_URL=postgres://...` في `.env`.

### أول استخدام

1. افتح الواجهة — ستوجَّه إلى معالج الإعداد.
2. أنشئ الشركة واختر نشاطًا أو أكثر (تجزئة / خدمات / نقل بضائع / طبي / مقاولات / مطعم).
3. سيُنشئ المعالج: الشركة + الفرع الرئيسي + السنة المالية الحالية (12 فترة شهرية) +
   دليل حسابات افتراضي (15 حسابًا) + تفعيل موديولات النواة والأنشطة المختارة +
   الأدوار الأربعة الافتراضية + مستخدم المدير.
4. سجّل الدخول بالمدير وابدأ العمل — القوائم في الشريط الجانبي تأتي من موديولاتك المفعّلة فقط.

---

## قاعدة بيانات واحدة — تصميم مقصود

كل الموديولات الخمسة (+ المطعم) تشترك في **قاعدة بيانات واحدة ومخطط (schema) واحد**
— لا قاعدة لكل نشاط. الفصل يتم بعمودين:

- **`company`**: كل سجل ينتمي لشركة؛ وكل API يقتصر تلقائيًا على شركة المستخدم
  (`CompanyScopedMixin` — والمشرف العام فقط يستطيع تمرير `?company=`).
- **`module`**: كل موديول جدولُه ومساراته، والتفعيل لكل شركة على حدة
  (`CompanyModule`).

ونواة المحاسبة (`accounting`) هي **مصدر الحقيقة الوحيد لكل القيود**:
كل مستند تجاري (فاتورة، حركة خزينة، رصيد افتتاحي) يرحّل قيده عبر خدمة واحدة
`post_journal` — متوازن بـ `Decimal` بالضبط، مع فحص الفترة المفتوحة،
والعكس ينشئ قيدًا عاكسًا. لا قيد يُكتب خارج هذه الخدمة.

---

## كيف يعمل نظام الموديولات

### المكوّنات

| المكوّن | مكانه | وظيفته |
|---|---|---|
| `MODULE_META` | `backend/<app>/module_meta.py` | بيان الموديول: الكود، الاسم العربي، النشاط، القوائم، التبعيات، الوصف |
| `MODULE_APPS` | `backend/modules/registry.py` | القائمة الوحيدة بأسماء التطبيقات — كل موديول سطر واحد |
| `REGISTRY` | يُبنى تلقائيًا من بيانات كل تطبيق | المصدر الوحيد للحقيقة (لا نسخة مكررة) |
| `Module` / `CompanyModule` | `backend/modules/models.py` | جدولا السجل والتفعيل لكل شركة |
| `sync_registry` | `backend/modules/services.py` | مزامنة السجل إلى قاعدة البيانات بعد كل `migrate` (تلقائي) |
| API | `/api/modules/` | `activities/`، `available/`، `activate/`، `deactivate/`، `activate-activity/`، `my-menus/` |

### موديولات النواة (مفعّلة دائمًا، لا تُوقَف)

| الكود | الاسم | ما فيه |
|---|---|---|
| `core` | النواة | الشركات، الفروع، المستخدمون، السنوات المالية والفترات |
| `modules` | إدارة الموديولات | محرك الموديولات نفسه |
| `accounting` | المحاسبة العامة | دليل الحسابات، القيود، ميزان المراجعة |
| `treasury` | الخزينة والبنوك | حسابات النقدية/البنوك وحركات القبض والصرف |
| `partners` | العملاء والموردون | بيانات الشركاء والأرصدة الافتتاحية (ترحّل قيدًا) |
| `permissions` | الأدوار والصلاحيات | أدوار + صلاحيات لكل موديول وإجراء (انظر أدناه) |

### موديولات الأنشطة

| النشاط | الموديول | حالة المرحلة 1 |
|---|---|---|
| تجزئة | `retail` | **كامل**: منتجات + باركود، مخزون لكل فرع، فواتير (مسودة ← مرحّلة، مع تكلفة بضاعة وضريبة)، عكس، نقطة بيع |
| خدمات | `services` | أساسي: عقود خدمة + أوامر شغل (CRUD) |
| نقل بضائع | `logistics` | أساسي: مركبات + سائقون + شحنات + رحلات (CRUD) |
| طبي | `medical` | أساسي: مرضى + مواعيد + زيارات (CRUD) |
| مقاولات | `contracting` | أساسي: مشاريع + عقود + مقايسة + مقاولو باطن + مستخلصات (CRUD) |
| مطعم (مثال) | `restaurant` | **موديول مثال حيّ** — يثبت إضافة نشاط جديد (انظر القسم التالي) |

### موديول الصلاحيات

- **دور (Role)**: لكل شركة — الأدوار الافتراضية `admin` (كل شيء)، `accountant`، `sales`، `viewer` (عرض فقط)،
  إضافة إلى أدوار مخصصة تنشئها الشركة.
- **صلاحية (Permission)**: زوج `(موديول، إجراء)` — الإجراءات:
  `view` / `create` / `edit` / `delete` / `post` / `reverse` / `approve` / `manage`.
  تُبذَر تلقائيًا لكل `(موديول × إجراء)` بعد كل `migrate`.
- **إسناد (UserRole)**: دور لمستخدم **داخل شركة وفرع** محددين.
- **الفرض**: كل ViewSet يعلن `permission_map` (مثلًا `{"create": ("retail", "create"), "post": ("retail", "post")}`)،
  وكلاس `ModulePermission` في `permissions/permissions.py` يرفض بـ **403** من لا يملك الصلاحية.
  المشرف العام (superuser) يتجاوز كل شيء.
- **الواجهة**: `GET /api/permissions/me/` يعيد `{roles, permissions}` — والواجهة تخفي القوائم
  والأزرار التي لا يملكها المستخدم.
- **معالج الإعداد** يبذر الأدوار الأربعة ويسند دور المدير لمنشئ الشركة تلقائيًا.

---

## إضافة نشاط جديد — خطوتان فقط (مثبت عمليًا)

> **الوعد: إضافة نشاط جديد لا تتطلب أي تعديل في `core` أو `accounting` أو أي موديول آخر.**
> الخطوتان هما كل شيء — والدليل الحيّ أن موديول `restaurant` في هذا المشروع
> أُضيف بهذه الطريقة بالضبط، دون أي تعديل خارج مجلده وسطر واحد في السجل.

### الخطوة 1 — تطبيق Django جديد فيه `module_meta.py`

```bash
cd backend
python manage.py startapp pharmacy        # مثال: صيدلية
```

**`backend/pharmacy/module_meta.py`** — البيان (المصدر الوحيد لتعريف الموديول):

```python
MODULE_META = {
    "code": "pharmacy",                 # يجب أن يساوي اسم التطبيق نفسه
    "name_ar": "الصيدلية",
    "name_en": "Pharmacy",
    "activity": "pharmacy",             # النشاط الذي يظهر في معالج الإعداد
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners"],
    "description_ar": "أدوية ووصفات ومبيعات صيدلية.",
    "menus": [
        {"key": "medicines", "label_ar": "الأدوية", "path": "/pharmacy/medicines", "icon": "pill"},
        {"key": "prescriptions", "label_ar": "الوصفات", "path": "/pharmacy/prescriptions", "icon": "prescription"},
    ],
}
```

ثم الملفات المعتادة داخل التطبيق — نماذج، واجهات، مسارات (اختياريًا، للبدء):

```python
# backend/pharmacy/models.py
from decimal import Decimal
from django.db import models

class Medicine(models.Model):
    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="medicines")
    name = models.CharField("الاسم", max_length=128)
    price = models.DecimalField("السعر", max_digits=14, decimal_places=2, default=Decimal("0"))
    is_active = models.BooleanField("نشط", default=True)
```

```python
# backend/pharmacy/views.py
from rest_framework import viewsets
from core.permissions import CompanyScopedMixin
from .models import Medicine
from .serializers import MedicineSerializer

class MedicineViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Medicine.objects.all()
    serializer_class = MedicineSerializer
    permission_map = {
        "list": ("pharmacy", "view"), "retrieve": ("pharmacy", "view"),
        "create": ("pharmacy", "create"),
        "update": ("pharmacy", "edit"), "partial_update": ("pharmacy", "edit"),
        "destroy": ("pharmacy", "delete"),
    }
```

```python
# backend/pharmacy/urls.py
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import MedicineViewSet

router = DefaultRouter()
router.register("medicines", MedicineViewSet)
urlpatterns = [path("", include(router.urls))]
```

```python
# backend/pharmacy/apps.py
from django.apps import AppConfig

class PharmacyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "pharmacy"
    verbose_name = "الصيدلية"
```

### الخطوة 2 — سطر واحد في السجل

في `backend/modules/registry.py`، أضف اسم التطبيق إلى `MODULE_APPS`:

```python
MODULE_APPS = [
    "core",
    "modules",
    "accounting",
    # ... الباقي كما هو ...
    "restaurant",
    "pharmacy",      # ← السطر الوحيد
]
```

وأضف النشاط إلى قائمة `ACTIVITIES` في الملف نفسه ليظهر في معالج الإعداد:

```python
{"code": "pharmacy", "name_ar": "صيدلية", "name_en": "Pharmacy",
 "description_ar": "أدوية ووصفات ومبيعات صيدلية"},
```

### ثم شغّل

```bash
python manage.py makemigrations pharmacy
python manage.py migrate        # تُزامَن الصيدلية تلقائيًا إلى جدول Module
python manage.py test           # (اختياري) للتأكد
```

**وهذا كل شيء.** بدون أي تعديل آخر:

- `INSTALLED_APPS` يُبنى من `MODULE_APPS` نفسه — فالتطبيق يُحمَّل تلقائيًا.
- `erp_v3/urls.py` يضمّ `api/pharmacy/` تلقائيًا من السجل.
- `GET /api/modules/available/` يعرض الصيدلية فورًا.
- `POST /api/modules/activate-activity/ {"activity": "pharmacy"}` يفعّلها (مع اعتماداتها).
- `GET /api/modules/my-menus/` يعيد قوائمها للشركات المفعّلة، فيظهر في الشريط الجانبي.
- الصلاحيات `pharmacy:view/create/edit/delete` تُبذَر تلقائيًا بعد `migrate`.
- الواجهة: أضف صفحة ومسارًا (اختياري — مثل `Stubs.tsx` للموديولات الأساسية).

**ولحذف موديول:** احذف مجلده + سطره من `MODULE_APPS` + شغّل `migrate` — لا شيء آخر يذكره.

### مثال حيّ داخل المشروع: `restaurant`

موديول المطعم (`backend/restaurant/`) هو هذا المثال نفسه منفَّذًا فعليًا:
صنف قائمة (`MenuItem`) + طلب طاولة (`RestaurantOrder`)،
مسجَّل بسطر واحد في `MODULE_APPS`، ويظهر في معالج الإعداد كنشاط سادس
وفي `available/` وفي القوائم بعد تفعيله — دون أي تعديل في النواة أو المحاسبة.
الاختبارات تتحقق منه مباشرة (`modules/tests.py::test_activate_restaurant_activity`).

---

## دليل الحسابات الافتراضي (15 حسابًا)

| الكود | الحساب |
|---|---|
| 1000 | النقدية بالصندوق |
| 1010 | البنك |
| 1100 | العملاء (ذمم مدينة) |
| 1200 | المخزون |
| 1300 | مصروفات مدفوعة مقدمًا |
| 2000 | الموردون (ذمم دائنة) |
| 2100 | ضريبة مستحقة |
| 3000 | رأس المال |
| 3100 | رصيد افتتاحي |
| 4000 | إيرادات المبيعات |
| 4100 | إيرادات الخدمات |
| 4200 | إيرادات أخرى |
| 5000 | تكلفة البضاعة المباعة |
| 6000 | مصروفات عمومية |
| 6100 | مصروفات نقل |

## أهم نقاط الـ API

```
POST /api/setup/                        معالج الإعداد (شركة + أنشطة + مدير)
POST /api/auth/login/                   تسجيل دخول → توكن
GET  /api/auth/me/                      بيانات المستخدم الحالي
GET  /api/modules/activities/           الأنشطة المتاحة
GET  /api/modules/available/            كل الموديولات + حالة تفعيلها
POST /api/modules/activate/             {code} — تفعيل موديول
POST /api/modules/activate-activity/    {activity} — تفعيل نشاط كامل
GET  /api/modules/my-menus/             قوائم الشركة المفعّلة
GET  /api/permissions/me/               أدوار وصلاحيات المستخدم الحالي
GET  /api/permissions/roles/            الأدوار (CRUD)
GET  /api/accounting/journals/          القيود (إنشاء قيد متوازن / عكس)
GET  /api/accounting/trial-balance/     ميزان المراجعة
GET  /api/treasury/accounts/            حسابات الخزينة/البنوك
POST /api/treasury/transactions/        حركة قبض/صرف (ترحّل قيدًا)
GET  /api/partners/customers/           العملاء (الرصيد الافتتاحي يرحّل قيدًا)
GET  /api/retail/products/              المنتجات
POST /api/retail/invoices/              فاتورة مسودة (بنود: product/quantity/price)
POST /api/retail/invoices/{id}/post/    ترحيل (خصم مخزون + قيد)
POST /api/retail/invoices/{id}/reverse/ عكس (إعادة مخزون + عكس القيد)
POST /api/retail/pos-sale/              بيع سريع {branch, payment_method, treasury_account, items}
GET  /api/restaurant/menu-items/        مثال: قائمة طعام
```

كل القوائم ترجع مصفوفات JSON عادية، والأخطاء على شكل `{"detail": "..."}` بالعربية.

---

## الاختبارات

```bash
cd backend
python manage.py test
```

33 اختبارًا، جميعها تمر:

- **المحاسبة** (6): رفض القيد غير المتوازن، ترحيل المتوازن، العكس، منع العكس المزدوج،
  رفض الفترة المقفلة، ميزان المراجعة.
- **الموديولات** (8): كل تطبيق يحمل بيانًا، المزامنة إلى قاعدة البيانات،
  تفعيل نشاط التجزئة، **تفعيل نشاط المطعم وظهور قوائمه**، منع إيقاف النواة،
  إيقاف موديول نشاط، واجهة `available/`، قوائم الشركة حسب المفعّل فقط.
- **التجزئة** (7): إنشاء مسودة، الترحيل (خصم مخزون + قيد صحيح)، النقدي يدوّن الخزينة،
  رفض الرصيد غير الكافي، العكس يعيد المخزون، نقطة البيع، تسلسل أرقام الفواتير.
- **الصلاحيات** (10): بذرة الأدوار والصلاحيات، 403 للمشاهد عند الإنشاء،
  القراءة مسموحة، منع عكس فاتورة للبائع، منع حذف منتج للبائع، منع إدارة موديولات للمحاسب،
  المدير ينشئ، واجهة `/me/`، دور مخصص.
- **الإعداد** (2): المعالج ينشئ كل شيء (شركة + 12 فترة + 15 حسابًا + موديولات + أدوار + مدير)،
  ورفض المدخلات السيئة.

إضافة إلى اختبار دخان حيّ عبر HTTP (setup ← منتج ← مخزون ← بيع POS ← ميزان مراجعة متوازن 450 = 450).

---

## الواجهة (Frontend)

Vite + React 19 + TypeScript، RTL عربي، CSS عادي — في `frontend/`.
الصفحات: تسجيل دخول، معالج إعداد (3 خطوات)، لوحة تحكم، إدارة الموديولات،
المنتجات، فواتير المبيعات، نقطة البيع، المخزون، القيود، ميزان المراجعة،
الخزينة، الشركاء، شاشات أساسية للخدمات/النقل/الطبي/المقاولات/المطعم،
وشاشة الأدوار والصلاحيات. القوائم والأزرار تُخفى حسب صلاحيات المستخدم
(`GET /api/permissions/me/`). بلا أي بيانات وهمية — كل شيء من الـ API.

**البناء مكتفٍ ذاتيًا تمامًا:** كل الخطوط والأصول مضمّنة محليًا في الحزمة —
لا Google Fonts ولا أي CDN (تم التحقق من `dist/` بعد البناء: صفر مراجع خارجية)،
فيعمل يوميًا بلا إنترنت. والـ API يُنادى عبر مسار نسبي `/api` (نفس الأصل)،
فتعمل الحزمة نفسها دون تعديل على `localhost` وعلى IP الشبكة المحلية وعلى نطاق السحابة —
وفي التطوير يحوّل Vite الـ `/api` إلى الخلفية على المنفذ 8000 تلقائيًا.

```bash
cd frontend
npm install
npm run dev      # تطوير على http://localhost:5173
npm run build    # بناء الإنتاج (TypeScript صارم)
```

---

## خارطة المرحلة 2

1. **التدفقات الكاملة** لموديولات الخدمات (فوترة عقود + تنفيذ أوامر)، النقل (تسعير شحنات + تتبع رحلات + تكلفة لكل رحلة)، الطبي (فواتير زيارات + تأمين)، المقاولات (مستخلصات تقدم + صرف مقاول باطن + تكاليف مشروع).
2. **واجهة نقطة بيع كاملة** (باركود سكانر، خصومات، إيصالات طباعة).
3. **تقارير**: قائمة دخل، ميزانية عمومية، أعمار ذمم، تقارير مخزون، تقارير نشاط.
4. **موارد بشرية ورواتب** (HR/payroll) كموديول نشاط جديد — بنفس خطوتي الإضافة.
5. **تقارير ضريبية** وقوائم مالية دورية.
6. **تنبيهات وحدود**: حد ائتمان عميل، حد مخزون أدنى، تنبيه فترة مقفلة.
7. **تدقيق (Audit log)**: سجل من أنشأ/عدّل/رحّل/عكس كل مستند.
8. **اختبارات واجهة** (Vitest) + CI على GitHub Actions.
9. **تعدد الفروع الكامل** في كل الشاشات (الفرع الحالي في السياق).
10. **إرفاق ملفات** (فواتير PDF، إيصالات) وتقارير قابلة للتصدير (Excel).
