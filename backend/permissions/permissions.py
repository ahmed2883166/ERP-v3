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

from rest_framework.permissions import SAFE_METHODS, BasePermission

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


class ModulePermission(BasePermission):
    """يتحقق أن المستخدم يملك (الموديول:الإجراء) المطلوب لهذا الإجراء."""

    message = "ليس لديك صلاحية تنفيذ هذا الإجراء."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if not self._license_allows_write(request, view):
            return False
        if user.is_superuser:
            return True
        if getattr(view, "module_permission_exempt", False):
            return True
        if request.path.endswith(_ALLOWLIST_PATH_SUFFIXES):
            return True

        required = getattr(view, "required_permission", None)
        if required is not None:
            module_code, action = required
            company = self._company(request)
            if not self._module_active(company, module_code):
                return False
            return user_has_permission_in_request(request, company, module_code, action)

        # طريقة غير منفذة أصلًا في الـ ViewSet (مثل PUT على ReadOnly)
        # يرد عليها DRF بـ 405 — لا نحوّلها لرفض صلاحية 403.
        actions = getattr(view, "action_map", None) or getattr(view, "actions", None)
        if actions is not None and request.method.lower() not in actions:
            return True

        perm_map = getattr(view, "permission_map", None)
        if not perm_map:
            return False

        action_key = getattr(view, "action", None)
        if action_key is not None:
            required = perm_map.get(action_key)
        else:
            # APIView بلا action: الخريطة قد تكون بمفتاح اسم الطريقة
            # ({"get": ...} في التقارير) أو بمفتاح دلالي ({"view": ...}
            # / {"edit": ...}) — جرّب اسم الطريقة أولًا ثم الدلالي.
            required = perm_map.get(request.method.lower())
            if required is None:
                required = perm_map.get(_METHOD_FALLBACK.get(request.method, "view"))
        if required is None:
            return False
        module_code, action = required
        company = self._company(request)
        if not self._module_active(company, module_code):
            return False
        return user_has_permission_in_request(request, company, module_code, action)

    def _license_allows_write(self, request, view):
        """الترخيص يقفل الكتابة على موديولات نشاط ليس فيه (القراءة والتصدير تبقى).

        لا يمسّ إلا الطرق الكاتبة (POST/PUT/PATCH/DELETE). نشاط خارج الترخيص
        بعد تجديد من غير هذا النشاط تبقى بياناته مقروءة ومصدّرة ومطبوعة، لكن
        لا يُضاف ولا يُعدَّل فيه شيء، ولا يستثنى المشرف العام.
        """
        if request.method in SAFE_METHODS:
            return True
        from licensing.limits import allowed_activities, activity_name

        allowed = allowed_activities()
        if allowed is None:
            return True  # بلا ترخيص مقيِّد للأنشطة: لا استعلام ولا حجب
        module_code = self._module_code(request, view)
        if not module_code:
            return True
        from modules.models import Module

        module = Module.objects.filter(code=module_code).select_related("activity").first()
        if module is None or module.activity_id is None or module.activity.code in allowed:
            return True
        self.message = (
            f"الترخيص الحالي لا يتضمن نشاط «{activity_name(module.activity.code)}»: "
            "الإضافة والتعديل موقوفان، والعرض والتصدير والطباعة متاحة."
        )
        return False

    @staticmethod
    def _module_code(request, view):
        """كود الموديول الذي يحكم هذا الطلب، أو None إن لم يتحدد."""
        required = getattr(view, "required_permission", None)
        if required is None:
            perm_map = getattr(view, "permission_map", None)
            if not perm_map:
                return None
            action_key = getattr(view, "action", None)
            if action_key is not None:
                required = perm_map.get(action_key)
            else:
                required = perm_map.get(request.method.lower())
                if required is None:
                    required = perm_map.get(_METHOD_FALLBACK.get(request.method, "view"))
        return required[0] if required else None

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
