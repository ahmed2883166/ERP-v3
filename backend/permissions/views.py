from rest_framework import viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audit_changes, audit_snapshot, log_action
from core.permissions import BranchScopedMixin, CompanyScopedMixin

from .models import Permission, Role, UserRole
from .serializers import (
    PermissionSerializer,
    RoleSerializer,
    RoleWriteSerializer,
    UserRoleSerializer,
)
from .services import permissions_for_request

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


def _log_permission_change(request, *, action, resource_type, instance, label, details):
    return log_action(
        user=request.user,
        company=instance.company,
        action=action,
        resource_type=resource_type,
        object_id=instance.pk,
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


class RoleViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Role.objects.prefetch_related("role_permissions__permission__module").all()
    permission_map = EDIT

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
    permission_map = EDIT

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        assignment = serializer.save(company=self.get_company())
        _log_permission_change(
            self.request,
            action="create",
            resource_type="user_role",
            instance=assignment,
            label=f"{assignment.user.username} — {assignment.role.name_ar}",
            details={"snapshot": _user_role_snapshot(assignment)},
        )

    def perform_update(self, serializer):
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
        _log_permission_change(
            self.request,
            action="delete",
            resource_type="user_role",
            instance=instance,
            label=f"{instance.user.username} — {instance.role.name_ar}",
            details={"snapshot": _user_role_snapshot(instance)},
        )
        instance.delete()


class MyPermissionsView(APIView):
    """صلاحيات المستخدم الحالي: {roles, permissions}.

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
            }
        )
