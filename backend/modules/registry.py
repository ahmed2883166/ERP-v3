"""سجل الموديولات — المصدر الوحيد لتعريف موديولات النظام.

إضافة نشاط جديد = خطوتان فقط، ولا شيء غيرهما:
  1. تطبيق Django جديد فيه ملف `module_meta.py` يحمل البيان `MODULE_META`
     (الكود، الاسم العربي، النشاط، القوائم، التبعيات، الوصف).
  2. سطر واحد هنا في `MODULE_APPS` — اسم التطبيق فقط.

لا حاجة لأي تعديل في `core` أو `accounting` أو أي موديول آخر،
ولا في `settings.py` ولا في `urls.py`:
  - `settings.py` يبني `INSTALLED_APPS` من `MODULE_APPS` نفسه.
  - `erp_v3/urls.py` يضمّ مسارات كل تطبيق في `MODULE_APPS` تلقائيًا.
  - `migrate` يزامن السجل إلى جدول `Module` تلقائيًا (post_migrate).
  - API التفعيل (`/api/modules/`) والقوائم (`/api/modules/my-menus/`)
    ومعالج الإعداد يقرأون من السجل مباشرة — فيلتقطون الموديول الجديد فورًا.

مثال حيّ: موديول `restaurant` في هذا المشروع أُضيف بهذه الطريقة بالضبط
(انظر `backend/restaurant/` و`README.md`).
"""

from importlib import import_module

# كل تطبيق هنا = موديول. الترتيب لا يهم — التبعيات تُحلّ عند التفعيل.
MODULE_APPS = [
    "core",
    "modules",
    "accounting",
    "countries",  # حزم البلدان — من النواة: أرقام كل بلد كبيانات مؤرَّخة (لا شاشة لها).
    "treasury",
    "hr",  # الموارد البشرية — من النواة، نشط دائمًا وليس موديول نشاط.
    "assets",  # الأصول الثابتة — من النواة، نشط دائمًا وليس موديول نشاط.
    "custody",  # العهد — من النواة، نشط دائمًا وليس موديول نشاط.
    "accruals",  # المصروفات المستحقة والمقدمة — من النواة.
    "cost_centers",  # مراكز التكلفة (المصروف التحليلي) — من النواة.
    "audit",  # سجل التدقيق — من النواة، نشط دائمًا وليس موديول نشاط.
    "backup",  # النسخ الاحتياطي والتصفير — من النواة.
    "reconciliation",  # مطابقة البنك — من النواة.
    "cheques",  # الشيكات الآجلة — من النواة.
    "printing",  # قوالب الطباعة — من النواة.
    "alerts",  # مركز التنبيهات والتقويم الضريبي — من النواة.
    "notifications",  # البريد الإلكتروني (SMTP) — من النواة (الحزمة ج).
    "import_export",  # استيراد وتصدير Excel — من النواة.
    "currency",  # العملات الأجنبية وأسعار الصرف — من النواة.
    "budgets",  # موازنات الشركة — من النواة.
    "tax",  # خصم المنبع وإقرار القيمة المضافة — من النواة.
    "integrations",  # جاهزية الربط الاختياري — من النواة.
    "price_lists",  # قوائم الأسعار — من النواة (تفعيلها عبر موديول retail).
    "attachments",  # المرفقات على المستندات — من النواة.
    "petty_cash",  # صندوق النثريات — من النواة (حزمة النواقص العشرة).
    "cash_commitments",  # الالتزامات النقدية المجدولة — من النواة (حزمة النواقص العشرة).
    "procurement",  # طلبات الشراء والاستلام والتكاليف والاسترداد — من النواة (حزمة النواقص العشرة).
    "warehouses",  # المخازن ومواقع التخزين — من النواة (حزمة النواقص العشرة).
    "approvals",  # الاعتمادات المالية — من النواة (حزمة النواقص العشرة).
    "partners",
    "permissions",
    "retail",
    "purchasing",
    "reports",
    "services",
    "logistics",
    "medical",
    "contracting",
    "cartrade",  # تجارة السيارات (شاحنات نقل ثقيل)
    "restaurant",  # مطعم — نشاط كامل: يرحّل بيعًا وضريبة وخزينة (بلا مخزون ولا تكلفة بضاعة — RES-11).
    "foreigntrade",  # استيراد وتصدير — شحنات وتكلفة واقعة وجمارك واعتمادات مستندية.
]


def _load_meta(app_label: str) -> dict:
    meta = import_module(f"{app_label}.module_meta").MODULE_META
    if meta.get("code", app_label) != app_label:
        raise ValueError(f"MODULE_META.code في {app_label} يجب أن يساوي اسم التطبيق نفسه.")
    # البنود المرتبطة بالبلد: كل ``feature`` على بند قائمة يجب أن يكون
    # معروفًا في جدول بنود البلد (core/country_features) — خطأ إملائي هنا
    # كان سيُخفي البند بصمت بدل أن يرفض عند الإقلاع.
    from core.country_features import feature, is_known_country

    for menu in meta.get("menus") or []:
        feature_code = menu.get("feature")
        if feature_code:
            feature(feature_code)
    # ``countries`` على الموديول نفسه: أكواد بلاد معروفة فقط.
    for country_code in meta.get("countries") or []:
        if not is_known_country(country_code):
            raise ValueError(
                f"MODULE_META.countries في {app_label} يحمل بلدًا غير معروف: {country_code} "
                "(أضفه إلى COUNTRY_NAMES في core/country_features.py)."
            )
    return meta


# السجل — يُبنى من بيانات كل تطبيق، لا من نسخة مكررة هنا.
REGISTRY = [_load_meta(app) for app in MODULE_APPS]

REGISTRY_BY_CODE = {m["code"]: m for m in REGISTRY}

# الأنشطة المتاحة في معالج الإعداد
ACTIVITIES = [
    {
        "code": "retail",
        "name_ar": "تجارة وتجزئة",
        "name_en": "Retail & Trade",
        "description_ar": "بيع بالتجزئة والجملة، مخزون، نقاط بيع",
    },
    {"code": "services", "name_ar": "خدمات", "name_en": "Services", "description_ar": "عقود خدمة وأوامر شغل واشتراكات"},
    {
        "code": "logistics",
        "name_ar": "نقل بضائع",
        "name_en": "Freight & Logistics",
        "description_ar": "أسطول ورحلات وشحنات وتتبع",
    },
    {"code": "medical", "name_ar": "طبي", "name_en": "Medical", "description_ar": "مرضى ومواعيد وزيارات وكشوفات"},
    {
        "code": "contracting",
        "name_ar": "مقاولات",
        "name_en": "Contracting",
        "description_ar": "مشاريع وعقود ومقايسات ومستخلصات ومقاولو باطن",
    },
    {
        "code": "foreigntrade",
        "name_ar": "استيراد وتصدير",
        "name_en": "Import & Export",
        "description_ar": "شحنات وبوالص واعتمادات مستندية وتجميع تكلفة واقعة وجمارك وربحية الشحنة",
    },
    {
        "code": "restaurant",
        # قرار: المطعم ليس نشاطًا توضيحيًا — طلباته ترحّل بيعًا وضريبة
        # (2100) وخزينة، فوسمه «مثال بلا محاسبة» يَعِد المالك بما لا يحدث:
        # قيود تظهر في دفاتره. وُسم مثالًا سابقًا لأنه أُضيف لإثبات سهولة
        # إضافة نشاط.
        # لا مخزون ولا تكلفة بضاعة: ``post_restaurant_order`` لا يمسّ 1200
        # ولا 5000 (RES-11 — ٢٠/١٢). كان الوصف هنا يدّعي «تكلفة بضاعة في
        # الدفاتر» بينما ``module_meta`` يقول العكس، فيصل الادعاء للمالك في
        # كتالوج الأنشطة (``sync_registry`` يكتبه في ``ActivityType``).
        "name_ar": "مطعم",
        "name_en": "Restaurant",
        "description_ar": "قائمة طعام وطلبات طاولات — بيع وضريبة وخزينة في الدفاتر (بلا مخزون أو تكلفة بضاعة)",
    },
]

VALID_ACTIVITIES = [a["code"] for a in ACTIVITIES]
