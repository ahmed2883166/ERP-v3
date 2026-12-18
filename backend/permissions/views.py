from django.db import IntegrityError, transaction
from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audit_changes, audit_snapshot, log_action
from core.permissions import BranchScopedMixin, CompanyScopedMixin, can_view_all_branches

from .models import Permission, Role, UserRole
from .serializers import (
    PermissionSerializer,
    RoleSerializer,
    RoleWriteSerializer,
    UserRoleSerializer,
)
from .services import (
    ROLE_ASSIGN_PERMISSION,
    PermissionEscalation,
    assert_can_delete_role,
    assert_not_last_assignment,
    assert_not_own_assignment,
    assert_role_within_actor,
    get_user_permissions,
    permissions_for_request,
)

READ = ("permissions", "view")

_ROLE_AUDIT_FIELDS = ("company_id", "code", "name_ar", "description", "is_default")
_USER_ROLE_AUDIT_FIELDS = ("user_id", "role_id", "company_id", "branch_id")


def _role_snapshot(role):
    snapshot = audit_snapshot(role, _ROLE_AUDIT_FIELDS)
    snapshot["permissions"] = sorted(
        rp.permission.code for rp in role.role_permissions.select_related("permission__module")
    )
    return snapshot


def _user_role_snapshot(assignment):
    snapshot = audit_snapshot(assignment, _USER_ROLE_AUDIT_FIELDS)
    snapshot["username"] = assignment.user.username
    snapshot["role_code"] = assignment.role.code
    return snapshot


def _log_permission_change(request, *, action, resource_type, instance, label, details, object_id=None):
    return log_action(
        user=request.user,
        company=instance.company,
        action=action,
        resource_type=resource_type,
        # الحذف يمسح pk قبل كتابة السجل، فيُمرَّر المعرّف صريحًا حينها.
        object_id=object_id if object_id is not None else instance.pk,
        label=label,
        details={
            **details,
            "actor_id": request.user.pk,
            "actor_username": request.user.username,
        },
    )


EDIT = {
    "list": READ,
    "retrieve": READ,
    "create": ("permissions", "create"),
    "update": ("permissions", "edit"),
    "partial_update": ("permissions", "edit"),
    "destroy": ("permissions", "delete"),
}

# إسناد/سحب الأدوار لمستخدمين يحتاج صلاحية الإسناد المنفصلة (permissions:manage)
# لا مجرد إنشاء/تعديل/حذف الأدوار، ولا صلاحية إدارة المستخدمين (core:manage).
ASSIGN = ROLE_ASSIGN_PERMISSION
USER_ROLE_PERMISSIONS = {
    "list": READ,
    "retrieve": READ,
    "create": ASSIGN,
    "update": ASSIGN,
    "partial_update": ASSIGN,
    "destroy": ASSIGN,
}


class RoleViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Role.objects.prefetch_related("role_permissions__permission__module").all()
    permission_map = EDIT

    def _assert_role_not_shared_with_other_branches(self, role):
        """دور يستخدمه فرع آخر (أو مستخدم بلا فرع): تعديله/حذفه يحتاج كل الفروع.

        الدور كائن على مستوى الشركة: تعديل صلاحياته يغيّر ما يملكه كل من
        أُسند إليه. مدير فرع لا يملك إلا فروعه، فلا يعدّل دورًا يعمل به
        فرع آخر — وإلا غيّر صلاحيات فرع لا يديره.
        """
        if role is None or role.pk is None:
            return
        user = self.request.user
        company = role.company
        if can_view_all_branches(user, company):
            return
        own_branch_id = getattr(user, "branch_id", None)
        used_branches = set(UserRole.objects.filter(role=role).values_list("branch_id", flat=True))
        if not used_branches:
            return
        if None in used_branches or (used_branches - {own_branch_id}):
            raise PermissionDenied(
                "الدور مستخدم خارج فرعك (أو مسند بلا فرع) — تعديله أو حذفه يحتاج صلاحية كل الفروع (branch:all)."
            )

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return RoleWriteSerializer
        return RoleSerializer

    def perform_create(self, serializer):
        role = serializer.save(company=self.get_company())
        _log_permission_change(
            self.request,
            action="create",
            resource_type="role",
            instance=role,
            label=role.name_ar,
            details={"snapshot": _role_snapshot(role)},
        )

    def perform_update(self, serializer):
        self._assert_role_not_shared_with_other_branches(serializer.instance)
        old = _role_snapshot(serializer.instance)
        role = serializer.save()
        _log_permission_change(
            self.request,
            action="update",
            resource_type="role",
            instance=role,
            label=role.name_ar,
            details={"changes": audit_changes(old, _role_snapshot(role))},
        )

    def perform_destroy(self, instance):
        # حذف الدور لا يمر بمسلسل: حارس التصعيد هنا وحده.
        # حماية دور admin تسبق حارس نطاق الفرع: الرفض الأخص أولى بالرسالة،
        # وحارس الفرع كان بيغطّي عليها فيطلع «خارج فرعك» بدل «admin محمي».
        try:
            assert_can_delete_role(self.request.user, instance.company, instance)
        except PermissionEscalation as exc:
            raise PermissionDenied(str(exc)) from None
        self._assert_role_not_shared_with_other_branches(instance)
        _log_permission_change(
            self.request,
            action="delete",
            resource_type="role",
            instance=instance,
            label=instance.name_ar,
            details={"snapshot": _role_snapshot(instance)},
        )
        instance.delete()


class PermissionViewSet(viewsets.ReadOnlyModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    """قائمة الصلاحيات المتاحة (موديول:إجراء) — قراءة فقط."""

    queryset = Permission.objects.select_related("module").all()
    serializer_class = PermissionSerializer
    permission_map = {"list": READ, "retrieve": READ}


class UserRoleViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = UserRole.objects.select_related("user", "role", "company", "branch").all()
    serializer_class = UserRoleSerializer
    permission_map = USER_ROLE_PERMISSIONS

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        try:
            # نقطة حفظ: سباق على القيد الفريد (مستخدم + دور + نطاق) يرفع
            # IntegrityError داخل معاملة الطلب، فتُترجم 400 صريحة بدل 500
            # بدل أن يبقى الطلب بمعاملة مكسورة.
            with transaction.atomic():
                assignment = serializer.save(company=self.get_company())
        except IntegrityError:
            raise DRFValidationError(
                {
                    "branch": "هذا الدور مسند بالفعل لهذا المستخدم في النطاق نفسه — "
                    "عدّل الإسناد القائم بدل إنشاء واحد جديد."
                }
            ) from None
        _log_permission_change(
            self.request,
            action="create",
            resource_type="user_role",
            instance=assignment,
            label=f"{assignment.user.username} — {assignment.role.name_ar}",
            details={"snapshot": _user_role_snapshot(assignment)},
        )

    def _assert_company_wide_assignment(self, instance, verb):
        """إسناد دور عام (بلا فرع) يمسّ الشركة كلها: لا يسحبه أو يعدّله دور فرعي.

        الفحص على صلاحية الإسناد (permissions:manage) لا على permissions:edit:
        تعديل إسناد عام أو سحبه تغييرٌ لمن يُسند إليه الدور على مستوى
        الشركة كلها، وهو نفس ما تشترطه صلاحية الإسناد عند الإنشاء.
        """
        if instance.branch_id is not None:
            return
        from permissions.services import ROLE_ASSIGN_PERMISSION, permission_is_company_wide

        if not permission_is_company_wide(
            self.request.user, instance.company, ROLE_ASSIGN_PERMISSION[0], ROLE_ASSIGN_PERMISSION[1]
        ):
            raise PermissionDenied(
                "هذا إسناد دور عام على الشركة كلها — سحبه أو تعديله يحتاج صلاحية "
                "permissions من دور عام غير مقيّد بفرع، لا من دور فرعي."
            )

    def perform_update(self, serializer):
        self._assert_company_wide_assignment(serializer.instance, "edit")
        old = _user_role_snapshot(serializer.instance)
        assignment = serializer.save()
        _log_permission_change(
            self.request,
            action="update",
            resource_type="user_role",
            instance=assignment,
            label=f"{assignment.user.username} — {assignment.role.name_ar}",
            details={"changes": audit_changes(old, _user_role_snapshot(assignment))},
        )

    def perform_destroy(self, instance):
        # الحذف لا يمر بمسلسل: الحارس هنا وحده. منع حذف المرء إسناد دوره
        # بنفسه يُسد باب الرجوع إلى حقل الدور القديم (احتياطي
        # get_user_permissions) فيمنح ما مُنع — وكذلك منع حذف آخر إسناد
        # للمستخدم، فهو يُرجع إلى نفس الحقل القديم.
        self._assert_company_wide_assignment(instance, "delete")
        snapshot = _user_role_snapshot(instance)
        label = f"{instance.user.username} — {instance.role.name_ar}"
        object_id = instance.pk
        try:
            assert_not_own_assignment(self.request.user, instance.user)
            assert_role_within_actor(self.request.user, instance.company, instance.role, verb="سحب")
            assert_not_last_assignment(instance)
            # حارس النموذج نفسه (UserRole.delete) قد يرفع في سباق على آخر
            # إسناد — يُترجم هنا 403 لا 500، والسجل يُكتب بعد نجاح الحذف
            # فقط حتى لا يبقى سطر «حذف» بلا حذف.
            instance.delete()
        except PermissionEscalation as exc:
            raise PermissionDenied(str(exc)) from None
        _log_permission_change(
            self.request,
            action="delete",
            resource_type="user_role",
            instance=instance,
            label=label,
            details={"snapshot": snapshot},
            object_id=object_id,
        )


class MyPermissionsView(APIView):
    """صلاحيات المستخدم الحالي في الفرع النشط وعلى مستوى الشركة.

    الواجهة تستخدمها لإخفاء القوائم والأزرار التي لا يملكها المستخدم.
    """

    required_permission = ("core", "view")

    def get(self, request):
        company = getattr(request.user, "company", None)
        roles = (
            [ur.role.code for ur in request.user.user_roles.filter(company=company).select_related("role")]
            if company
            else []
        )
        return Response(
            {
                "roles": roles,
                "permissions": sorted(permissions_for_request(request, company)) if company else [],
                # نفس النطاق الذي يستخدمه permission_is_company_wide للكتابة.
                "company_permissions": sorted(get_user_permissions(request.user, company, None)) if company else [],
            }
        )
