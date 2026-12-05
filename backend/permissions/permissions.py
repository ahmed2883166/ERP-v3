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

الـ View الذي لا يعرّف خريطة يُسمح به (قراءات عامة مثل /me و /modules/available).
"""

from rest_framework.permissions import BasePermission

from .services import user_has_permission

_METHOD_FALLBACK = {
    "GET": "view",
    "POST": "create",
    "PUT": "edit",
    "PATCH": "edit",
    "DELETE": "delete",
}


class ModulePermission(BasePermission):
    """يتحقق أن المستخدم يملك (الموديول:الإجراء) المطلوب لهذا الإجراء."""

    message = "ليس لديك صلاحية تنفيذ هذا الإجراء."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True

        required = getattr(view, "required_permission", None)
        if required is not None:
            module_code, action = required
            return user_has_permission(user, self._company(request), module_code, action)

        perm_map = getattr(view, "permission_map", None)
        if not perm_map:
            return True

        action_key = getattr(view, "action", None)
        if action_key is None:
            action_key = _METHOD_FALLBACK.get(request.method, "view")
        required = perm_map.get(action_key)
        if required is None:
            return True
        module_code, action = required
        return user_has_permission(user, self._company(request), module_code, action)

    @staticmethod
    def _company(request):
        user = request.user
        if user.is_superuser:
            company_id = request.query_params.get("company") or request.data.get("company")
            if company_id:
                from core.models import Company

                return Company.objects.filter(pk=company_id).first()
        return getattr(user, "company", None)
