from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Permission, Role, RolePermission, UserRole
from .services import (
    DEFAULT_ROLES,
    PermissionEscalation,
    assert_branch_within_actor,
    assert_can_assign_role,
    assert_can_update_role_assignment,
    assert_can_write_role_permissions,
    assert_not_own_assignment,
    assert_role_not_branch_scoped_branch_all,
    role_permission_codes,
)


def _actor_of(serializer):
    """مستخدم الطلب — None في الاستدعاء الداخلي بلا طلب (لا حارس حينها)."""
    request = serializer.context.get("request")
    return getattr(request, "user", None)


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

    def validate(self, attrs):
        # كود الدور الافتراضي معرّف نظامي لا اسم: حراسات مثل
        # _holds_role_code(..., "admin") والبذر الافتراضي (seed_default_roles)
        # تقرأه بالحرف، فتغييره يفتح بابًا لتحويل دور «admin» إلى دور عادي
        # أو كسر البذر. الاسم الظاهر (name_ar) هو القابل للتعديل.
        instance = self.instance
        new_code = attrs.get("code")
        if (
            instance is not None
            and instance.pk is not None
            and getattr(instance, "is_default", False)
            and new_code is not None
            and new_code != instance.code
        ):
            raise serializers.ValidationError({"code": "كود الدور الافتراضي غير قابل للتعديل — عدّل الاسم بدلًا منه."})
        # حارس التصعيد على السيرفر: كتابة صلاحيات الدور (قديمها وجديدها)
        # لا تتجاوز صلاحيات من يكتبها. بلا هذا الحارس يكفي أن يعدّل
        # مستخدم دورًا يملكه ليضيف لنفسه صلاحية لا يملكها.
        attrs = super().validate(attrs)
        actor = _actor_of(self)
        role = self.instance
        company = getattr(role, "company", None) or self._company()
        # كود الدور فريد داخل الشركة (unique_together على النموذج). بلا فحص
        # صريح هنا يصل التكرار إلى قاعدة البيانات فيرمي IntegrityError
        # ويصير 500 بدل رسالة 400 واضحة.
        # دور مسند على فرع لا يُمنح core:branch_all: الصلاحية تعمل على
        # الشركة كلها، فمنحها لدور مسند على فرع يعيد الحالة الموهمة التي
        # أغلقها M-029 من مسار الإسناد (إسناد فرعي يبدو مقيّدًا وليس كذلك).
        # الحارس على **إضافة** الصلاحية لا على وجودها: الدور الإداري المبذور
        # مسند لفرع ويحمل core:branch_all أصلًا، ففحص «موجودة في القائمة»
        # كان يرفض أي تعديل صلاحيات على الدور القياسي (400) بلا أن يمنع
        # الحالة الموهمة التي أغلقها M-029 — وهي لا تُخلَق ببقائها بل بإضافتها.
        codes = attrs.get("permission_codes")
        existing_codes = set(role_permission_codes(role)) if role is not None and role.pk is not None else set()
        adding_branch_all = codes is not None and "core:branch_all" in codes and "core:branch_all" not in existing_codes
        if role is not None and role.pk is not None and adding_branch_all:
            if UserRole.objects.filter(role=role, branch__isnull=False).exists():
                raise serializers.ValidationError(
                    {
                        "permission_codes": "الدور مسند على فرع — صلاحية كل الفروع (core:branch_all) تعمل على "
                        "الشركة كلها. انقل إسنادات الدور إلى مستوى الشركة (بلا فرع) ثم امنحها."
                    }
                )
        duplicate_code = attrs.get("code")
        if company is not None and duplicate_code:
            duplicates = Role.objects.filter(company=company, code=duplicate_code)
            if role is not None and role.pk is not None:
                duplicates = duplicates.exclude(pk=role.pk)
            if duplicates.exists():
                raise serializers.ValidationError({"code": "كود الدور مستخدم بالفعل في الشركة — اختر كودًا آخر."})
        # أكواد الأدوار الافتراضية محجوزة للبذر: دور يُنشأ من الواجهة بكود
        # admin صار يأخذ كل الصلاحيات (172) عند أول migrate عبر
        # grant_missing_admin_permissions — تصعيد صلاحيات بمجرد اختيار كود.
        if instance is None and attrs.get("code") in {code for code, *_rest in DEFAULT_ROLES}:
            raise serializers.ValidationError(
                {"code": "كود محجوز لدور افتراضي — اختر كودًا آخر؛ الأدوار الافتراضية تُنشأ تلقائيًا للشركة."}
            )
        codes = attrs.get("permission_codes", None)
        if codes is None and role is not None:
            codes = role_permission_codes(role)
        try:
            assert_can_write_role_permissions(actor, company, role, codes or [])
        except PermissionEscalation as exc:
            raise PermissionDenied(str(exc)) from None
        return attrs

    def _apply_permissions(self, role, codes, actor=None):
        """يضبط صلاحيات الدور، ويسجّل أثر الإزالة الصريحة.

        الإزالة الصريحة تُحفظ في RolePermissionRemoval كي لا يعيدها البذر
        التلقائي لدور admin بعد أي migrate؛ وإعادة الإضافة بيد المالك
        تمسح الأثر.
        """
        from .models import RolePermissionRemoval

        wanted = []
        for code in codes or []:
            if ":" not in code:
                continue
            module_code, action = code.split(":", 1)
            perm = Permission.objects.filter(module__code=module_code, action=action).first()
            if perm is not None:
                wanted.append(perm)
        wanted_ids = {perm.pk for perm in wanted}
        held_ids = set(role.role_permissions.values_list("permission_id", flat=True))
        removed_ids = held_ids - wanted_ids
        role.role_permissions.all().delete()
        for perm in wanted:
            RolePermission.objects.get_or_create(role=role, permission=perm)
        for permission_id in removed_ids:
            RolePermissionRemoval.objects.get_or_create(
                role=role,
                permission_id=permission_id,
                defaults={"removed_by": actor if getattr(actor, "pk", None) else None},
            )
        if wanted_ids:
            RolePermissionRemoval.objects.filter(role=role, permission_id__in=wanted_ids).delete()

    def _actor(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def create(self, validated_data):
        codes = validated_data.pop("permission_codes", [])
        role = Role.objects.create(**validated_data)
        self._apply_permissions(role, codes, actor=self._actor())
        return role

    def update(self, instance, validated_data):
        codes = validated_data.pop("permission_codes", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if codes is not None:
            self._apply_permissions(instance, codes, actor=self._actor())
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
        # حارس التصعيد: لا إسناد لدور أعلى من المُسنِد، ولا تعديل ذاتي،
        # ولا إسناد خارج فروع المُسنِد — فرع غيره أو إسناد بلا فرع
        # (= كل الفروع) يمنح صلاحيات في فروع لا يديرها.
        actor = _actor_of(self)
        # صاحب الإسناد الحالي لا الجديد وحده: تبديل user بـPATCH كان يمرّ من
        # حارس «لا تعديل ذاتي» لأن الفحص على المستخدم الوارد في الطلب، فيسحب
        # المستخدم إسناد نفسه (أو إسناد غيره) إلى مستخدم ثالث بلا حرّاس الحذف
        # (آخر إسناد، حماية المدير، نطاق الفرع). الإسناد لا يُنقل بين المستخدمين:
        # نقله حذفٌ ضمني ثم إنشاء، فالمسار الصحيح حذف الإسناد وإنشاء آخر.
        if self.instance is not None:
            if user is not None and user.pk != self.instance.user_id:
                raise serializers.ValidationError(
                    {"user": "لا يمكن نقل إسناد قائم إلى مستخدم آخر — احذف الإسناد وأنشئ إسنادًا جديدًا للمستخدم الجديد."}
                )
            try:
                assert_not_own_assignment(actor, self.instance.user)
            except PermissionEscalation as exc:
                raise PermissionDenied(str(exc)) from None
        try:
            assert_can_assign_role(actor, user, role, company)
            assert_can_update_role_assignment(actor, self.instance, role, company)
            assert_branch_within_actor(actor, company, branch)
            # واجهة الإسناد تنشئ UserRole مباشرة (لا عبر assign_role)،
            # فالحارس هنا وإلا مرّ إسناد «كل الفروع» على فرع من الشاشة.
            assert_role_not_branch_scoped_branch_all(role, branch)
        except PermissionEscalation as exc:
            raise PermissionDenied(str(exc)) from None
        # إسناد مكرر لنفس المستخدم في نفس الفرع: 400 صريح بدل قيد
        # التفرّد (500) أو ابتلاع صامت.
        if company is not None and user is not None and role is not None:
            duplicates = UserRole.objects.filter(user=user, role=role, company=company, branch=branch)
            if self.instance is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                where = branch.name if branch is not None else "بلا فرع (كل الفروع)"
                raise serializers.ValidationError(
                    {
                        "branch": f"هذا الدور مسند بالفعل لهذا المستخدم في «{where}» — "
                        "عدّل الإسناد القائم بدل إنشاء واحد جديد."
                    }
                )
        return attrs
