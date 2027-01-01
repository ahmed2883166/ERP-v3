"""كلاس صلاحية DRF: يفرض (موديول:إجراء) حسب خريطة الصلاحيات في كل View.

الاستخدام في أي ViewSet:
    permission_map = {
        "list": ("retail", "view"), "retrieve": ("retail", "view"),
        "create": ("retail", "create"),
        "update": ("retail", "edit"), "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"), "reverse": ("retail", "reverse"),
    }

أو في APIView عادي:
    required_permission = ("core", "manage")

الرفض هو الافتراضي: View بلا خريطة أو إجراء غير مربوط يُرفض،
عدا قائمة سماح صريحة ضيقة (/me و /modules/available) أو
module_permission_exempt = True على الـ View نفسه.
"""

from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission

from .services import user_has_permission_in_request


def either(*pairs):
    """بدائل صلاحية: يُقبل الطلب بأي زوج (موديول، إجراء) منها.

    مستندات العملاء والموردين (إيصال عميل، دفعة مقدمة، مدفوعات وسلف
    الموردين) كانت حبيسة موديولي التجزئة والمشتريات، فشركة بلا تجارة
    لا تستطيع تسجيلها. البديل **إضافة** لا استبدال: من يملك
    ``retail:post`` يعمل كما كان، ومن يملك ``partners:post`` يعمل أيضًا.
    """
    return tuple(pairs)


_METHOD_FALLBACK = {
    "GET": "view",
    "POST": "create",
    "PUT": "edit",
    "PATCH": "edit",
    "DELETE": "delete",
}


# قائمة سماح صريحة — مسارات ذاتية/عامة لأي مستخدم مسجّل فقط.
_ALLOWLIST_PATH_SUFFIXES = ("/auth/me/", "/modules/available/")

# علامة: الطلب على طريقة غير منفذة في الـ ViewSet (DRF يرد 405).
_NOT_IMPLEMENTED = object()

# اسم الإجراء بالعربي في رسالة الرفض — الرسالة تقرأها المستخدم، فلا
# تكفي أسماء الأكواد الإنجليزية وحدها. والكود نفسه يُذكر ليعرف المدير
# ماذا يمنح بالضبط.
_ACTION_AR = {
    "view": "العرض",
    "create": "الإنشاء",
    "edit": "التعديل",
    "delete": "الحذف",
    "post": "الترحيل",
    "reverse": "العكس",
    "approve": "الاعتماد",
    "manage": "الإدارة",
    "branch_all": "العمل على كل الفروع",
    "view_payroll": "عرض بيانات الرواتب",
    "download": "تحميل النسخ الاحتياطي",
    "restore": "استعادة النسخ الاحتياطي",
}


def _permission_denied_message(module_code, action):
    """رسالة رفض تسمّي الصلاحية المطلوبة ومن يمنحها.

    الرسالة العامة السابقة («ليس لديك صلاحية تنفيذ هذا الإجراء»)
    كانت تترك المستخدم بلا خطوة تالية: لا يعرف أي صلاحية ينقصه ولا
    ممن يطلبها. وهنا تُسمّى الصلاحية بكودها لأن المدير يمنحها بالكود
    من شاشة الأدوار.
    """
    code = f"{module_code}:{action}"
    if action == "view_payroll":
        # بيانات الرواتب مستثناة من دور «مشاهدة فقط» بقرار (١٦/١٢)؛
        # قراءتها كعطل في الحساب خطأ، فالنص يقول إنها قرار إعدادات.
        return f"شاشات المرتبات مستثناة من دور «مشاهدة فقط» بقرار من إعدادات الشركة — تحتاج صلاحية {code}."
    label = _ACTION_AR.get(action, action)
    return f"{label} يحتاج صلاحية {code} — اطلبها من مدير النظام."


def _module_inactive_message(module_code):
    """رسالة 403 لسببها الحقيقي: الوحدة معطّلة للشركة لا الصلاحية.

    النص نفسه يخدم حراس الشاشات (``core.api_guards``) — نسخة واحدة.
    """
    from core.api_guards import module_inactive_reason

    return module_inactive_reason(module_code)


class ModulePermission(BasePermission):
    """يتحقق أن المستخدم يملك (الموديول:الإجراء) المطلوب لهذا الإجراء."""

    message = "ليس لديك صلاحية تنفيذ هذا الإجراء."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if getattr(view, "module_permission_exempt", False):
            return True
        if request.path.endswith(_ALLOWLIST_PATH_SUFFIXES):
            return True
        if not self._license_allows_write(request, view):
            return self._deny(request, view)

        # المشرف العام يتجاوز فحص الصلاحية لا فحص تفعيل الوحدة: تعطيل
        # الوحدة للشركة قيد على الشركة نفسها (ترخيص/نطاق عمل)، فلا يفتحه
        # مشرف عام من داخل الشركة — وإلا اختلف الرد على نفس المورد بينه
        # وبين مالك الشركة (200 مقابل 403) على مورد واحد. الاستثناء
        # الوحيد هو وحدات النواة (وفيها شاشة الوحدات، فتبقى مفتوحة
        # لإعادة التفعيل)، وطلب بلا شركة لا حكم فيه.
        alternatives = self._required_alternatives(request, view)
        if alternatives is _NOT_IMPLEMENTED:
            return True
        if not alternatives:
            return True if user.is_superuser else self._deny(request, view)
        company = self._company(request)
        inactive = None
        denied = None
        for module_code, action in alternatives:
            if not self._module_active(company, module_code):
                inactive = inactive or module_code
                continue
            if user.is_superuser or user_has_permission_in_request(request, company, module_code, action):
                return True
            denied = denied or (module_code, action)
        # الرسالة تُحدد قبل الرفض: DRF يقرأ `message` من نسخة الصلاحية
        # التي رفضت، فتصبح كل 403 تسمّي صلاحيتها بدل نص عام واحد.
        if denied is not None:
            return self._deny(request, view, _permission_denied_message(*denied))
        # كل البدائل موديولاتها معطّلة: تعطيل الوحدة ليس نقص صلاحية،
        # والرسالة تقول السبب الحقيقي.
        return self._deny(request, view, _module_inactive_message(inactive))

    def _detail_object_out_of_scope(self, request, view):
        """هل الكائن المطلوب على مسار تفصيلي خارج نطاق الـViewSet؟ (م١٠)

        الرد على كائن شركة أخرى يجب أن يكون 404 لا 403: 403 يؤكد وجود
        الرقم فيكشف مستندات الشركات الأخرى. والرفض بالصلاحية يقع قبل
        قراءة الكائن، فالرد 403 حتى لرقم لا وجود له — لكنه يظل 403 لرقم
        موجود، فيقرأ المستخدم من فرق الردين أن المستند موجود.

        لذلك يُفحص وجود الكائن بنطاق الـViewSet نفسه (شركة/فرع) قبل رفض
        الصلاحية، وإن لم يوجد فالجواب «غير موجود» — نفس رد القراءة.
        الفحص على مسار الرفض وحده: الطلب المسموح يمرّ إلى get_object كما
        هو، فلا استعلام إضافي في المسار الطبيعي.
        """
        kwargs = getattr(view, "kwargs", None) or {}
        lookup_url_kwarg = getattr(view, "lookup_url_kwarg", None) or getattr(view, "lookup_field", "pk")
        raw = kwargs.get(lookup_url_kwarg)
        if raw in (None, ""):
            return False
        field = getattr(view, "lookup_field", "pk") or "pk"
        get_queryset = getattr(view, "get_queryset", None)
        if not callable(get_queryset):
            return False
        try:
            return not get_queryset().filter(**{field: raw}).exists()
        except Exception:
            # تعذّر الفحص (مسار بلا queryset، معرّف غير صالح…): يبقى الرفض
            # كما كان، فلا يتحوّل خطأ داخلي إلى 404 مضلّل.
            return False

    def _deny(self, request, view, message=None):
        """رفض الطلب — بكائن خارج النطاق ردّه «غير موجود» (م١٠)."""
        if self._detail_object_out_of_scope(request, view):
            raise NotFound("غير موجود.")
        if message is not None:
            self.message = message
        return False

    def _license_allows_write(self, request, view):
        """الترخيص يقفل الكتابة على نشاط ليس في ترخيص الجهاز.

        لا يمسّ إلا الطرق الكاتبة (POST/PUT/PATCH/DELETE). نشاط خارج
        الترخيص بعد تجديد من غير هذا النشاط تبقى بياناته مقروءة ومصدّرة
        ومطبوعة، لكن لا يُضاف فيها ولا يُعدَّل — ولا يستثنى المشرف العام:
        الحد على الشركة لا على شخص.
        """
        from rest_framework.permissions import SAFE_METHODS

        if request.method in SAFE_METHODS:
            return True
        from core.entitlements import allowed_activities_now

        allowed = allowed_activities_now()
        if allowed is None:
            return True
        codes = self._license_module_codes(request, view)
        if not codes:
            return True
        from modules.models import Module

        blocked = None
        for module_code in codes:
            module = Module.objects.filter(code=module_code).select_related("activity").first()
            if module is None or module.activity_id is None or module.activity.code in allowed:
                # بديل مسموح بالترخيص يكفي: البديل إضافة لا استبدال.
                return True
            blocked = blocked or module
        label = blocked.activity.name_ar if blocked.activity.name_ar else blocked.activity.code
        self.message = (
            f"الترخيص الحالي لا يتضمن نشاط «{label}»: الإضافة والتعديل موقوفان، والعرض والتصدير والطباعة متاحة."
        )
        return False

    @classmethod
    def _license_module_codes(cls, request, view):
        """أكواد الموديولات البديلة التي تحكم هذا الطلب (واحد أو أكثر)."""
        alternatives = cls._required_alternatives(request, view)
        if alternatives is None or alternatives is _NOT_IMPLEMENTED:
            return []
        return [pair[0] for pair in alternatives]

    @classmethod
    def _license_module_code(cls, request, view):
        """كود الوحدة الذي يحكم هذا الطلب، أو None إن لم يتحدد.

        المصدر واحد مع فحص الصلاحية: `_required_pair`. كان هنا بحث عن
        مفاتيح get/view/edit فقط، فـAPIView كاتبة بلا `action` وخريطتها
        {"post": ...} (مثل تسجيل CSID) تُرجع None، فتمرّ الكتابة بلا فحص
        ترخيص النشاط — أي أن الترخيص لا يقفل نشاطًا غير مرخّص في تلك المسارات.
        """
        required = cls._required_pair(request, view)
        if required is None or required is _NOT_IMPLEMENTED:
            return None
        return required[0] if isinstance(required, (tuple, list)) else None

    @staticmethod
    def _required_alternatives(request, view):
        """قائمة أزواج (موديول، إجراء) المقبولة، أو [] أو _NOT_IMPLEMENTED."""
        required = ModulePermission._required_pair(request, view)
        if required is _NOT_IMPLEMENTED or required is None:
            return required if required is _NOT_IMPLEMENTED else []
        # زوج واحد (module, action) أو عدة أزواج من either()
        if isinstance(required[0], str):
            return [required]
        return list(required)

    @staticmethod
    def _required_pair(request, view):
        """(كود الوحدة، الإجراء) المطلوب لهذا الطلب، أو None، أو _NOT_IMPLEMENTED."""
        required = getattr(view, "required_permission", None)
        if required is not None:
            return required
        # طريقة غير منفذة أصلًا في الـ ViewSet (مثل PUT على ReadOnly)
        # يرد عليها DRF بـ 405 — لا نحوّلها لرفض صلاحية 403.
        actions = getattr(view, "action_map", None) or getattr(view, "actions", None)
        if actions is not None and request.method.lower() not in actions:
            return _NOT_IMPLEMENTED
        # طريقة استبعدها الـViewSet نفسه (http_method_names) ليست مسألة صلاحية:
        # الرد الصحيح 405، ونفس الرد لموجود وغير موجود فلا يكشف رقمًا
        # (بند منخفض — حذف مستند شركة أخرى كان 403 والقراءة 404).
        allowed_methods = getattr(view, "http_method_names", None)
        if allowed_methods and request.method.lower() not in allowed_methods:
            return _NOT_IMPLEMENTED
        perm_map = getattr(view, "permission_map", None)
        if not perm_map:
            return None
        action_key = getattr(view, "action", None)
        if action_key is not None:
            return perm_map.get(action_key)
        # APIView بلا action: الخريطة قد تكون بمفتاح اسم الطريقة
        # ({"get": ...} في التقارير) أو بمفتاح دلالي ({"view": ...}
        # / {"edit": ...}) — جرّب اسم الطريقة أولًا ثم الدلالي.
        required = perm_map.get(request.method.lower())
        if required is None:
            required = perm_map.get(_METHOD_FALLBACK.get(request.method, "view"))
        return required

    @staticmethod
    def _module_active(company, module_code):
        """وحدة معطّلة للشركة تمنع واجهاتها حتى لمن يملك صلاحيتها.

        وحدات النواة مفعّلة دائمًا ولا يمكن إيقافها (ومنها شاشة
        الوحدات نفسها، فتبقى مفتوحة لإعادة التفعيل). بلا شركة
        لا حكم هنا — فحص الصلاحية نفسه سيرفض.
        """
        # نفس الحكم المستخدم في الفحوص المباشرة (المرفقات والتقارير
        # والدفتر والتدقيق) — تعريف واحد فلا تتباعد البوابتان (M-030).
        from permissions.services import module_is_active_for_permissions

        return module_is_active_for_permissions(company, module_code)

    @staticmethod
    def _company(request):
        user = request.user
        if user.is_superuser:
            # جسم الطلب ليس دائمًا dict: JSON قائمة يجعل .get ترمي
            # AttributeError (500)، ومعرّف غير رقمي يجعل فلترة pk ترمي
            # ValueError. الحالتان تعودان لشركة المستخدم بدل خطأ خادم.
            from collections.abc import Mapping

            data = request.data if isinstance(request.data, Mapping) else {}
            company_id = request.query_params.get("company") or data.get("company")
            if company_id not in (None, ""):
                try:
                    company_id = int(company_id)
                except (TypeError, ValueError):
                    company_id = None
                if company_id is not None:
                    from core.models import Company

                    return Company.objects.filter(pk=company_id).first()
        return getattr(user, "company", None)
