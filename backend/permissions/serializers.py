from rest_framework import serializers

from .models import Permission, Role, RolePermission, UserRole


class PermissionSerializer(serializers.ModelSerializer):
    code = serializers.CharField(read_only=True)
    name_ar = serializers.CharField(read_only=True)
    module_code = serializers.CharField(source="module.code", read_only=True)
    module_name = serializers.CharField(source="module.name_ar", read_only=True)

    class Meta:
        model = Permission
        fields = ["id", "code", "name_ar", "module", "module_code", "module_name", "action"]


class RolePermissionSerializer(serializers.ModelSerializer):
    permission_code = serializers.CharField(source="permission.code", read_only=True)

    class Meta:
        model = RolePermission
        fields = ["id", "role", "permission", "permission_code"]


class RoleSerializer(serializers.ModelSerializer):
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "description",
            "is_default",
            "permissions",
        ]
        read_only_fields = ["company"]

    def get_permissions(self, obj):
        return [rp.permission.code for rp in obj.role_permissions.select_related("permission__module")]


class RoleWriteSerializer(serializers.ModelSerializer):
    """إنشاء/تعديل دور مع قائمة صلاحياته ["accounting:view", ...]."""

    permission_codes = serializers.ListField(child=serializers.CharField(), required=False, write_only=True)

    class Meta:
        model = Role
        fields = ["id", "company", "code", "name_ar", "description", "permission_codes"]
        read_only_fields = ["company"]

    def _apply_permissions(self, role, codes):
        role.role_permissions.all().delete()
        for code in codes or []:
            if ":" not in code:
                continue
            module_code, action = code.split(":", 1)
            perm = Permission.objects.filter(module__code=module_code, action=action).first()
            if perm is not None:
                RolePermission.objects.get_or_create(role=role, permission=perm)

    def create(self, validated_data):
        codes = validated_data.pop("permission_codes", [])
        role = Role.objects.create(**validated_data)
        self._apply_permissions(role, codes)
        return role

    def update(self, instance, validated_data):
        codes = validated_data.pop("permission_codes", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if codes is not None:
            self._apply_permissions(instance, codes)
        return instance


class UserRoleSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    role_name = serializers.CharField(source="role.name_ar", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = UserRole
        fields = [
            "id",
            "user",
            "username",
            "role",
            "role_name",
            "company",
            "branch",
            "branch_name",
            "assigned_at",
        ]
        read_only_fields = ["company", "assigned_at"]
