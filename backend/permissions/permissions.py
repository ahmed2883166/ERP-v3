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

from rest_framework.permissions import BasePermission

from .services import user_has_permission_in_request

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
    """رسالة 403 لسببها الحقيقي: الوحدة معطّلة للشركة لا الصلاحية."""
    from modules.models import Module

    module = Module.objects.filter(code=module_code).first()
    label = module.name_ar if module is not None else module_code
    return f"وحدة «{label}» غير مفعّلة لهذه الشركة — فعّلها من شاشة الوحدات."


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

        # المشرف العام يتجاوز فحص الصلاحية لا فحص تفعيل الوحدة: تعطيل
        # الوحدة للشركة قيد على الشركة نفسها (ترخيص/نطاق عمل)، فلا يفتحه
        # مشرف عام من داخل الشركة — وإلا اختلف الرد على نفس المورد بينه
        # وبين مالك الشركة (200 مقابل 403) على مورد واحد. الاستثناء
        # الوحيد هو وحدات النواة (وفيها شاشة الوحدات، فتبقى مفتوحة
        # لإعادة التفعيل)، وطلب بلا شركة لا حكم فيه.
        required = self._required_pair(request, view)
        if required is _NOT_IMPLEMENTED:
            return True
        if required is None:
            return bool(user.is_superuser)
        module_code, action = required
        company = self._company(request)
        if not self._module_active(company, module_code):
            # تعطيل الوحدة ليس نقص صلاحية: الرسالة تقول السبب الحقيقي
            # وإلا بحث المستخدم عن صلاحية لا تُصلح شيئًا.
            self.message = _module_inactive_message(module_code)
            return False
        if user.is_superuser:
            return True
        if user_has_permission_in_request(request, company, module_code, action):
            return True
        # الرسالة تُحدد قبل الرفض: DRF يقرأ `message` من نسخة الصلاحية
        # التي رفضت، فتصبح كل 403 تسمّي صلاحيتها بدل نص عام واحد.
        self.message = _permission_denied_message(module_code, action)
        return False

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
        if company is None:
            return True
        from modules.models import Module
        from modules.services import is_module_active

        module = Module.objects.filter(code=module_code).first()
        if module is None or module.is_core:
            return True
        return is_module_active(company, module_code)

    @staticmethod
    def _company(request):
        user = request.user
        if user.is_superuser:
            company_id = request.query_params.get("company") or request.data.get("company")
            if company_id:
                from core.models import Company

                return Company.objects.filter(pk=company_id).first()
        return getattr(user, "company", None)
