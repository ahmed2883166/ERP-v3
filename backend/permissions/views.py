from rest_framework import viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import BranchScopedMixin, CompanyScopedMixin

from .models import Permission, Role, UserRole
from .serializers import (
    PermissionSerializer,
    RoleSerializer,
    RoleWriteSerializer,
    UserRoleSerializer,
)
from .services import get_user_permissions

READ = ("permissions", "view")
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
                "permissions": sorted(get_user_permissions(request.user, company)) if company else [],
            }
        )
