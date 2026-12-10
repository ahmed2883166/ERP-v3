from django.contrib import admin

from .models import Permission, Role, RolePermission, UserRole


@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    list_display = ["code", "module", "action"]
    list_filter = ["module", "action"]


class RolePermissionInline(admin.TabularInline):
    model = RolePermission
    extra = 0


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ["name_ar", "code", "company", "is_default"]
    list_filter = ["company", "is_default"]
    inlines = [RolePermissionInline]

    def get_actions(self, request):
        """بلا حذف جماعي: delete_selected يمر بـqueryset.delete() فيتجاوز
        حارس Role.delete()، ويسقط الإسنادات ويعيد المستخدمين إلى حقل الدور
        القديم بصمت. الحذف المفرد يمر بـRole.delete() المحروس."""
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions


@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ["user", "role", "company", "branch"]
    list_filter = ["company", "role"]

    def get_actions(self, request):
        """بلا حذف جماعي: delete_selected يمر بـqueryset.delete() فيتجاوز
        حارس UserRole.delete() (آخر إسناد دور)، فيعود المستخدم إلى صلاحيات
        حقل User.role القديمة — أوسع في حالات كثيرة. الحذف المفرد يمر
        بـUserRole.delete() المحروس."""
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions
