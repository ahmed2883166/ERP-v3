from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Permission, Role, RolePermission, UserRole


class PermissionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    code = serializers.CharField(read_only=True)
    name_ar = serializers.CharField(read_only=True)
    module_code = serializers.CharField(source="module.code", read_only=True)
    module_name = serializers.CharField(source="module.name_ar", read_only=True)

    class Meta:
        model = Permission
        fields = ["id", "code", "name_ar", "module", "module_code", "module_name", "action"]


class RolePermissionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    permission_code = serializers.CharField(source="permission.code", read_only=True)

    class Meta:
        model = RolePermission
        fields = ["id", "role", "permission", "permission_code"]


class RoleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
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


class RoleWriteSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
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


class UserRoleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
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

    def validate(self, attrs):
        # حدود الشركة: الدور والمستخدم والفرع من شركة الإسناد نفسها.
        company = attrs.get("company") or getattr(self.instance, "company", None)
        if company is None:
            request = self.context.get("request")
            company = getattr(getattr(request, "user", None), "company", None)
        role = attrs.get("role") or getattr(self.instance, "role", None)
        user = attrs.get("user") or getattr(self.instance, "user", None)
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if company is not None:
            if role is not None and role.company_id != company.pk:
                raise serializers.ValidationError({"role": "الدور من شركة أخرى — لا يُسند داخل هذه الشركة."})
            if user is not None and user.company_id != company.pk:
                raise serializers.ValidationError({"user": "المستخدم من شركة أخرى — لا يُسند له دور داخل هذه الشركة."})
            if branch is not None and branch.company_id != company.pk:
                raise serializers.ValidationError({"branch": "الفرع من شركة أخرى — لا يُسند داخل هذه الشركة."})
        return attrs
