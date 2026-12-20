"""خريطة نماذج الشركة — أي جدول يخص شركة، وبأي مسار، وأي حقل لا يُنسخ.

النسخة الاحتياطية لكل شركة تصدّر صفوف الشركة وحدها من كل تطبيقات
البرنامج، بلا قائمة مكتوبة بيد: أي تطبيق/موديل جديد يدخل الخريطة
تلقائيًا من سجل تطبيقات Django. القواعد:

  * الجذر: `core.Company` — صف واحد، الشركة المطلوبة نفسها.
  * موديل له حقل `company` مباشرة: صفوفه `company = الشركة`.
  * موديل بلا `company` لكنه يشير (FK/OneToOne) إلى موديل داخل النطاق:
    صفوفه تُختار عبر مسار العلاقة، مثل `JournalLine` ← `entry.company`.
  * الموديلات العامة (عملات، موديولات، صلاحيات، محتوى أنواع، جلسات)
    لا تخص شركة ولا تُصدَّر: النسخة تُسترجع على نفس التنصيب، فمراجعها
    موجودة أصلًا في الوجهة.
  * المسار عبر `User` لا يُعتبر نطاقًا: صف يشير إلى مستخدم ليس بالضرورة
    من بيانات الشركة (سجل إدارة، رمز جلسة). تُستثنى هذه الموديلات
    صراحة في `SKIP_MODELS`.

الحقول السرية (كلمة مرور، تجزئة توكن، مفتاح) لا تدخل النسخة أبدًا:
تُستثنى بالاسم في `EXCLUDED_FIELDS`/`SECRET_FIELD_RE`، وتُذكر في الـmanifest
حتى يعرف مالك النسخة ما يجب إعادة ضبطه بعد الاسترجاع.
"""

import re

from django.apps import apps

# موديلات لا تدخل نسخة أي شركة، مع سبب كل استثناء.
SKIP_MODELS = {
    # عامة على التنصيب كله (مرجع مشترك، موجود أصلًا في الوجهة).
    "core.Currency": "عملة عامة — مرجع مشترك بين الشركات",
    "modules.Module": "تعريف موديول — جزء من البرنامج لا من بيانات الشركة",
    "modules.ActivityType": "تعريف نشاط — جزء من البرنامج",
    "permissions.Permission": "تعريف صلاحية — جزء من البرنامج",
    "auth.Group": "مجموعة صلاحيات Django — جزء من البرنامج",
    "auth.Permission": "صلاحية Django — جزء من البرنامج",
    "contenttypes.ContentType": "نوع محتوى Django — جزء من البرنامج",
    "hr.TaxTable": "جداول ضريبية/تأمينية حسب البلد — جزء من البرنامج",
    # حالة تشغيل/أمان لا تُنقل بين الشركات.
    "admin.LogEntry": "سجل إدارة Django — ليس بيانات الشركة",
    # سجل التدقيق غير قابل للتعديل ولا للحذف بقاعدة المشروع: يبقى في
    # القاعدة كأثر تاريخي للتنصيب، ولا يُنسخ داخل نسخة شركة.
    "audit.AuditLog": "سجل تدقيق غير قابل للتعديل — يبقى في القاعدة",
    # سجل بصمات الاسترجاع تاريخ تنصيب لا بيانات شركة: يُصدَّر معها لكان
    # يكشف تاريخ الاسترجاعات في أي تنصيب آخر، ويُحذف معها لكان يفقد
    # مهمته (منع تكرار الاسترجاع) لحظة الاستبدال.
    "backup.CompanyRestoreRecord": "سجل استرجاع — تاريخ تنصيب لا بيانات شركة",
    "sessions.Session": "جلسة دخول نشطة",
    "authtoken.Token": "توكن واجهة برمجية (سر)",
    "core.CspReport": "بلاغ سياسة أمان المتصفح — تشخيصي",
    "core.LoginThrottle": "عدّاد محاولات دخول — أمني",
    "core.RateLimitCounter": "عدّاد تحديد معدل — أمني",
    "core.MfaChallenge": "تحدي مصادقة ثنائية معلّق (سر)",
    "core.MfaDevice": "جهاز مصادقة ثنائية (سر) — يُعاد التسجيل بعد الاسترجاع",
    "core.MfaRecoveryCode": "أكواد استرداد المصادقة الثنائية (سر)",
    "core.PasswordResetSession": "جلسة إعادة تعيين كلمة مرور (سر)",
    "core.PasswordResetToken": "رمز إعادة تعيين كلمة مرور (سر)",
    # بيانات النسخ نفسها: لا تُنسخ داخل نسخة.
    "backup.BackupRun": "سجل تشغيل النسخ الاحتياطي نفسه",
    "backup.CompanyBackup": "فهرس نسخ الشركة نفسه",
    "backup.ResetRequest": "طلب تصفير معلّق",
    "backup.RestoreRequest": "طلب استعادة معلّق",
}

# حقول تُستثنى من موديل بعينه (بالإضافة إلى نمط الأسرار العام).
EXCLUDED_FIELDS = {
    # كلمة المرور لا تُنقل: الاسترجاع ينشئ الحساب بكلمة مرور معطّلة،
    # فيعيد المالك ضبطها. نقل التجزئة يعني نقل سر لا يملكه المالك.
    "core.User": {"password"},
}

# نمط أسماء الحقول السرية: أي حقل يطابق اسمه هذا النمط يُستثنى ويُذكر.
SECRET_FIELD_RE = re.compile(
    r"(password|passwd|token|secret|api_key|apikey|private_key|signing_key|client_secret|otp)",
    re.IGNORECASE,
)

# حقل نطاق الشركة كما يظهر في كل الموديلات.
COMPANY_FIELD = "company"
COMPANY_MODEL = "core.Company"
USER_MODEL = "core.User"


def model_label(model):
    return model._meta.label


def company_models():
    """كل موديلات النطاق (بعد استثناء العام والمستثنى صراحة)."""
    out = []
    for model in apps.get_models():
        meta = model._meta
        if meta.proxy or meta.auto_created:
            continue
        if model_label(model) in SKIP_MODELS:
            continue
        out.append(model)
    return out


def _fk_fields(model):
    """علاقات many-to-one/one-to-one الحقيقية (لا العلاقات العكسية)."""
    for field in model._meta.get_fields():
        if not field.is_relation or field.auto_created:
            continue
        if field.many_to_one or field.one_to_one:
            if field.related_model is not None:
                yield field


def build_paths():
    """مسار كل موديل إلى حقل `company` — قاموس {label: path}.

    المسار نصّ جاهز لـ`filter` (مثل `entry` أو `entry__cycle`)، ويُضاف
    إليه `company` عند التصفية، و`""` للجذر (core.Company) ولأي موديل
    له حقل `company` مباشرة.

    العرض أولًا (BFS): أقصر مسار يفوز، ومسار عبر `User` لا يُستخدم ما
    دام هناك بديل — حتى لا يصبح سجل مستخدم سببًا في تصنيف مستند.
    """
    models = {model_label(m): m for m in company_models()}
    paths = {}
    for label, model in models.items():
        if label == COMPANY_MODEL or any(f.name == COMPANY_FIELD for f in _fk_fields(model)):
            paths[label] = ""
    changed = True
    while changed:
        changed = False
        for label, model in models.items():
            if label in paths:
                continue
            candidates = []
            for field in _fk_fields(model):
                target = model_label(field.related_model)
                if target not in models or target == USER_MODEL:
                    continue
                if target not in paths:
                    continue
                sub = paths[target]
                candidates.append(field.name if not sub else f"{field.name}__{sub}")
            if candidates:
                candidates.sort(key=lambda p: p.count("__"))
                paths[label] = candidates[0]
                changed = True
    return paths


def scoped_models():
    """{label: (model, path)} لكل موديل يخص شركة، مرتبًا بالاسم."""
    paths = build_paths()
    by_label = {model_label(m): m for m in company_models()}
    return {label: (by_label[label], path) for label, path in sorted(paths.items())}


def unscoped_models():
    """موديلات لم يصلها مسار إلى الشركة — لا تُصدَّر (تُذكر في الـmanifest)."""
    paths = build_paths()
    return sorted(model_label(m) for m in company_models() if model_label(m) not in paths)


def excluded_field_names(model):
    """أسماء الحقول المستثناة من موديل: الأسرار العامة + الاستثناء الصريح."""
    label = model_label(model)
    names = set(EXCLUDED_FIELDS.get(label, set()))
    for field in model._meta.concrete_fields:
        if SECRET_FIELD_RE.search(field.name):
            names.add(field.name)
    # حقل مطلوب (غير قابل للفراغ) ولا بديل له: يُترك للاسترجاع يقرر
    # القيمة الآمنة، لكن لا يُنسخ سرًّا أبدًا.
    return names


def filter_for_company(model, company, path=None):
    """صفوف الشركة من موديل واحد (queryset غير مقيّد بترتيب)."""
    label = model_label(model)
    if label == COMPANY_MODEL:
        return model.objects.filter(pk=company.pk)
    if path is None:
        path = scoped_models()[label][1]
    if path == "":
        return model.objects.filter(**{COMPANY_FIELD: company})
    # المسار ينتهي عند الموديل الذي يحمل company، فيُضاف الحقل نفسه.
    return model.objects.filter(**{f"{path}__{COMPANY_FIELD}": company})
